"""Coordinated IFC4 data hall & MEP routing model (dc_model hall_seed000_d000).

Self-contained generator script using ifcopenshell==0.8.4 and numpy only.
All architectural, structural, equipment, fire-protection, and MEP dimensions
are reconciled from sheets A-101, A-301, A-601, A-602, M-101, E-101, F-101
and baked in as literals.

Usage:
    python3 output/solution.py [OUT_PATH]
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Dict, List, Tuple

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.system
import ifcopenshell.api.unit
import numpy as np


# ---------------------------------------------------------------------------
# Reconciled Drawing Constants (all lengths in mm unless noted)
# ---------------------------------------------------------------------------

ROOM_W = 27000.0  # X: 0 .. 27000 (45 tiles A..AS @ 600 mm)
ROOM_D = 21000.0  # Y: 0 .. 21000 (35 tiles 01..35 @ 600 mm)
TILE_SIZE = 600.0

# Vertical datum (A-602 General Construction Data & A-301)
Z_FINISHED_FLOOR = 0.0
ACCESS_FLOOR_THK = 35.0          # Z = -35 .. 0
Z_STRUCT_SLAB_TOP = -600.0       # Under-floor clear plenum: -600 .. -35 (565 mm)
STRUCT_SLAB_THK = 200.0          # Z = -800 .. -600
Z_CEILING_SOFFIT = 3600.0        # Clear height to soffit
CEILING_SLAB_THK = 200.0         # Z = 3600 .. 3800
WALL_THK = 200.0                 # Exterior walls outside [0..27000] x [0..21000]
MIN_CLEAR_HEIGHT = 2600.0

# Structural columns (A-101, F-101): 500 x 500 mm full height (-600 .. 3600)
COL_SIZE = 500.0
COL_GRID_X = [8400.0, 16800.0, 25200.0]
COL_GRID_Y = [8400.0, 16800.0]

# Cabinets (A-601): 119 x C1 (600x1200x2000) + 9 x N1 (800x1200x2000) = 128 total
RACK_DEPTH = 1200.0
RACK_HEIGHT = 2000.0
RACK_W_C1 = 600.0
RACK_W_N1 = 800.0
RACK_RU = 42

# Row definitions from A-601 Table 1 & A-101:
# (row_id, facing, y_centre, sequence_west_to_east)
# West half starts X = 1800 (Tile D); East half starts X = 11400 (Tile T) after CA.
ROW_SPECS = [
    ("A", "SOUTH", 3000.0, [
        ("C1", 4), ("CU", 1), ("C1", 3), ("N1", 1), ("C1", 3), ("CU", 1),
        ("CA", 11400.0),
        ("C1", 6), ("SP", 1), ("CU", 1), ("C1", 5),
    ]),
    ("B", "NORTH", 6000.0, [
        ("C1", 4), ("CU", 1), ("C1", 5), ("N1", 2), ("CU", 1),
        ("CA", 11400.0),
        ("C1", 7), ("SP", 1), ("CU", 1), ("C1", 5),
    ]),
    ("C", "SOUTH", 8400.0, [
        ("C1", 3), ("CU", 1), ("C1", 6), ("GAP1200", 1), ("CU", 1),
        ("CA", 11400.0),
        ("N1", 1), ("C1", 4), ("CU", 1), ("SP", 1), ("C1", 1), ("GAP1200", 1), ("C1", 3),
    ]),
    ("D", "NORTH", 11400.0, [
        ("C1", 4), ("CU", 1), ("C1", 3), ("N1", 2), ("C1", 2), ("CU", 1),
        ("CA", 11400.0),
        ("C1", 7), ("SP", 1), ("CU", 1), ("C1", 5),
    ]),
    ("E", "SOUTH", 13800.0, [
        ("C1", 4), ("CU", 1), ("C1", 5), ("N1", 1), ("C1", 1), ("CU", 1),
        ("CA", 11400.0),
        ("C1", 6), ("SP", 1), ("CU", 1), ("C1", 5),
    ]),
    ("F", "NORTH", 16800.0, [
        ("C1", 4), ("CU", 1), ("C1", 5), ("GAP1200", 1), ("CU", 1),
        ("CA", 11400.0),
        ("N1", 2), ("C1", 5), ("GAP1200", 1), ("CU", 1), ("C1", 4),
    ]),
]

# Perimeter CRAHs (A-601 Table 2 & M-101): 1200 W x 900 D x 2000 H, facing NORTH
PERIMETER_CRAHS = [
    ("CRAH-01", 600.0, 0.0, "B01"),
    ("CRAH-02", 9000.0, 0.0, "P01"),
    ("CRAH-03", 16800.0, 0.0, "AC01"),
    ("CRAH-04", 25200.0, 0.0, "AQ01"),
]
PERIMETER_CRAH_W = 1200.0
PERIMETER_CRAH_D = 900.0
INROW_CRAH_W = 600.0
INROW_CRAH_D = 1200.0
CRAH_H = 2000.0

# PDUs (A-601 Table 3 & E-101): 762 W x 913 D x 1959 H, 225 kVA, 1800 mm dedicated space above
PDU_W = 762.0
PDU_D = 913.0
PDU_H = 1959.0
PDU_DEDICATED_MM = 1800.0
PDU_WORKING_MM = 900.0
# Each PDU sits 1800 mm east of its row's east end, flush with its row's front face
PDU_SPECS = [
    ("PDU-01", "A", "AJ05", 21000.0, 2400.0, "SOUTH"),
    ("PDU-02", "B", "AK10", 21600.0, 6600.0 - PDU_D, "NORTH"),
    ("PDU-03", "C", "AJ14", 21200.0, 7800.0, "SOUTH"),
    ("PDU-04", "D", "AK19", 21600.0, 12000.0 - PDU_D, "NORTH"),
    ("PDU-05", "E", "AJ23", 21000.0, 13200.0, "SOUTH"),
    ("PDU-06", "F", "AK28", 22000.0, 17400.0 - PDU_D, "NORTH"),
]

# Cold-Aisle Containment (A-602 & A-101)
CAC_ROOF_W = 1400.0       # 1200 clear aisle + 2 x 100 mm lip onto cabinet tops
CAC_ROOF_THK = 55.5
CAC_ROOF_Z0 = 2000.0      # Underside at +2000, top at +2055.5
CAC_DOOR_THK = 60.0
CAC_DOOR_W = 1200.0       # Clear aisle width
CAC_DOOR_H = 2055.5
CAC_AISLES = [
    ("CAC-BC", "Rows B / C", 7200.0, [(1800.0, 10200.0), (11400.0, 19800.0)]),
    ("CAC-DE", "Rows D / E", 12600.0, [(1800.0, 10200.0), (11400.0, 19800.0)]),
]

# Sprinklers (F-101 & A-301): 63 ceiling heads + 16 in-aisle heads = 79 heads
SPRINKLER_CEIL_Z = 3346.0      # 3600 soffit - 254 mm
SPRINKLER_AISLE_Z = 1890.0     # Under containment roof (+2000)
SPRINKLER_STANDOFF = 460.0
SPRINKLER_HEAD_R = 25.0
SPRINKLER_HEAD_H = 50.0        # Deflector at bottom face (Z = deflect_z .. deflect_z + 50)
SPRINKLER_CEIL_XS = [1500.0 + 3000.0 * i for i in range(9)]   # 1500 .. 25500
SPRINKLER_CEIL_YS = [1500.0 + 3000.0 * j for j in range(7)]   # 1500 .. 19500
SPRINKLER_AISLE_XS = [
    2300.0, 2300.0 + 7400.0 / 3.0, 2300.0 + 14800.0 / 3.0, 9700.0,
    11900.0, 11900.0 + 7400.0 / 3.0, 11900.0 + 14800.0 / 3.0, 19300.0,
]
SPRINKLER_AISLE_YS = [7200.0, 12600.0]

# MEP Service Entry (M-101 & E-101): West wall X = 0, Y = 9900 (Hot Aisle CD)
ENTRY_X = 0.0
ENTRY_Y = 9900.0

# MEP Pathway Section Sizes (A-602)
CT_W = 603.0
CT_H = 127.0
BW_W = 120.0
BW_H = 147.0
CHW_OD = 114.3
CHW_INSUL = 25.4
CHW_OUTER_D = CHW_OD + 2.0 * CHW_INSUL  # 165.1 mm (clash-checked OD)
CHW_OUTER_R = CHW_OUTER_D / 2.0         # 82.55 mm

# MEP Tier Elevations (centreline Z in mm relative to Finished Floor = 0)
# - Power Busway: Overhead clear-height compliant, >= 589 mm below ceiling sprinklers
# - Telecom Cable Tray: Under-floor plenum (-200 .. -73), >= 2683 mm below busway, 38 mm below access floor
# - Chilled Water Pipe: Under-floor plenum (-532.55 .. -367.45), 167.45 mm below tray, 67.45 mm above struct slab
Z_BW_CENTER = 2683.5   # Z = [2610.0 .. 2757.0]
Z_CT_CENTER = -136.5   # Z = [-200.0 .. -73.0]
Z_CHW_CENTER = -450.0  # Z = [-532.55 .. -367.45]

# Spine & header coordinates
SPINE_X = 1800.0       # Start of all 6 rack rows (Tile D)
HEADER_END_X = 17600.0 # Covers 85.9%..91.9% of all 6 rows & reaches all 18 in-row CRAHs
CHW_SOUTH_Y = 1800.0   # Serves all 4 perimeter CRAHs (Y=0..900) within 1350..1806 mm
CHW_SOUTH_END_X = 24600.0
HOT_AISLE_YS = [4500.0, 9900.0, 15300.0]


# ---------------------------------------------------------------------------
# Geometry & IFC Helpers
# ---------------------------------------------------------------------------

def tile_address(x_mm: float, y_mm: float) -> str:
    col_idx = int(x_mm // TILE_SIZE)
    row_idx = int(y_mm // TILE_SIZE) + 1
    if col_idx < 26:
        col_str = chr(ord("A") + col_idx)
    else:
        col_str = "A" + chr(ord("A") + col_idx - 26)
    return f"{col_str}{row_idx:02d}"


def make_placement_matrix(cx_mm: float, cy_mm: float, z0_mm: float, yaw_deg: float = 0.0) -> np.ndarray:
    """4x4 placement matrix with translation in METRES (for ifcopenshell.api)."""
    rad = math.radians(yaw_deg)
    c, s = math.cos(rad), math.sin(rad)
    m = np.eye(4, dtype=float)
    m[0, 0] = c
    m[0, 1] = -s
    m[1, 0] = s
    m[1, 1] = c
    m[0, 3] = cx_mm / 1000.0
    m[1, 3] = cy_mm / 1000.0
    m[2, 3] = z0_mm / 1000.0
    return m


def make_box_rep(
    model: ifcopenshell.file,
    body_ctx,
    x_dim_mm: float,
    y_dim_mm: float,
    z_height_mm: float,
):
    """Create an IfcShapeRepresentation for a centred rectangular prism extruded +Z (in mm)."""
    pos2d = model.createIfcAxis2Placement2D(
        model.createIfcCartesianPoint((0.0, 0.0)),
        model.createIfcDirection((1.0, 0.0)),
    )
    profile = model.createIfcRectangleProfileDef("AREA", None, pos2d, float(x_dim_mm), float(y_dim_mm))
    pos3d = model.createIfcAxis2Placement3D(
        model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
        model.createIfcDirection((0.0, 0.0, 1.0)),
        model.createIfcDirection((1.0, 0.0, 0.0)),
    )
    solid = model.createIfcExtrudedAreaSolid(
        profile,
        pos3d,
        model.createIfcDirection((0.0, 0.0, 1.0)),
        float(z_height_mm),
    )
    return model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])


def make_slab_with_column_voids_rep(
    model: ifcopenshell.file,
    body_ctx,
    w_mm: float,
    d_mm: float,
    h_mm: float,
    col_centers: List[Tuple[float, float]],
    col_size_mm: float,
):
    """Create a 2D-profile IfcExtrudedAreaSolid for AccessFloor with column cutouts."""
    def rect_poly_2d(x0: float, y0: float, x1: float, y1: float):
        pts = [
            model.createIfcCartesianPoint((float(x0), float(y0))),
            model.createIfcCartesianPoint((float(x1), float(y0))),
            model.createIfcCartesianPoint((float(x1), float(y1))),
            model.createIfcCartesianPoint((float(x0), float(y1))),
        ]
        pts.append(pts[0])
        return model.createIfcPolyline(pts)

    outer = rect_poly_2d(0.0, 0.0, w_mm, d_mm)
    half = col_size_mm / 2.0
    inners = [
        rect_poly_2d(cx - half, cy - half, cx + half, cy + half)
        for cx, cy in col_centers
    ]
    profile = model.createIfcArbitraryProfileDefWithVoids("AREA", None, outer, inners)
    pos3d = model.createIfcAxis2Placement3D(
        model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
        model.createIfcDirection((0.0, 0.0, 1.0)),
        model.createIfcDirection((1.0, 0.0, 0.0)),
    )
    solid = model.createIfcExtrudedAreaSolid(
        profile,
        pos3d,
        model.createIfcDirection((0.0, 0.0, 1.0)),
        float(h_mm),
    )
    return model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])


def make_cyl_z_rep(
    model: ifcopenshell.file,
    body_ctx,
    radius_mm: float,
    height_mm: float,
):
    """Create an IfcShapeRepresentation for a vertical cylinder extruded +Z (in mm)."""
    pos2d = model.createIfcAxis2Placement2D(
        model.createIfcCartesianPoint((0.0, 0.0)),
        model.createIfcDirection((1.0, 0.0)),
    )
    profile = model.createIfcCircleProfileDef("AREA", None, pos2d, float(radius_mm))
    pos3d = model.createIfcAxis2Placement3D(
        model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
        model.createIfcDirection((0.0, 0.0, 1.0)),
        model.createIfcDirection((1.0, 0.0, 0.0)),
    )
    solid = model.createIfcExtrudedAreaSolid(
        profile,
        pos3d,
        model.createIfcDirection((0.0, 0.0, 1.0)),
        float(height_mm),
    )
    return model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])


def make_pipe_segment_matrix_and_rep(
    model: ifcopenshell.file,
    body_ctx,
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    radius_mm: float,
):
    """Create placement matrix (metres) and circular SweptSolid (mm) from p0 to p1."""
    v = np.array([p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]], dtype=float)
    length = float(np.linalg.norm(v))
    assert length > 1e-6, f"Zero-length pipe segment: {p0} -> {p1}"
    z_axis = v / length
    # Choose an orthogonal local X axis
    ref = np.array([0.0, 0.0, 1.0]) if abs(z_axis[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    x_axis = np.cross(ref, z_axis)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)

    m = np.eye(4, dtype=float)
    m[:3, 0] = x_axis
    m[:3, 1] = y_axis
    m[:3, 2] = z_axis
    m[0, 3] = p0[0] / 1000.0
    m[1, 3] = p0[1] / 1000.0
    m[2, 3] = p0[2] / 1000.0

    rep = make_cyl_z_rep(model, body_ctx, radius_mm, length)
    return m, rep, length


def add_pset(model: ifcopenshell.file, product, pset_name: str, props: Dict):
    pset = ifcopenshell.api.pset.add_pset(model, product=product, name=pset_name)
    ifcopenshell.api.pset.edit_pset(model, pset=pset, properties=props)


def create_element(
    model: ifcopenshell.file,
    storey,
    body_ctx,
    ifc_class: str,
    name: str,
    predefined_type: str | None,
    object_type: str | None,
    matrix: np.ndarray,
    rep,
):
    kwargs = {"ifc_class": ifc_class, "name": name}
    if predefined_type is not None:
        kwargs["predefined_type"] = predefined_type
    elem = ifcopenshell.api.root.create_entity(model, **kwargs)
    if object_type is not None:
        elem.ObjectType = object_type
    ifcopenshell.api.spatial.assign_container(model, products=[elem], relating_structure=storey)
    ifcopenshell.api.geometry.edit_object_placement(model, product=elem, matrix=matrix)
    ifcopenshell.api.geometry.assign_representation(model, product=elem, representation=rep)
    return elem


# ---------------------------------------------------------------------------
# Main Model Builder
# ---------------------------------------------------------------------------

def build_model(out_path: str) -> None:
    model = ifcopenshell.api.project.create_file(version="IFC4")
    project = ifcopenshell.api.root.create_entity(model, ifc_class="IfcProject", name="dc_model_hall_seed000_d000")

    # Millimetre project length units
    length_unit = ifcopenshell.api.unit.add_si_unit(model, unit_type="LENGTHUNIT", prefix="MILLI")
    area_unit = ifcopenshell.api.unit.add_si_unit(model, unit_type="AREAUNIT")
    vol_unit = ifcopenshell.api.unit.add_si_unit(model, unit_type="VOLUMEUNIT")
    ifcopenshell.api.unit.assign_unit(model, units=[length_unit, area_unit, vol_unit])

    # Geometric contexts
    model_ctx = ifcopenshell.api.context.add_context(model, context_type="Model")
    body_ctx = ifcopenshell.api.context.add_context(
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=model_ctx,
    )

    # Spatial structure: Project -> Site -> Building -> BuildingStorey
    site = ifcopenshell.api.root.create_entity(model, ifc_class="IfcSite", name="DataCenterSite")
    building = ifcopenshell.api.root.create_entity(model, ifc_class="IfcBuilding", name="DataHallBuilding")
    storey = ifcopenshell.api.root.create_entity(model, ifc_class="IfcBuildingStorey", name="DataHall_L01")
    storey.Elevation = 0.0

    ifcopenshell.api.aggregate.assign_object(model, products=[site], relating_object=project)
    ifcopenshell.api.aggregate.assign_object(model, products=[building], relating_object=site)
    ifcopenshell.api.aggregate.assign_object(model, products=[storey], relating_object=building)

    # Set identity placements for spatial containers
    for sp in (site, building, storey):
        ifcopenshell.api.geometry.edit_object_placement(model, product=sp, matrix=np.eye(4))

    # ------------------------------------------------------------------
    # 1. Room Shell: Slabs & Exterior Walls
    # ------------------------------------------------------------------
    # Structural floor slab: Z = -800 .. -600
    struct_slab = create_element(
        model, storey, body_ctx, "IfcSlab", "StructuralFloorSlab", "BASESLAB", "StructuralSlab",
        make_placement_matrix(ROOM_W / 2.0, ROOM_D / 2.0, Z_STRUCT_SLAB_TOP - STRUCT_SLAB_THK),
        make_box_rep(model, body_ctx, ROOM_W, ROOM_D, STRUCT_SLAB_THK),
    )
    add_pset(model, struct_slab, "Pset_DCM_Structure", {"TopElevationMm": Z_STRUCT_SLAB_TOP, "ThicknessMm": STRUCT_SLAB_THK})

    # Access floor: Z = -35 .. 0 (with 500x500 column cutouts for zero hard clash)
    col_centers = [(cx, cy) for cx in COL_GRID_X for cy in COL_GRID_Y]
    access_floor = create_element(
        model, storey, body_ctx, "IfcSlab", "AccessFloor", "FLOOR", "AccessFloor",
        make_placement_matrix(0.0, 0.0, Z_FINISHED_FLOOR - ACCESS_FLOOR_THK),
        make_slab_with_column_voids_rep(model, body_ctx, ROOM_W, ROOM_D, ACCESS_FLOOR_THK, col_centers, COL_SIZE),
    )
    add_pset(model, access_floor, "Pset_DCM_AccessFloor", {"TopElevationMm": Z_FINISHED_FLOOR, "ThicknessMm": ACCESS_FLOOR_THK, "TileSizeMm": TILE_SIZE})

    # Ceiling slab: Z = 3600 .. 3800
    ceil_slab = create_element(
        model, storey, body_ctx, "IfcSlab", "CeilingSlab", "ROOF", "CeilingSlab",
        make_placement_matrix(ROOM_W / 2.0, ROOM_D / 2.0, Z_CEILING_SOFFIT),
        make_box_rep(model, body_ctx, ROOM_W, ROOM_D, CEILING_SLAB_THK),
    )
    add_pset(model, ceil_slab, "Pset_DCM_Structure", {"SoffitElevationMm": Z_CEILING_SOFFIT, "ThicknessMm": CEILING_SLAB_THK})

    # Exterior walls outside [0..ROOM_W] x [0..ROOM_D], full height -600 .. 3600
    wall_h = Z_CEILING_SOFFIT - Z_STRUCT_SLAB_TOP
    wall_defs = [
        ("Wall-South", ROOM_W / 2.0, -WALL_THK / 2.0, ROOM_W + 2 * WALL_THK, WALL_THK),
        ("Wall-North", ROOM_W / 2.0, ROOM_D + WALL_THK / 2.0, ROOM_W + 2 * WALL_THK, WALL_THK),
        ("Wall-West", -WALL_THK / 2.0, ROOM_D / 2.0, WALL_THK, ROOM_D),
        ("Wall-East", ROOM_W + WALL_THK / 2.0, ROOM_D / 2.0, WALL_THK, ROOM_D),
    ]
    for wname, wcx, wcy, wx, wy in wall_defs:
        create_element(
            model, storey, body_ctx, "IfcWall", wname, "SOLIDWALL", "PerimeterWall",
            make_placement_matrix(wcx, wcy, Z_STRUCT_SLAB_TOP),
            make_box_rep(model, body_ctx, wx, wy, wall_h),
        )

    # ------------------------------------------------------------------
    # 2. Structural Columns (6 columns, 500 x 500, Z = -600 .. 3600)
    # ------------------------------------------------------------------
    grid_x_labels = ["A", "B", "C"]
    grid_y_labels = ["1", "2"]
    for ix, cx in enumerate(COL_GRID_X):
        for iy, cy in enumerate(COL_GRID_Y):
            gref = f"{grid_x_labels[ix]}{grid_y_labels[iy]}"
            col = create_element(
                model, storey, body_ctx, "IfcColumn", f"COL-{gref}", "COLUMN", "StructuralColumn",
                make_placement_matrix(cx, cy, Z_STRUCT_SLAB_TOP),
                make_box_rep(model, body_ctx, COL_SIZE, COL_SIZE, wall_h),
            )
            add_pset(model, col, "Pset_DCM_Column", {
                "GridRef": gref,
                "WidthMm": COL_SIZE,
                "DepthMm": COL_SIZE,
                "BaseElevationMm": Z_STRUCT_SLAB_TOP,
                "TopElevationMm": Z_CEILING_SOFFIT,
            })

    # ------------------------------------------------------------------
    # 3. Racks (128 cabinets) & In-Row CRAHs (18 units)
    # ------------------------------------------------------------------
    for row_id, facing, y_c, seq in ROW_SPECS:
        yaw = 0.0 if facing == "NORTH" else 180.0
        x_cur = 1800.0
        rack_num = 0
        crah_num = 0
        for kind, val in seq:
            if kind == "CA":
                x_cur = float(val)
            elif kind in ("C1", "N1"):
                w = RACK_W_C1 if kind == "C1" else RACK_W_N1
                for _ in range(int(val)):
                    rack_num += 1
                    tag = f"RACK-{row_id}{rack_num:02d}"
                    cx = x_cur + w / 2.0
                    tile = tile_address(x_cur, y_c - RACK_DEPTH / 2.0)
                    rk = create_element(
                        model, storey, body_ctx, "IfcFurniture", tag, "USERDEFINED", "Rack",
                        make_placement_matrix(cx, y_c, Z_FINISHED_FLOOR, yaw),
                        make_box_rep(model, body_ctx, w, RACK_DEPTH, RACK_HEIGHT),
                    )
                    add_pset(model, rk, "Pset_DCM_Rack", {
                        "Row": row_id,
                        "CabinetType": kind,
                        "Tile": tile,
                        "Facing": facing,
                        "WidthMm": w,
                        "DepthMm": RACK_DEPTH,
                        "HeightMm": RACK_HEIGHT,
                        "RU": RACK_RU,
                    })
                    x_cur += w
            elif kind == "CU":
                for _ in range(int(val)):
                    crah_num += 1
                    tag = f"CRAH-{row_id}{crah_num:02d}"
                    cx = x_cur + INROW_CRAH_W / 2.0
                    tile = tile_address(x_cur, y_c - INROW_CRAH_D / 2.0)
                    cu = create_element(
                        model, storey, body_ctx, "IfcUnitaryEquipment", tag, "AIRHANDLER", "CRAH",
                        make_placement_matrix(cx, y_c, Z_FINISHED_FLOOR, yaw),
                        make_box_rep(model, body_ctx, INROW_CRAH_W, INROW_CRAH_D, CRAH_H),
                    )
                    add_pset(model, cu, "Pset_DCM_CRAH", {
                        "Placement": "IN-ROW",
                        "Row": row_id,
                        "Tile": tile,
                        "Facing": facing,
                        "WidthMm": INROW_CRAH_W,
                        "DepthMm": INROW_CRAH_D,
                        "HeightMm": CRAH_H,
                        "CapacityKw": 50.0,
                        "AirflowM3h": 8000.0,
                    })
                    x_cur += INROW_CRAH_W
            elif kind == "SP":
                x_cur += 600.0 * int(val)
            elif kind == "GAP1200":
                x_cur += 1200.0 * int(val)

    # ------------------------------------------------------------------
    # 4. Perimeter CRAHs (4 units)
    # ------------------------------------------------------------------
    for tag, x0, y0, tile in PERIMETER_CRAHS:
        cx = x0 + PERIMETER_CRAH_W / 2.0
        cy = y0 + PERIMETER_CRAH_D / 2.0
        cu = create_element(
            model, storey, body_ctx, "IfcUnitaryEquipment", tag, "AIRHANDLER", "CRAH",
            make_placement_matrix(cx, cy, Z_FINISHED_FLOOR, 0.0),
            make_box_rep(model, body_ctx, PERIMETER_CRAH_W, PERIMETER_CRAH_D, CRAH_H),
        )
        add_pset(model, cu, "Pset_DCM_CRAH", {
            "Placement": "PERIMETER",
            "Tile": tile,
            "Facing": "NORTH",
            "WidthMm": PERIMETER_CRAH_W,
            "DepthMm": PERIMETER_CRAH_D,
            "HeightMm": CRAH_H,
            "CapacityKw": 100.0,
            "AirflowM3h": 20000.0,
        })

    # ------------------------------------------------------------------
    # 5. Power Distribution Units (6 PDUs)
    # ------------------------------------------------------------------
    for tag, row_id, tile, x0, y0, facing in PDU_SPECS:
        yaw = 0.0 if facing == "NORTH" else 180.0
        cx = x0 + PDU_W / 2.0
        cy = y0 + PDU_D / 2.0
        pdu = create_element(
            model, storey, body_ctx, "IfcElectricDistributionBoard", tag, "DISTRIBUTIONBOARD", "PDU",
            make_placement_matrix(cx, cy, Z_FINISHED_FLOOR, yaw),
            make_box_rep(model, body_ctx, PDU_W, PDU_D, PDU_H),
        )
        add_pset(model, pdu, "Pset_DCM_PDU", {
            "Row": row_id,
            "Tile": tile,
            "Facing": facing,
            "RatingKva": 225.0,
            "WidthMm": PDU_W,
            "DepthMm": PDU_D,
            "HeightMm": PDU_H,
            "DedicatedSpaceMm": PDU_DEDICATED_MM,
            "WorkingSpaceMm": PDU_WORKING_MM,
        })

    # ------------------------------------------------------------------
    # 6. Cold-Aisle Containment (2 aisles: 4 roof panels + 8 end doors)
    # ------------------------------------------------------------------
    for mark, aisle_desc, y_c, spans in CAC_AISLES:
        for idx, (xa, xb) in enumerate(spans, start=1):
            length = xb - xa
            roof = create_element(
                model, storey, body_ctx, "IfcCovering", f"{mark}-ROOF-{idx}", "CEILING", "ContainmentRoof",
                make_placement_matrix((xa + xb) / 2.0, y_c, CAC_ROOF_Z0),
                make_box_rep(model, body_ctx, length, CAC_ROOF_W, CAC_ROOF_THK),
            )
            add_pset(model, roof, "Pset_DCM_Containment", {
                "Mark": mark,
                "Aisle": aisle_desc,
                "Part": "Roof",
                "WidthMm": CAC_ROOF_W,
                "ThicknessMm": CAC_ROOF_THK,
                "UndersideElevationMm": CAC_ROOF_Z0,
            })
            # End doors placed flush outside [xa, xb] so zero overlap with roof or racks
            for d_idx, d_cx in enumerate([xa - CAC_DOOR_THK / 2.0, xb + CAC_DOOR_THK / 2.0], start=1):
                door = create_element(
                    model, storey, body_ctx, "IfcDoor", f"{mark}-DOOR-{idx}-{d_idx}", "DOOR", "ContainmentDoor",
                    make_placement_matrix(d_cx, y_c, Z_FINISHED_FLOOR),
                    make_box_rep(model, body_ctx, CAC_DOOR_THK, CAC_DOOR_W, CAC_DOOR_H),
                )
                add_pset(model, door, "Pset_DCM_Containment", {
                    "Mark": mark,
                    "Aisle": aisle_desc,
                    "Part": "EndDoor",
                    "ThicknessMm": CAC_DOOR_THK,
                    "WidthMm": CAC_DOOR_W,
                    "HeightMm": CAC_DOOR_H,
                })

    # ------------------------------------------------------------------
    # 7. Fire Sprinklers (63 ceiling + 16 in-aisle = 79 heads)
    # ------------------------------------------------------------------
    spr_idx = 0
    for iy, sy in enumerate(SPRINKLER_CEIL_YS, start=1):
        for ix, sx in enumerate(SPRINKLER_CEIL_XS, start=1):
            spr_idx += 1
            spr = create_element(
                model, storey, body_ctx, "IfcFireSuppressionTerminal",
                f"SPR-C{spr_idx:02d}", "SPRINKLER", "CeilingSprinkler",
                make_placement_matrix(sx, sy, SPRINKLER_CEIL_Z),
                make_cyl_z_rep(model, body_ctx, SPRINKLER_HEAD_R, SPRINKLER_HEAD_H),
            )
            add_pset(model, spr, "Pset_DCM_Sprinkler", {
                "SprinklerType": "CEILING",
                "DeflectorElevationMm": SPRINKLER_CEIL_Z,
                "StandoffMm": SPRINKLER_STANDOFF,
            })

    in_idx = 0
    for sy in SPRINKLER_AISLE_YS:
        for sx in SPRINKLER_AISLE_XS:
            in_idx += 1
            spr = create_element(
                model, storey, body_ctx, "IfcFireSuppressionTerminal",
                f"SPR-A{in_idx:02d}", "SPRINKLER", "InAisleSprinkler",
                make_placement_matrix(sx, sy, SPRINKLER_AISLE_Z),
                make_cyl_z_rep(model, body_ctx, SPRINKLER_HEAD_R, SPRINKLER_HEAD_H),
            )
            add_pset(model, spr, "Pset_DCM_Sprinkler", {
                "SprinklerType": "IN_AISLE",
                "DeflectorElevationMm": SPRINKLER_AISLE_Z,
                "StandoffMm": SPRINKLER_STANDOFF,
            })

    # ------------------------------------------------------------------
    # 8. Coordinated MEP Routing (3 connected networks, zero hard clashes)
    #    All junctions are butt-jointed flush (0.000 mm overlap, 0.000 mm gap).
    # ------------------------------------------------------------------
    sys_telecom = ifcopenshell.api.system.add_system(model, ifc_class="IfcDistributionSystem")
    sys_telecom.Name = "Telecom_CableTray"
    sys_telecom.PredefinedType = "DATA"

    sys_power = ifcopenshell.api.system.add_system(model, ifc_class="IfcDistributionSystem")
    sys_power.Name = "Power_Busway"
    sys_power.PredefinedType = "ELECTRICAL"

    sys_chw = ifcopenshell.api.system.add_system(model, ifc_class="IfcDistributionSystem")
    sys_chw.Name = "ChilledWater"
    sys_chw.PredefinedType = "CHILLEDWATER"

    def add_rect_segment(
        system,
        ifc_class: str,
        predef: str,
        obj_type: str,
        name: str,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z_center: float,
        h_mm: float,
        pset_name: str,
        props: Dict,
    ):
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        z0 = z_center - h_mm / 2.0
        elem = create_element(
            model, storey, body_ctx, ifc_class, name, predef, obj_type,
            make_placement_matrix(cx, cy, z0),
            make_box_rep(model, body_ctx, dx, dy, h_mm),
        )
        ifcopenshell.api.system.assign_system(model, products=[elem], system=system)
        add_pset(model, elem, pset_name, props)
        return elem

    # --- 8A. Power Busway (BW-1, 120 W x 147 H, Overhead Z_center = 2683.5) ---
    bw_base_props = {
        "Service": "Power",
        "Mark": "BW-1",
        "WidthMm": BW_W,
        "HeightMm": BW_H,
        "ElevationMm": Z_BW_CENTER,
        "Tier": "Overhead",
        "MaxSupportSpacingMm": 1500.0,
    }
    # Entry stub: X = 0 .. (SPINE_X - BW_W/2), Y = 9900
    add_rect_segment(
        sys_power, "IfcCableSegment", "BUSBARSEGMENT", "Busway", "BW-ENTRY",
        ENTRY_X, SPINE_X - BW_W / 2.0, ENTRY_Y - BW_W / 2.0, ENTRY_Y + BW_W / 2.0,
        Z_BW_CENTER, BW_H, "Pset_DCM_Busway", dict(bw_base_props, SegmentRole="Entry"),
    )
    # N-S Spine: X = SPINE_X, Y = (4500 - BW_W/2) .. (15300 + BW_W/2)
    add_rect_segment(
        sys_power, "IfcCableSegment", "BUSBARSEGMENT", "Busway", "BW-SPINE",
        SPINE_X - BW_W / 2.0, SPINE_X + BW_W / 2.0,
        HOT_AISLE_YS[0] - BW_W / 2.0, HOT_AISLE_YS[-1] + BW_W / 2.0,
        Z_BW_CENTER, BW_H, "Pset_DCM_Busway", dict(bw_base_props, SegmentRole="Spine"),
    )
    # 3 E-W Hot-Aisle Headers: X = (SPINE_X + BW_W/2) .. HEADER_END_X
    for aisle_lbl, hy in zip(["AB", "CD", "EF"], HOT_AISLE_YS):
        add_rect_segment(
            sys_power, "IfcCableSegment", "BUSBARSEGMENT", "Busway", f"BW-HDR-{aisle_lbl}",
            SPINE_X + BW_W / 2.0, HEADER_END_X, hy - BW_W / 2.0, hy + BW_W / 2.0,
            Z_BW_CENTER, BW_H, "Pset_DCM_Busway", dict(bw_base_props, SegmentRole="RowHeader", Aisle=aisle_lbl),
        )

    # --- 8B. Telecom Cable Tray (CT-1, 603 W x 127 H, Under-floor Z_center = -136.5) ---
    ct_base_props = {
        "Service": "Telecom",
        "Mark": "CT-1",
        "WidthMm": CT_W,
        "HeightMm": CT_H,
        "ElevationMm": Z_CT_CENTER,
        "Tier": "UnderFloor",
        "PowerSeparationMm": 300.0,
    }
    add_rect_segment(
        sys_telecom, "IfcCableCarrierSegment", "CABLETRAYSEGMENT", "CableTray", "CT-ENTRY",
        ENTRY_X, SPINE_X - CT_W / 2.0, ENTRY_Y - CT_W / 2.0, ENTRY_Y + CT_W / 2.0,
        Z_CT_CENTER, CT_H, "Pset_DCM_CableTray", dict(ct_base_props, SegmentRole="Entry"),
    )
    add_rect_segment(
        sys_telecom, "IfcCableCarrierSegment", "CABLETRAYSEGMENT", "CableTray", "CT-SPINE",
        SPINE_X - CT_W / 2.0, SPINE_X + CT_W / 2.0,
        HOT_AISLE_YS[0] - CT_W / 2.0, HOT_AISLE_YS[-1] + CT_W / 2.0,
        Z_CT_CENTER, CT_H, "Pset_DCM_CableTray", dict(ct_base_props, SegmentRole="Spine"),
    )
    for aisle_lbl, hy in zip(["AB", "CD", "EF"], HOT_AISLE_YS):
        add_rect_segment(
            sys_telecom, "IfcCableCarrierSegment", "CABLETRAYSEGMENT", "CableTray", f"CT-HDR-{aisle_lbl}",
            SPINE_X + CT_W / 2.0, HEADER_END_X, hy - CT_W / 2.0, hy + CT_W / 2.0,
            Z_CT_CENTER, CT_H, "Pset_DCM_CableTray", dict(ct_base_props, SegmentRole="RowHeader", Aisle=aisle_lbl),
        )

    # --- 8C. Chilled Water Pipe (CHW-1, DN100 OD 114.3 + 25.4 insul = 165.1 mm, Under-floor Z_center = -450.0) ---
    chw_base_props = {
        "Service": "ChilledWater",
        "Mark": "CHW-1",
        "NominalDiameterMm": 100.0,
        "OuterDiameterMm": CHW_OD,
        "InsulationThicknessMm": CHW_INSUL,
        "InsulatedDiameterMm": CHW_OUTER_D,
        "ElevationMm": Z_CHW_CENTER,
        "Tier": "UnderFloor",
    }

    def add_chw_pipe(name: str, p0: Tuple[float, float, float], p1: Tuple[float, float, float], role: str):
        mat, rep, seg_len = make_pipe_segment_matrix_and_rep(model, body_ctx, p0, p1, CHW_OUTER_R)
        elem = create_element(
            model, storey, body_ctx, "IfcPipeSegment", name, "RIGIDSEGMENT", "ChilledWaterPipe",
            mat, rep,
        )
        ifcopenshell.api.system.assign_system(model, products=[elem], system=sys_chw)
        add_pset(model, elem, "Pset_DCM_Pipe", dict(chw_base_props, SegmentRole=role, LengthMm=round(seg_len, 2)))
        return elem

    # Entry stub: X = 0 .. (SPINE_X - R)
    add_chw_pipe(
        "CHW-ENTRY",
        (ENTRY_X, ENTRY_Y, Z_CHW_CENTER),
        (SPINE_X - CHW_OUTER_R, ENTRY_Y, Z_CHW_CENTER),
        "Entry",
    )
    # N-S Spine: X = SPINE_X, Y = (CHW_SOUTH_Y - R) .. (HOT_AISLE_YS[-1] + R)
    add_chw_pipe(
        "CHW-SPINE",
        (SPINE_X, CHW_SOUTH_Y - CHW_OUTER_R, Z_CHW_CENTER),
        (SPINE_X, HOT_AISLE_YS[-1] + CHW_OUTER_R, Z_CHW_CENTER),
        "Spine",
    )
    # South Perimeter CRAH Header: Y = 1800, X = (SPINE_X + R) .. 24600
    add_chw_pipe(
        "CHW-HDR-PERIM",
        (SPINE_X + CHW_OUTER_R, CHW_SOUTH_Y, Z_CHW_CENTER),
        (CHW_SOUTH_END_X, CHW_SOUTH_Y, Z_CHW_CENTER),
        "PerimeterCRAHHeader",
    )
    # 3 E-W Hot-Aisle Headers: X = (SPINE_X + R) .. HEADER_END_X
    for aisle_lbl, hy in zip(["AB", "CD", "EF"], HOT_AISLE_YS):
        add_chw_pipe(
            f"CHW-HDR-{aisle_lbl}",
            (SPINE_X + CHW_OUTER_R, hy, Z_CHW_CENTER),
            (HEADER_END_X, hy, Z_CHW_CENTER),
            f"RowHeader_{aisle_lbl}",
        )

    # Write IFC4 output
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    model.write(out_path)


def write_reconciliation_log(path: str) -> None:
    log = {
        "sheet_notes": {
            "A-101": {
                "room_dimensions_mm": [27000, 21000],
                "tile_grid_mm": 600,
                "origin": "South-West corner (0, 0), columns A..AS west-to-east, rows 01..35 south-to-north",
                "structural_grid_mm": {"X": [8400, 16800, 25200], "Y": [8400, 16800], "column_size_mm": [500, 500]},
                "applied": "Room shell, 6 full-height columns (-600..3600), 6 rack rows on exact row centrelines (3000, 6000, 8400, 11400, 13800, 16800).",
            },
            "A-301": {
                "elevations_mm": {
                    "structural_slab_top": -600,
                    "access_floor_top": 0,
                    "access_floor_thickness": 35,
                    "in_aisle_sprinkler_deflector": 1890,
                    "containment_roof_underside": 2000,
                    "containment_roof_top": 2055.5,
                    "min_clear_height": 2600,
                    "ceiling_sprinkler_deflector": 3346,
                    "ceiling_slab_soffit": 3600,
                },
                "applied": "All vertical datums applied verbatim; overhead busway placed at Z=[2610..2757] (>=2600 headroom, 589 mm below ceiling sprinklers).",
            },
            "A-601": {
                "cabinets": {"total": 128, "C1_600x1200x2000": 119, "N1_800x1200x2000": 9, "rows": {"A": 22, "B": 23, "C": 18, "D": 23, "E": 22, "F": 20}},
                "crahs": {"perimeter": 4, "perimeter_size_mm": [1200, 900, 2000], "in_row": 18, "in_row_size_mm": [600, 1200, 2000]},
                "pdus": {"count": 6, "size_mm": [762, 913, 1959], "rating_kva": 225, "working_space_front_mm": 900},
                "applied": "All 128 cabinets, 22 CRAHs, and 6 PDUs placed per West-to-East row sequence and tile addresses with correct NORTH/SOUTH facings.",
            },
            "A-602": {
                "containment": {"aisles": ["CAC-BC", "CAC-DE"], "roof_width_mm": 1400, "roof_thk_mm": 55.5, "roof_underside_mm": 2000, "end_doors_per_aisle": 4, "door_thk_x_h_mm": [60, 2055.5]},
                "pathways": {
                    "CT-1": {"size_mm": [603, 127], "sep_from_power_mm": 300, "location": "Overhead or plenum"},
                    "BW-1": {"size_mm": [120, 147], "max_support_spacing_mm": 1500, "location": "Overhead or plenum"},
                    "CHW-1": {"od_mm": 114.3, "insulation_mm": 25.4, "insulated_od_mm": 165.1, "location": "Overhead or plenum"},
                },
                "sprinkler_standoff_mm": 460,
                "applied": "CT-1 routed in under-floor plenum (Z=-136.5), CHW-1 routed in under-floor plenum (Z=-450.0, full 165.1 mm insulated OD modelled), BW-1 routed overhead (Z=2683.5); tray-busway separation is 2683 mm everywhere.",
            },
            "M-101": {
                "chw_entry_mm": [0, 9900],
                "pdu_dedicated_space_exclusion_mm": 1800,
                "applied": "CHW enters at (0, 9900) under-floor, serves all 6 rack rows and all 22 CRAHs (including all 4 perimeter CRAHs via Y=1800 header), zero CHW above any PDU.",
            },
            "E-101": {
                "busway_and_telecom_entry_mm": [0, 9900],
                "pdu_dedicated_space_mm": 1800,
                "applied": "Busway and Cable Tray enter at (0, 9900) and serve all 6 rows via 3 hot-aisle headers (Y=4500, 9900, 15300).",
            },
            "F-101": {
                "ceiling_heads": 63,
                "ceiling_grid_mm": {"X": "1500..25500 step 3000", "Y": "1500..19500 step 3000", "Z": 3346},
                "in_aisle_heads": 16,
                "in_aisle_Z_mm": 1890,
                "standoff_mm": 460,
                "applied": "All 79 sprinkler heads modelled; overhead busway maintains 589 mm vertical clearance below every ceiling sprinkler deflector.",
            },
        }
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2)


if __name__ == "__main__":
    default_out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model.ifc")
    out_path = sys.argv[1] if len(sys.argv) > 1 else default_out
    build_model(out_path)
    # Write optional reconciliation log next to default output when running in output/
    recon_path = os.path.join(os.path.dirname(os.path.abspath(out_path)), "reconciliation.json")
    write_reconciliation_log(recon_path)
