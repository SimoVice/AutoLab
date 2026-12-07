import asyncio
import struct
from copy import deepcopy

import pytest

from app.agent_tools import ToolContext, execute_tool, planning_tool_schemas
from app.concept_cad import concept_step
from app.concept_design import compile_concept, concept_stl
from app.domain import new_project
from app.project_storage import make_snapshot, restore_snapshot
from app.threaded_mount import BODY, CATALOG, SCREW, MountSpec


def install(project, message, diameter, pitch):
    ctx = ToolContext(project, message)
    result = asyncio.run(execute_tool("configure_threaded_mount", {
        "stem_diameter_mm": 9, "thread_diameter_mm": diameter, "thread_pitch_mm": pitch,
    }, ctx))
    return ctx.project, result


def test_mount_changes_require_requested_dimensions_and_preserve_catalog_binding(monkeypatch):
    monkeypatch.setattr("app.threaded_mount.build_mount", lambda _: None)
    first, result = install(new_project(), "Fit an M5 × 0.8 screw to the 9 mm shaft.", 5, .8)
    assert result.ok and result.mutated
    reopened, _ = restore_snapshot(make_snapshot(first, []))
    tools = planning_tool_schemas(ToolContext(reopened, "Passa a M6 × 1,0."))
    assert {t["function"]["name"] for t in tools} == {
        "configure_threaded_mount", "inspect_project_state", "load_tools"}
    for message, size, pitch in [("Do not install M6 x 1.", 6, 1), ("Fit M4 x 0.7.", 6, 1)]:
        original, result = install(reopened, message, size, pitch)
        assert not result.ok and original == reopened
    changed, result = install(reopened, "Passa alla M6 × 1,0.", 6, 1)
    assert result.ok and changed["revision"] == first["revision"] + 1
    same, result = install(changed, "Install M6 x 1.", 6, 1)
    assert result.ok and same["revision"] == changed["revision"]
    restored, _ = restore_snapshot(make_snapshot(changed, []))
    concept = restored["concept_design"]
    assert concept["proposal"]["threaded_mount"]["stem_diameter_mm"] == 9
    assert concept["components"][1]["source"] == CATALOG
    spoof = deepcopy(concept["proposal"])
    spoof["components"][1]["placement_mm"][0] += 1
    with pytest.raises(ValueError, match="share a mounting spec"):
        compile_concept(spoof)


@pytest.mark.parametrize("diameter,pitch", [(6, 1), (8, 1.25)])
def test_exports_contain_installed_threaded_solids(tmp_path, diameter, pitch):
    pytest.importorskip("bd_warehouse")
    from build123d import Vector, import_step

    spec = MountSpec(stem_diameter_mm=9, thread_diameter_mm=diameter, thread_pitch_mm=pitch)
    design = compile_concept(spec.proposal())
    # A cold browser may request the screw mesh before the support exists.
    screw_mesh = concept_stl(design, SCREW)
    path = tmp_path / "assembly.step"
    path.write_bytes(concept_step(design))
    assembly = import_step(path)
    support, screw = sorted(assembly.solids(), key=lambda s: -s.volume)
    assert support.is_valid and screw.is_valid
    for key in [None, SCREW, BODY]:
        data = screw_mesh if key == SCREW else concept_stl(design, key)
        count = struct.unpack_from("<I", data, 80)[0]
        assert count > 1000 and len(data) == 84 + 50 * count
    screw_bounds = screw.bounding_box()
    x, y = screw_bounds.center().X, screw_bounds.center().Y
    bottom = support.bounding_box().min.Z
    # Probe both sides of the engaged interface over several turns at a fixed radius.
    # The solid/void transition must repeat once per requested pitch in both members.
    for solid in (screw, support):
        occupancy = [
            solid.is_inside(Vector(x + diameter/2 - .23*pitch, y, bottom + .6 + i*pitch/8))
            for i in range(33)
        ]
        assert any(occupancy) and not all(occupancy)
        assert occupancy[8:] == occupancy[:-8]


def test_round_mount_fit_edit_preserves_owned_shaft_and_export_envelope():
    pytest.importorskip("bd_warehouse")
    from app.threaded_mount import component_body

    ctx = ToolContext(new_project(), "Print a collar with an M4 × 0.7 screw for the 12 mm stem.")
    dims = dict(stem_diameter_mm=12, thread_diameter_mm=4, thread_pitch_mm=.7,
                outside_diameter_mm=28, axial_length_mm=12, free_bore_diameter_mm=12.18,
                owned_part="optical post", print_material="PETG")
    result = asyncio.run(execute_tool("configure_threaded_mount", dims, ctx))
    assert result.ok, result.summary
    axes = ctx.project["design"]["spatial_fit"]["axes"]
    assert [axis["body_mm"] for axis in axes.values()] == [28, 28, 12]
    assert axes["width_mm"]["required_mm"] == 68
    saved, _ = restore_snapshot(make_snapshot(ctx.project, []))
    update = ToolContext(saved, "Change the free bore to 12.32 mm.")
    updated = {k: dims[k] for k in ("stem_diameter_mm", "thread_diameter_mm", "thread_pitch_mm")}
    result = asyncio.run(execute_tool("configure_threaded_mount",
                                      {**updated, "free_bore_diameter_mm": 12.32}, update))
    assert result.ok and result.mutated
    proposed = update.project["concept_design"]["proposal"]["threaded_mount"]
    assert {**proposed, "free_bore_diameter_mm": 12.18} == MountSpec(**dims).model_dump()
    spec = MountSpec.model_validate(proposed)
    body = component_body(spec, BODY)
    screw = component_body(spec, SCREW).translate((0, spec.depth/2-spec.head_radius, spec.seat_z))
    assert all(b.is_valid and len(b.solids()) == 1 for b in (body, screw))
    intersection = body.intersect(screw)
    assert not intersection or not intersection.solids()
    for part in (body, screw):
        for vertex in part.tessellate(.03)[0]:
            assert (vertex.X-spec.shaft_x)**2 + vertex.Z**2 <= (14+.005)**2
            assert -.005 <= vertex.Y <= 12.005
    assert not body.is_inside((spec.shaft_x-6.15, 6, 0))
    assert body.is_inside((spec.shaft_x-6.17, 6, 0))
    with pytest.raises(ValueError, match="cannot"):
        MountSpec(**{**dims, "outside_diameter_mm": 18})


def test_tight_collar_keeps_requested_material_and_fits_short_catalog_screw():
    from app.bom_engine import build_complete_bom
    from app.concept_agent import attach_concept
    from app.domain import apply_update

    spec = MountSpec(stem_diameter_mm=20, free_bore_diameter_mm=20.4, thread_diameter_mm=6,
                     thread_pitch_mm=1, outside_diameter_mm=42, axial_length_mm=18,
                     print_material="unfilled nylon")
    assert spec.screw_length == 8 and spec.seat_z < 0
    old = new_project()
    project = attach_concept(old, apply_update(old, {"workflow_kind": "general"}),
                             compile_concept(spec.proposal()))
    lines = build_complete_bom(project)["lines"]
    body = next(line for line in lines if line["group_id"] == "concept-" + BODY)
    assert body["specs"]["material"] == spec.print_material
    assert body["line_total"] is None and body["resolution_status"] == "fabricate"
    tools = planning_tool_schemas(ToolContext(project, "Revise the free bore to 20.45 mm."))
    assert {t["function"]["name"] for t in tools} == {"inspect_project_state",
                                                      "configure_threaded_mount"}
