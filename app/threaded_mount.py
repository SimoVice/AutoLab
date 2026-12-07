"""A split stem clamp with an installed, detailed catalog screw. Dimensions in mm."""
from __future__ import annotations

from copy import deepcopy
from functools import cached_property, lru_cache
from math import sqrt
from threading import RLock
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

BODY = "stem-clamp"
SCREW = "clamp-screw"
CATALOG = {
    "id": "bd-warehouse-iso4762",
    "title": "bd_warehouse 0.4.0 · ISO 4762 socket head cap screw",
    "url": "https://github.com/gumyr/bd_warehouse/blob/"
           "8e9be0645b53db3d7414f74828c2d67b0da21138/src/bd_warehouse/fastener.py",
    "publisher": "Roger Maitland", "license": "Apache-2.0",
    "source_kind": "parametric_catalog", "geometry_basis": "parametric_catalog",
    "wheel_sha256": "2bb830513dc53a5095904d645a92466e629a50bd5493783544bdf3a7d5efc339",
    "use": "Detailed right-hand SocketHeadCapScrew from the pinned catalog.",
    "limits": "Nominal library geometry. Supplier, tolerance class and price are unverified.",
}

# ISO 4762 head diameters from the pinned catalog's socket_head_cap_parameters.csv.
_HEADS = {(3, .5): 5.68, (4, .7): 7.22, (5, .8): 8.72, (6, 1): 10.22,
          (8, 1.25): 13.27, (10, 1.5): 16.27}
_LENGTH = 20.0
_HEIGHT = 18.0
_SLIT = 1.2
_RADIAL_RELIEF = .025
_CAD_LOCK = RLock()


class MountDimensions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    stem_diameter_mm: float = Field(ge=3, le=50)
    thread_diameter_mm: float = Field(ge=3, le=10)
    thread_pitch_mm: float = Field(ge=.5, le=1.5)
    free_bore_diameter_mm: float | None = Field(default=None, gt=0, le=55,
                                                exclude_if=lambda v: v is None)
    outside_diameter_mm: float | None = Field(default=None, gt=0, le=150,
                                              exclude_if=lambda v: v is None)
    axial_length_mm: float | None = Field(default=None, gt=0, le=100,
                                          exclude_if=lambda v: v is None)
    owned_part: str | None = Field(default=None, min_length=1, max_length=120,
                                   exclude_if=lambda v: v is None)
    print_material: str | None = Field(default=None, min_length=1, max_length=50,
                                       exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def supported_fastener(self):
        if (self.thread_diameter_mm, self.thread_pitch_mm) not in _HEADS:
            raise ValueError("Select an available ISO 4762 coarse thread from M3 through M10.")
        return self


class CollarLayout(NamedTuple):
    offset: float
    seat: float
    split: float
    length: float


class MountSpec(MountDimensions):
    catalog_version: Literal["0.4.0"] = "0.4.0"

    @property
    def designation(self):
        return f"M{self.thread_diameter_mm:g}-{self.thread_pitch_mm:g}"

    @property
    def head_radius(self):
        return _HEADS[self.thread_diameter_mm, self.thread_pitch_mm] / 2

    @property
    def bore_radius(self):
        return (self.free_bore_diameter_mm or self.stem_diameter_mm + .2) / 2

    @property
    def shaft_x(self):
        # Reserve the same two ears and shaft datum for every supported catalog member.
        if self.outside_diameter_mm:
            return -self.collar_layout.offset
        return -(self.bore_radius + 11)

    @property
    def depth(self):
        return self.axial_length_mm or max(22.0, self.stem_diameter_mm + 8)

    @cached_property
    def collar_layout(self):
        radius = self.outside_diameter_mm / 2
        diameter = self.thread_diameter_mm
        shortest = {3: 5, 4: 6, 5: 8, 6: 8, 8: 10, 10: 16}[diameter]
        ear = max(1.5, .4 * diameter)
        minimum = max(shortest, ear + _SLIT + 4*self.thread_pitch_mm)
        # Try the roomier position first. Bound the entire head and the screw tip
        # by their farthest radial corners in the requested cylindrical envelope.
        for radial_gap, edge_gap in ((.25, .15), (.15, .08), (.10, .08)):
            offset = self.bore_radius + self.head_radius + radial_gap
            if offset + self.head_radius >= radius:
                continue
            head_room = sqrt(radius**2 - (offset + self.head_radius)**2)
            seat = min(self.bore_radius/2, head_room - diameter - edge_gap)
            split = seat - ear - _SLIT/2
            if abs(split) + _SLIT/2 >= self.bore_radius:
                continue
            maximum = seat + sqrt(radius**2 - (offset + diameter/2)**2) - edge_gap
            lengths = [n for n in (5, 6, 8, 10, 12, 16, 20) if minimum <= n <= maximum]
            if lengths:
                return CollarLayout(offset, seat, split, lengths[-1])
        raise ValueError("The collar cannot fit the stem, recessed head and engaged catalog screw.")

    @property
    def seat_z(self):
        if not self.outside_diameter_mm:
            return _HEIGHT / 2
        return self.collar_layout.seat

    @property
    def split_z(self):
        if not self.outside_diameter_mm:
            return 0.
        return self.collar_layout.split

    @property
    def screw_length(self):
        if not self.outside_diameter_mm:
            return _LENGTH
        return self.collar_layout.length

    @model_validator(mode="after")
    def verify_fit(self):
        if self.bore_radius * 2 < self.stem_diameter_mm:
            raise ValueError("The unloaded bore is smaller than the measured shaft.")
        if self.depth < 2 * self.head_radius + .5:
            raise ValueError("The available axial length is too short for the screw head.")
        if self.outside_diameter_mm:
            _ = self.collar_layout
        return self

    @property
    def left(self):
        return self.shaft_x - self.bore_radius - 4

    def components(self):
        right = 12.0
        parts = [
            dict(key=BODY, name="Split stem clamp", role="Support for the measured round stem.",
                 primitives=[dict(shape="box", size_mm=[right-self.left, self.depth, _HEIGHT],
                                  center_mm=[(right+self.left)/2, self.depth/2, 0],
                                  finish="polymer")], source_id=None,
                 assembly="Slide the stem through the bore before tightening the split ears.",
                 check=f"Check the {2*self.bore_radius:g} mm free bore and the tapped lower ear."),
            dict(key=SCREW, name=f"ISO 4762 {self.designation} × {self.screw_length:g} mm screw",
                 role="Catalog screw crossing the split and engaging the threaded lower ear.",
                 parent_key=BODY, placement_mm=[0, self.depth/2-self.head_radius, self.seat_z],
                 primitives=[dict(shape="cylinder", axis="z", finish="steel",
                                  size_mm=[2*self.head_radius, 2*self.head_radius,
                                           self.screw_length+self.thread_diameter_mm],
                                  center_mm=[0, self.head_radius,
                                             (self.thread_diameter_mm-self.screw_length)/2])],
                 source_id=CATALOG["id"], assembly="Seat the head against the clearance ear.",
                 check="Check shank diameter and successive thread crests below the head."),
        ]
        if self.outside_diameter_mm:
            diameter = self.outside_diameter_mm
            parts[0].update(name="Printed split shaft collar", primitives=[dict(
                shape="cylinder", axis="y", size_mm=[diameter, self.depth, diameter],
                center_mm=[self.shaft_x, self.depth/2, 0], finish="polymer")])
            parts[0]["check"] += (f" Check the {diameter:g} mm outer diameter, "
                                  f"{self.depth:g} mm axial length and free split travel.")
        if self.owned_part or self.print_material:
            owner = self.owned_part or "existing shaft"
            material = self.print_material or "the selected material"
            parts[0]["role"] = f"Clamp for {owner} with a {self.stem_diameter_mm:g} mm shaft."
            parts[0]["assembly"] = (f"Print the clamp in {material} with the bore axis vertical. "
                                    f"Deburr the bore and tighten gradually on {owner}.")
        return parts

    def proposal(self):
        question = ("Check the printed bore, grip and shaft surface on a sample first."
                    if self.outside_diameter_mm else
                    "The support-to-base position and contact height require measurement.")
        return dict(
            title="Threaded stem support", overview="Split clamp with an installed catalog screw.",
            threaded_mount=self.model_dump(), components=self.components(),
            steps=[dict(name="Install the stem and seat the screw",
                        instruction="Pass the stem through the free bore and engage the screw.",
                        component_keys=[BODY, SCREW], moving_key=None, translation_mm=[0, 0, 0])],
            software=dict(controller="Manual clamp", interfaces=[],
                          setup=["Install the clamp on the measured stem."],
                          checks=["Verify alignment and clamping force on the physical assembly."]),
            open_questions=[question],
        )


@lru_cache(maxsize=6)
def _catalog_screw(diameter, pitch, length):
    from bd_warehouse.fastener import SocketHeadCapScrew

    source = SocketHeadCapScrew(f"M{diameter:g}-{pitch:g}", length, "iso4762", simple=False)
    core, *thread = source.solids()
    merged = core.fuse(*thread)
    if len(merged.solids()) != 1 or not merged.is_valid:
        # Some catalog thread ends meet the core within OCCT's sewing tolerance.
        merged = core.fuse(*thread, tol=.0001)
    if len(merged.solids()) != 1 or not merged.is_valid:
        raise ValueError("The catalog screw did not produce one valid threaded solid.")
    return merged.solids()[0]


@lru_cache(maxsize=8)
def _local_solid(spec, key):
    from build123d import Matrix, Plane, Solid

    screw = _catalog_screw(spec.thread_diameter_mm, spec.thread_pitch_mm, spec.screw_length)
    if key == SCREW:
        return screw.translate((0, spec.head_radius, 0))
    if key != BODY:
        raise ValueError("Unknown threaded mount member.")
    if spec.outside_diameter_mm:
        reach = spec.outside_diameter_mm / 2
        stock = Solid.make_cylinder(reach, spec.depth,
                                    Plane(origin=(spec.shaft_x, 0, 0), z_dir=(0, 1, 0)))
    else:
        reach = 12.
        stock = Solid.make_box(12 - spec.left, spec.depth, _HEIGHT).translate(
            (spec.left, 0, -_HEIGHT / 2))
    bore = Solid.make_cylinder(spec.bore_radius, spec.depth + 2,
                               Plane(origin=(spec.shaft_x, -1, 0), z_dir=(0, 1, 0)))
    slit = Solid.make_box(reach + 1 - spec.shaft_x, spec.depth + 2, _SLIT).translate(
        (spec.shaft_x, -1, spec.split_z - _SLIT / 2))
    clearance = Solid.make_cylinder(spec.thread_diameter_mm/2 + .3,
                                    spec.seat_z - spec.split_z + 1).translate(
        (0, spec.depth/2, spec.split_z))
    # Scale only XY about the screw axis. This preserves both pitch and installed
    # helical phase. The cutter only touches the lower ear below the opened slit.
    scale = 1 + 2 * _RADIAL_RELIEF / spec.thread_diameter_mm
    cutter = screw.transform_geometry(Matrix([[scale, 0, 0, 0], [0, scale, 0, 0],
                                               [0, 0, 1, 0], [0, 0, 0, 1]]))
    bottom = -spec.screw_length - 1 if spec.outside_diameter_mm else -_HEIGHT - 1
    lower = Solid.make_box(24, 24, spec.split_z - spec.seat_z - bottom).translate(
        (-12, -12, bottom))
    taps = cutter.intersect(lower).solids()
    if len(taps) != 1:
        raise ValueError("The lower ear needs one continuous thread cutter.")
    tap = taps[0].translate((0, spec.depth/2, spec.seat_z))
    cuts = [bore, slit, clearance, tap]
    if spec.outside_diameter_mm:
        cuts.append(Solid.make_cylinder(spec.head_radius + .2, 2*reach).translate(
            (0, spec.depth/2, spec.seat_z)))
        # Open the tap pilot through the far side, leaving relief beyond the screw tip.
        cuts.append(Solid.make_cylinder((spec.thread_diameter_mm-spec.thread_pitch_mm)/2,
                                        reach + spec.split_z + 1).translate(
            (0, spec.depth/2, -reach-1)))
    body = stock.cut(*cuts)
    if len(body.solids()) != 1 or not body.is_valid:
        raise ValueError("The tapped clamp did not produce one valid solid.")
    return body.solids()[0]


def component_body(recipe, key):
    # Exporters can attach triangulation to OCCT topology shared by located copies.
    # Keep those mutations away from the source used to cut a later mating part.
    with _CAD_LOCK:
        return deepcopy(_local_solid(MountSpec.model_validate(recipe), key))


def build_mount(spec):
    with _CAD_LOCK:
        for key in (SCREW, BODY):
            _local_solid(spec, key)


@lru_cache(maxsize=6)
def _local_mesh(spec, key):
    vertices, faces = deepcopy(_local_solid(spec, key)).tessellate(0.015, 0.08)
    return [tuple(v) for v in vertices], faces


def component_mesh(recipe, key):
    with _CAD_LOCK:
        return _local_mesh(MountSpec.model_validate(recipe), key)
