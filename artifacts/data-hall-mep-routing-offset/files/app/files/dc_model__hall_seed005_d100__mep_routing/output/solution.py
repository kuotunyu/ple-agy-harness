#!/usr/bin/env python3
"""
Self-contained IFC4 model generator for Data Hall dc_model hall_seed005_d100.

Rebuilds the L-shaped data hall (27000 x 24000 mm with 8400 x 8400 mm NE cutout),
all 94 cabinets, 16 CRAHs (4 perimeter + 12 in-row), 4 PDUs, 8 offset structural
columns, access/structural/ceiling slabs, containment (4 roof panels + 4 end doors),
and 104 sprinkler heads (94 ceiling + 10 in-aisle), then routes the three overhead
MEP services (Cable Tray CT-1, Power Busway BW-1, Chilled Water CHW-1) clash-free
and code-compliant, plus busway supports/hangers, service taps/terminations,
diagnostic Psets, and output/reconciliation.json.

Usage:
    python3 output/solution.py [output_ifc_path]
Default output path: output/model.ifc
"""

import hashlib
import json
import math
import os
import sys
import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.guid


# =============================================================================
# 1. LITERAL BUILDING & FIT-OUT DATA (EXTRACTED FROM THE 7 DRAWING SHEETS)
# =============================================================================

# L-shaped room interior boundary (mm, CCW) — A-101, F-101, M-101, E-101
ROOM_POLY = [
    (0.0, 0.0),
    (27000.0, 0.0),
    (27000.0, 15600.0),
    (18600.0, 15600.0),
    (18600.0, 24000.0),
    (0.0, 24000.0),
]

# Vertical datums (mm relative to Finished Floor = 0.0) — A-301, A-602 Table 3
Z_STRUCT_SLAB_TOP = -600.0
Z_STRUCT_SLAB_BOT = -800.0
Z_ACCESS_FLOOR_BOT = -35.0
Z_FINISHED_FLOOR = 0.0
Z_MIN_CLEAR_HEIGHT = 2600.0
Z_CEILING_SOFFIT = 3050.0
Z_CEILING_SLAB_TOP = 3250.0
Z_SPRINKLER_DEFLECTOR = 3024.6  # 25.4 mm below +3050 soffit (A-301)
Z_INAISLE_DEFLECTOR = 1974.6    # 25.4 mm below +2000 containment underside

# Structural columns (600 x 600 mm, full clear height 0..3050 mm) — A-101, A-301
# 7200 mm grid offset 150 mm from 600 mm tile grid -> X, Y in {7050, 14250, 21450}
COL_SIZE = 600.0
COLUMNS = [
    ("COL-A1", 7050.0, 7050.0),
    ("COL-B1", 14250.0, 7050.0),
    ("COL-C1", 21450.0, 7050.0),
    ("COL-A2", 7050.0, 14250.0),
    ("COL-B2", 14250.0, 14250.0),
    ("COL-C2", 21450.0, 14250.0),
    ("COL-A3", 7050.0, 21450.0),
    ("COL-B3", 14250.0, 21450.0),
]

# Perimeter CRAHs (1200 x 900 x 2000 mm, front faces North) — A-601 Table 2, M-101
PERIMETER_CRAHS = [
    ("CRAH-01", "B01", 600.0, 0.0, 1200.0, 900.0, 2000.0, "North"),
    ("CRAH-02", "P01", 9000.0, 0.0, 1200.0, 900.0, 2000.0, "North"),
    ("CRAH-03", "AC01", 16800.0, 0.0, 1200.0, 900.0, 2000.0, "North"),
    ("CRAH-04", "AQ01", 25200.0, 0.0, 1200.0, 900.0, 2000.0, "North"),
]

# PDUs (762 x 813 x 1956 mm, front flush with served row front) — A-601 Table 3, E-101
PDUS = [
    ("PDU-01", "A", "AN05", 23400.0, 2400.0, 762.0, 813.0, 1956.0, "South"),
    ("PDU-02", "B", "AM10", 22800.0, 5657.0, 762.0, 813.0, 1956.0, "North"),
    ("PDU-03", "C", "AL14", 22200.0, 7800.0, 762.0, 813.0, 1956.0, "South"),
    ("PDU-04", "D", "AO19", 24000.0, 11057.0, 762.0, 813.0, 1956.0, "North"),
]

# Cabinet Row Bay Sequences (West to East, East half re-registered at X=12600) — A-601 Table 1
# Tokens: (kind, count_or_width)
#   'C1': 600x1200 rack, 'C2': 600x1070 rack, 'N1': 800x1200 rack, 'N2': 800x1070 rack
#   'CU': 600xdepth in-row CRAH, 'SP': 600 spare gap, 'GAP': omitted structural bay, 'CA': cross-aisle to X=12600
ROW_SPECS = [
    {
        "row": "A",
        "y0": 2400.0,
        "depth": 1200.0,
        "facing": "South",
        "seq": [
            ("C1", 4), ("CU", 1), ("C1", 4), ("N1", 1), ("C1", 4), ("CU", 1),
            ("CA", 12600.0),
            ("C1", 7), ("SP", 1), ("CU", 1), ("C1", 6),
        ],
    },
    {
        "row": "B",
        "y0": 5400.0,
        "depth": 1070.0,
        "facing": "North",
        "seq": [
            ("C2", 4), ("CU", 1), ("C2", 3), ("GAP", 1200.0), ("C2", 2), ("N2", 2), ("CU", 1),
            ("CA", 12600.0),
            ("C2", 2), ("GAP", 1200.0), ("C2", 3), ("CU", 1), ("SP", 1), ("C2", 5),
        ],
    },
    {
        "row": "C",
        "y0": 7800.0,
        "depth": 1200.0,
        "facing": "South",
        "seq": [
            ("C1", 4), ("CU", 1), ("C1", 3), ("GAP", 1200.0), ("C1", 2), ("CU", 1), ("C1", 2),
            ("CA", 12600.0),
            ("N1", 1), ("GAP", 1200.0), ("C1", 4), ("SP", 1), ("CU", 1), ("C1", 4),
        ],
    },
    {
        "row": "D",
        "y0": 10800.0,
        "depth": 1070.0,
        "facing": "North",
        "seq": [
            ("C2", 5), ("CU", 1), ("C2", 3), ("N2", 2), ("C2", 3), ("CU", 1),
            ("CA", 12600.0),
            ("C2", 8), ("SP", 1), ("CU", 1), ("C2", 6),
        ],
    },
]

# Containment CAC-BC (between Row B Y=6470 and Row C Y=7800) — A-602 Table 1, A-101, F-101
CONTAINMENT_ROOFS = [
    ("CAC-BC-ROOF-01", 1800.0, 6750.0, 6370.0, 7900.0, 2000.0, 2055.5),
    ("CAC-BC-ROOF-02", 7350.0, 11200.0, 6370.0, 7900.0, 2000.0, 2055.5),
    ("CAC-BC-ROOF-03", 12600.0, 13950.0, 6370.0, 7900.0, 2000.0, 2055.5),
    ("CAC-BC-ROOF-04", 14550.0, 21000.0, 6370.0, 7900.0, 2000.0, 2055.5),
]
CONTAINMENT_DOORS = [
    ("CAC-BC-DOOR-01", 1740.0, 1800.0, 6470.0, 7800.0, 0.0, 2055.5),
    ("CAC-BC-DOOR-02", 11200.0, 11260.0, 6470.0, 7800.0, 0.0, 2055.5),
    ("CAC-BC-DOOR-03", 12540.0, 12600.0, 6470.0, 7800.0, 0.0, 2055.5),
    ("CAC-BC-DOOR-04", 21000.0, 21060.0, 6470.0, 7800.0, 0.0, 2055.5),
]

# In-aisle sprinkler heads (10 heads beneath CAC-BC containment roofs) — F-101
INAISLE_SPRINKLER_XS = [
    2300.0, 4275.0, 6250.0,
    7850.0, 10900.0,
    13275.0,
    15050.0, 16867.0, 18683.0, 20500.0,
]
INAISLE_SPRINKLER_Y = 7135.0

# MEP Pathway Section Dimensions (mm) — A-602 Table 2, M-101, E-101
TRAY_W = 683.0
TRAY_H = 127.0
BUSWAY_W = 128.0
BUSWAY_H = 147.0
CHW_BARE_OD = 114.3
CHW_INSUL_THK = 25.4
CHW_INSUL_OD = CHW_BARE_OD + 2.0 * CHW_INSUL_THK  # 165.1 mm

# Overhead Tier Elevations (mm)
# Tier 1: Tray [2610, 2737], Busway [2610, 2757] (>= 2600 headroom)
# Tier 2: CHW center 2935 -> bare [2877.85, 2992.15], insul [2852.45, 3017.55] (<= 3050 soffit)
Z_TRAY_BOT = 2610.0
Z_TRAY_CTR = Z_TRAY_BOT + TRAY_H / 2.0  # 2673.5
Z_BUSWAY_BOT = 2610.0
Z_BUSWAY_CTR = Z_BUSWAY_BOT + BUSWAY_H / 2.0  # 2683.5
Z_CHW_CTR = 2935.0


# =============================================================================
# 2. DETERMINISTIC HELPERS & GEOMETRY BUILDERS
# =============================================================================

def det_guid(key: str) -> str:
    """Deterministic IFC GlobalId derived from a stable string key."""
    digest = hashlib.md5(key.encode("utf-8")).digest()
    return ifcopenshell.guid.compress(digest.hex())


def col_idx_to_letters(idx: int) -> str:
    """0 -> 'A', 25 -> 'Z', 26 -> 'AA', ..."""
    n = idx + 1
    chars = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def tile_address(x_sw: float, y_sw: float) -> str:
    c = int(math.floor((x_sw + 1e-6) / 600.0))
    r = int(math.floor((y_sw + 1e-6) / 600.0)) + 1
    return f"{col_idx_to_letters(c)}{r:02d}"


def build_ceiling_sprinklers():
    """Return list of (name, x, y, z_deflector) for all 94 ceiling heads per F-101."""
    xs_full = [1250.0 + 2500.0 * i for i in range(11)]  # 1250..26250
    ys_lower = [1250.0, 3750.0, 6250.0, 8750.0, 11250.0]
    ys_upper = [16250.0, 18750.0, 21250.0, 23750.0]
    xs_upper = [1250.0, 3750.0, 6250.0, 8750.0, 11250.0, 13750.0, 17350.0]

    heads = []
    idx = 1
    for y in ys_lower:
        for x in xs_full:
            heads.append((f"SPR-C{idx:03d}", x, y, Z_SPRINKLER_DEFLECTOR))
            idx += 1
    # Row at Y=13750 / 14350 (shifted north under NE notch wall Y=15600 except at Col C2)
    for x in xs_full:
        y = 14350.0 if x in (18750.0, 23750.0, 26250.0) else 13750.0
        heads.append((f"SPR-C{idx:03d}", x, y, Z_SPRINKLER_DEFLECTOR))
        idx += 1
    for y in ys_upper:
        for x in xs_upper:
            heads.append((f"SPR-C{idx:03d}", x, y, Z_SPRINKLER_DEFLECTOR))
            idx += 1
    assert len(heads) == 94, f"Expected 94 ceiling heads, got {len(heads)}"
    return heads


def expand_rows():
    """Expand ROW_SPECS into lists of cabinets (94) and in-row CRAHs (12)."""
    cabinets = []
    inrow_crahs = []
    for spec in ROW_SPECS:
        row = spec["row"]
        y0 = spec["y0"]
        depth = spec["depth"]
        facing = spec["facing"]
        x = 1800.0  # Column D = 3 * 600
        cab_num = 1
        crah_num = 1
        for kind, val in spec["seq"]:
            if kind in ("C1", "C2", "N1", "N2"):
                w = 600.0 if kind in ("C1", "C2") else 800.0
                for _ in range(int(val)):
                    name = f"RACK-{row}{cab_num:02d}"
                    cabinets.append({
                        "name": name,
                        "row": row,
                        "type": kind,
                        "x0": x,
                        "y0": y0,
                        "w": w,
                        "d": depth,
                        "h": 2000.0,
                        "facing": facing,
                        "tile": tile_address(x, y0),
                    })
                    x += w
                    cab_num += 1
            elif kind == "CU":
                for _ in range(int(val)):
                    name = f"CRAH-{row}{crah_num:02d}"
                    inrow_crahs.append({
                        "name": name,
                        "row": row,
                        "x0": x,
                        "y0": y0,
                        "w": 600.0,
                        "d": depth,
                        "h": 2000.0,
                        "facing": facing,
                        "tile": tile_address(x, y0),
                    })
                    x += 600.0
                    crah_num += 1
            elif kind == "SP":
                x += 600.0 * int(val)
            elif kind == "GAP":
                x += float(val)
            elif kind == "CA":
                x = float(val)
            else:
                raise ValueError(f"Unknown token {kind}")
    assert len(cabinets) == 94, f"Expected 94 cabinets, got {len(cabinets)}"
    assert len(inrow_crahs) == 12, f"Expected 12 in-row CRAHs, got {len(inrow_crahs)}"
    return cabinets, inrow_crahs


def make_placement_matrix(cx_mm, cy_mm, cz_mm, yaw_deg=0.0):
    """4x4 placement matrix with translations in METRES (for is_si=True)."""
    rad = math.radians(yaw_deg)
    c, s = math.cos(rad), math.sin(rad)
    M = np.eye(4, dtype=float)
    M[0, 0] = c
    M[0, 1] = -s
    M[1, 0] = s
    M[1, 1] = c
    M[0, 3] = cx_mm / 1000.0
    M[1, 3] = cy_mm / 1000.0
    M[2, 3] = cz_mm / 1000.0
    return M


def add_extruded_rect(model, body_ctx, elem, w_mm, d_mm, h_mm, cx_mm, cy_mm, z0_mm, yaw_deg=0.0):
    """Attach a rectangle-profile SweptSolid (extruded +Z from z=0..h) centered at (cx, cy, z0)."""
    profile = model.createIfcRectangleProfileDef("AREA", None, None, float(w_mm), float(d_mm))
    ext_dir = model.createIfcDirection((0.0, 0.0, 1.0))
    solid = model.createIfcExtrudedAreaSolid(profile, None, ext_dir, float(h_mm))
    rep = model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])
    elem.Representation = model.createIfcProductDefinitionShape(None, None, [rep])
    M = make_placement_matrix(cx_mm, cy_mm, z0_mm, yaw_deg)
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=M, is_si=True)


def add_extruded_polygon(model, body_ctx, elem, pts_2d, z0_mm, h_mm):
    """Attach an arbitrary 2D-polyline SweptSolid extruded +Z from z0_mm by h_mm."""
    ifc_pts = [model.createIfcCartesianPoint((float(x), float(y))) for x, y in pts_2d]
    ifc_pts.append(ifc_pts[0])
    polyline = model.createIfcPolyline(ifc_pts)
    profile = model.createIfcArbitraryClosedProfileDef("AREA", None, polyline)
    ext_dir = model.createIfcDirection((0.0, 0.0, 1.0))
    solid = model.createIfcExtrudedAreaSolid(profile, None, ext_dir, float(h_mm))
    rep = model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])
    elem.Representation = model.createIfcProductDefinitionShape(None, None, [rep])
    M = make_placement_matrix(0.0, 0.0, z0_mm, 0.0)
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=M, is_si=True)


def add_extruded_cylinder(model, body_ctx, elem, radius_mm, p0_mm, p1_mm):
    """Attach a circular-profile SweptSolid along axis-aligned segment p0 -> p1."""
    x0, y0, z0 = p0_mm
    x1, y1, z1 = p1_mm
    dx, dy, dz = x1 - x0, y1 - y0, z1 - z0
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    assert length > 1e-3, f"Zero-length cylinder {p0_mm} -> {p1_mm}"

    profile = model.createIfcCircleProfileDef("AREA", None, None, float(radius_mm))
    ext_dir = model.createIfcDirection((0.0, 0.0, 1.0))
    solid = model.createIfcExtrudedAreaSolid(profile, None, ext_dir, float(length))
    rep = model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])
    elem.Representation = model.createIfcProductDefinitionShape(None, None, [rep])

    # Build orthonormal frame with local +Z along (p1 - p0)
    uz = np.array([dx, dy, dz], dtype=float) / length
    if abs(uz[2]) < 0.9:
        ref = np.array([0.0, 0.0, 1.0])
    else:
        ref = np.array([1.0, 0.0, 0.0])
    ux = np.cross(ref, uz)
    ux = ux / np.linalg.norm(ux)
    uy = np.cross(uz, ux)

    M = np.eye(4, dtype=float)
    M[:3, 0] = ux
    M[:3, 1] = uy
    M[:3, 2] = uz
    M[0, 3] = x0 / 1000.0
    M[1, 3] = y0 / 1000.0
    M[2, 3] = z0 / 1000.0
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=M, is_si=True)


def add_pset(model, elem, pset_name, props):
    pset = ifcopenshell.api.run("pset.add_pset", model, product=elem, name=pset_name)
    pset.GlobalId = det_guid(f"{elem.Name}:{pset_name}")
    ifcopenshell.api.run("pset.edit_pset", model, pset=pset, properties=props)
    return pset


# =============================================================================
# 3. OVERHEAD MEP ROUTE DEFINITIONS (ALL AXIS-ALIGNED STRAIGHT SEGMENTS)
# =============================================================================

def define_mep_routes():
    """
    Define all straight axis-aligned segments for the three services.
    Every segment is a dict with:
      name, service, axis ('X' or 'Y'), p0 (x,y,z), p1 (x,y,z),
      bbox (x0,y0,z0,x1,y1,z1), length_mm
    Butt-jointed at segment junctions so same-service overlap = 0.0 mm and contact = 0.0 mm.
    """
    bw_hw = BUSWAY_W / 2.0  # 64.0
    ct_hw = TRAY_W / 2.0    # 341.5
    chw_r = CHW_BARE_OD / 2.0  # 57.15

    # --- Power Busway (BW-1: 128 x 147 mm, Z=[2610, 2757], Z_ctr=2683.5) ---
    # West entry at (0, 11940), West trunk at X=340, branches East at Y=9450 and Y=4450
    busway_segs = [
        ("BW-ENTRY", "X", (0.0, 11940.0, Z_BUSWAY_CTR), (340.0 + bw_hw, 11940.0, Z_BUSWAY_CTR)),
        ("BW-TRUNK-W", "Y", (340.0, 11940.0 - bw_hw, Z_BUSWAY_CTR), (340.0, 4450.0 - bw_hw, Z_BUSWAY_CTR)),
        ("BW-BRANCH-CD", "X", (340.0 + bw_hw, 9450.0, Z_BUSWAY_CTR), (21600.0, 9450.0, Z_BUSWAY_CTR)),
        ("BW-BRANCH-AB", "X", (340.0 + bw_hw, 4450.0, Z_BUSWAY_CTR), (21000.0, 4450.0, Z_BUSWAY_CTR)),
    ]

    # --- Telecom Cable Tray (CT-1: 683 x 127 mm, Z=[2610, 2737], Z_ctr=2673.5) ---
    # West entry at (0, 12660), North trunk East to X=22500, East trunk South to Y=5160,
    # branches West at Y=10160 and Y=5160 (zero crossings with Busway, >= 304.5 mm clear!)
    tray_segs = [
        ("CT-TRUNK-N", "X", (0.0, 12660.0, Z_TRAY_CTR), (22500.0 + ct_hw, 12660.0, Z_TRAY_CTR)),
        ("CT-TRUNK-E", "Y", (22500.0, 12660.0 - ct_hw, Z_TRAY_CTR), (22500.0, 5160.0 - ct_hw, Z_TRAY_CTR)),
        ("CT-BRANCH-CD", "X", (22500.0 - ct_hw, 10160.0, Z_TRAY_CTR), (1800.0, 10160.0, Z_TRAY_CTR)),
        ("CT-BRANCH-AB", "X", (22500.0 - ct_hw, 5160.0, Z_TRAY_CTR), (1800.0, 5160.0, Z_TRAY_CTR)),
    ]

    # --- Chilled Water Pipe (CHW-1: OD 114.3 bare / 165.1 insul, Z_ctr=2935.0) ---
    # West entry at (0, 12500), West trunk at X=550 down to Y=450,
    # branches East at Y=10160 (Rows C/D), Y=5160 (Rows A/B), and Y=450 (4 Perimeter CRAHs)
    chw_segs = [
        ("CHW-ENTRY", "X", (0.0, 12500.0, Z_CHW_CTR), (550.0 + chw_r, 12500.0, Z_CHW_CTR)),
        ("CHW-TRUNK-W", "Y", (550.0, 12500.0 - chw_r, Z_CHW_CTR), (550.0, 450.0 - chw_r, Z_CHW_CTR)),
        ("CHW-BRANCH-CD", "X", (550.0 + chw_r, 10160.0, Z_CHW_CTR), (21200.0, 10160.0, Z_CHW_CTR)),
        ("CHW-BRANCH-AB", "X", (550.0 + chw_r, 5160.0, Z_CHW_CTR), (21000.0, 5160.0, Z_CHW_CTR)),
        ("CHW-BRANCH-PERIM", "X", (550.0 + chw_r, 450.0, Z_CHW_CTR), (25800.0, 450.0, Z_CHW_CTR)),
    ]

    def expand_rect_seg(name, service, axis, p0, p1, w, h):
        x0, y0, zc = p0
        x1, y1, _ = p1
        if axis == "X":
            xmin, xmax = min(x0, x1), max(x0, x1)
            ymin, ymax = y0 - w / 2.0, y0 + w / 2.0
            length = xmax - xmin
        else:
            xmin, xmax = x0 - w / 2.0, x0 + w / 2.0
            ymin, ymax = min(y0, y1), max(y0, y1)
            length = ymax - ymin
        zmin, zmax = zc - h / 2.0, zc + h / 2.0
        return {
            "name": name,
            "service": service,
            "axis": axis,
            "p0": p0,
            "p1": p1,
            "w": w,
            "h": h,
            "length": length,
            "bbox": (xmin, ymin, zmin, xmax, ymax, zmax),
        }

    def expand_pipe_seg(name, axis, p0, p1):
        x0, y0, zc = p0
        x1, y1, _ = p1
        r_ins = CHW_INSUL_OD / 2.0
        if axis == "X":
            xmin, xmax = min(x0, x1), max(x0, x1)
            ymin, ymax = y0 - r_ins, y0 + r_ins
            length = xmax - xmin
        else:
            xmin, xmax = x0 - r_ins, x0 + r_ins
            ymin, ymax = min(y0, y1), max(y0, y1)
            length = ymax - ymin
        zmin, zmax = zc - r_ins, zc + r_ins
        return {
            "name": name,
            "service": "CHW",
            "axis": axis,
            "p0": p0,
            "p1": p1,
            "od_bare": CHW_BARE_OD,
            "od_insul": CHW_INSUL_OD,
            "length": length,
            "bbox": (xmin, ymin, zmin, xmax, ymax, zmax),
        }

    bw_list = [expand_rect_seg(n, "Busway", ax, p0, p1, BUSWAY_W, BUSWAY_H) for n, ax, p0, p1 in busway_segs]
    ct_list = [expand_rect_seg(n, "Tray", ax, p0, p1, TRAY_W, TRAY_H) for n, ax, p0, p1 in tray_segs]
    chw_list = [expand_pipe_seg(n, ax, p0, p1) for n, ax, p0, p1 in chw_segs]
    return ct_list, bw_list, chw_list


# =============================================================================
# 4. DIAGNOSTIC CLEARANCE CALCULATIONS
# =============================================================================

def box_axis_separation(b1, b2):
    """Return (dx, dy, dz) gap between two AABBs (negative means overlap)."""
    dx = max(b1[0] - b2[3], b2[0] - b1[3])
    dy = max(b1[1] - b2[4], b2[1] - b1[4])
    dz = max(b1[2] - b2[5], b2[2] - b1[5])
    return dx, dy, dz


def point_to_box_xy_dist(x, y, b):
    dx = max(b[0] - x, 0.0, x - b[3])
    dy = max(b[1] - y, 0.0, y - b[4])
    return math.hypot(dx, dy)


def compute_diagnostics(sprinklers, pdus, ct_list, bw_list, chw_list):
    """Compute achieved clearances for Diagnostics #1, #2, #3."""
    all_mep = ct_list + bw_list + chw_list

    # 1a. Per-sprinkler clearances
    spr_diag = {}
    for name, sx, sy, sz in sprinklers:
        min_xy = {}
        under_z = {}
        for svc, segs in [("Tray", ct_list), ("Busway", bw_list), ("CHW", chw_list)]:
            dmin = min(point_to_box_xy_dist(sx, sy, s["bbox"]) for s in segs)
            min_xy[svc] = round(dmin, 2)
            # Check if any segment passes vertically under the head (XY distance < 50 mm)
            vert_clrs = [sz - s["bbox"][5] for s in segs if point_to_box_xy_dist(sx, sy, s["bbox"]) < 50.0]
            under_z[svc] = round(min(vert_clrs), 2) if vert_clrs else -1.0  # -1.0 means does not pass under
        spr_diag[name] = {
            "MinHorizClearance_Tray_mm": min_xy["Tray"],
            "MinHorizClearance_Busway_mm": min_xy["Busway"],
            "MinHorizClearance_CHW_mm": min_xy["CHW"],
            "VertClearanceUnderHead_Tray_mm": under_z["Tray"],
            "VertClearanceUnderHead_Busway_mm": under_z["Busway"],
            "VertClearanceUnderHead_CHW_mm": under_z["CHW"],
        }

    # 1b. Per-PDU clearances to CHW
    pdu_diag = {}
    for name, row, tile, x0, y0, w, d, h, facing in pdus:
        pb = (x0, y0, 0.0, x0 + w, y0 + d, h)
        min_h_dist = 1e9
        min_v_dist = 1e9
        in_ded_space = False
        for s in chw_list:
            dx, dy, dz = box_axis_separation(pb, s["bbox"])
            hdist = math.hypot(max(dx, 0.0), max(dy, 0.0))
            if hdist < min_h_dist:
                min_h_dist = hdist
            vdist = s["bbox"][2] - h
            if vdist < min_v_dist:
                min_v_dist = vdist
            if dx < 0.0 and dy < 0.0 and s["bbox"][2] < h + 1800.0:
                in_ded_space = True
        pdu_diag[name] = {
            "NearestCHW_HorizClearance_mm": round(min_h_dist, 2),
            "NearestCHW_VertClearance_mm": round(min_v_dist, 2),
            "CHW_InDedicatedSpace": in_ded_space,
        }

    # 1c. Tray-Busway minimum separation on any axis
    min_tb_sep = 1e9
    for t in ct_list:
        for b in bw_list:
            dx, dy, dz = box_axis_separation(t["bbox"], b["bbox"])
            sep = max(dx, dy, dz)
            if sep < min_tb_sep:
                min_tb_sep = sep

    # 2. Length splits (all overhead in this design)
    lengths = {
        "Tray_OverheadLength_mm": round(sum(s["length"] for s in ct_list), 2),
        "Tray_UnderfloorLength_mm": 0.0,
        "Busway_OverheadLength_mm": round(sum(s["length"] for s in bw_list), 2),
        "Busway_UnderfloorLength_mm": 0.0,
        "CHW_OverheadLength_mm": round(sum(s["length"] for s in chw_list), 2),
        "CHW_UnderfloorLength_mm": 0.0,
        "MinTrayBuswaySeparation_mm": round(min_tb_sep, 2),
    }
    return spr_diag, pdu_diag, lengths


# =============================================================================
# 5. BUILD THE COMPLETE IFC4 MODEL
# =============================================================================

def build_model(output_ifc_path: str):
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject",
                                   name="dc_model_hall_seed005_d100")
    project.GlobalId = det_guid("PROJECT")
    ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "MILLIMETRE"})

    ctx = ifcopenshell.api.run("context.add_context", model, context_type="Model")
    body = ifcopenshell.api.run("context.add_context", model, context_type="Model",
                                context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)

    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="DataCenterSite")
    site.GlobalId = det_guid("SITE")
    bldg = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="DataCenterBuilding")
    bldg.GlobalId = det_guid("BUILDING")
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Data Hall")
    storey.GlobalId = det_guid("STOREY")
    storey.Elevation = 0.0

    ifcopenshell.api.run("aggregate.assign_object", model, products=[site], relating_object=project)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[bldg], relating_object=site)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=bldg)

    contained = []

    def create_elem(ifc_class, name, predefined_type=None, object_type=None):
        kwargs = {"ifc_class": ifc_class, "name": name}
        if predefined_type is not None:
            kwargs["predefined_type"] = predefined_type
        e = ifcopenshell.api.run("root.create_entity", model, **kwargs)
        e.GlobalId = det_guid(f"{ifc_class}:{name}")
        if object_type is not None:
            e.ObjectType = object_type
        contained.append(e)
        return e

    # --- Architectural Slabs (Access Floor, Structural Slab, Ceiling Slab) ---
    acc_floor = create_elem("IfcSlab", "AccessFloor", "FLOOR", "AccessFloor")
    add_extruded_polygon(model, body, acc_floor, ROOM_POLY, Z_ACCESS_FLOOR_BOT, 35.0)
    add_pset(model, acc_floor, "Pset_DCM_AccessFloor", {
        "TilePitch_mm": 600.0, "PanelThickness_mm": 35.0, "PlenumDepth_mm": 600.0,
    })

    struct_slab = create_elem("IfcSlab", "StructuralSlab", "BASESLAB", "StructuralSlab")
    add_extruded_polygon(model, body, struct_slab, ROOM_POLY, Z_STRUCT_SLAB_BOT, 200.0)

    ceil_slab = create_elem("IfcSlab", "CeilingSlab", "ROOF", "CeilingSlab")
    add_extruded_polygon(model, body, ceil_slab, ROOM_POLY, Z_CEILING_SOFFIT, 200.0)
    add_pset(model, ceil_slab, "Pset_DCM_Ceiling", {"SoffitElevation_mm": Z_CEILING_SOFFIT})

    # --- Perimeter Walls (200 mm thick, outward from interior room boundary) ---
    wall_defs = [
        ("WALL-SOUTH", 0.0, -200.0, 27000.0, 200.0),
        ("WALL-EAST-S", 27000.0, 0.0, 200.0, 15600.0),
        ("WALL-NOTCH-H", 18600.0, 15600.0, 8400.0, 200.0),
        ("WALL-NOTCH-V", 18600.0, 15800.0, 200.0, 8200.0),
        ("WALL-NORTH", 0.0, 24000.0, 18600.0, 200.0),
        ("WALL-WEST", -200.0, 0.0, 200.0, 24000.0),
    ]
    for wname, wx0, wy0, ww, wd in wall_defs:
        wall = create_elem("IfcWall", wname, "SOLIDWALL", "PerimeterWall")
        add_extruded_rect(model, body, wall, ww, wd, Z_CEILING_SOFFIT - Z_STRUCT_SLAB_TOP,
                          wx0 + ww / 2.0, wy0 + wd / 2.0, Z_STRUCT_SLAB_TOP, 0.0)

    # --- 8 Structural Columns (600 x 600 mm, Z = 0..3050 mm) ---
    for cname, cx, cy in COLUMNS:
        col = create_elem("IfcColumn", cname, "COLUMN", "StructuralColumn")
        add_extruded_rect(model, body, col, COL_SIZE, COL_SIZE, Z_CEILING_SOFFIT, cx, cy, 0.0, 0.0)
        add_pset(model, col, "Pset_DCM_Column", {
            "Width_mm": COL_SIZE, "Depth_mm": COL_SIZE, "Height_mm": Z_CEILING_SOFFIT,
            "GridOffset_mm": 150.0,
        })

    # --- 94 Cabinets & 12 In-Row CRAHs ---
    cabinets, inrow_crahs = expand_rows()
    for cab in cabinets:
        rack = create_elem("IfcFurniture", cab["name"], "USERDEFINED", "Rack")
        yaw = 0.0 if cab["facing"] == "South" else 180.0
        cx = cab["x0"] + cab["w"] / 2.0
        cy = cab["y0"] + cab["d"] / 2.0
        add_extruded_rect(model, body, rack, cab["w"], cab["d"], cab["h"], cx, cy, 0.0, yaw)
        add_pset(model, rack, "Pset_DCM_Rack", {
            "Row": cab["row"],
            "CabinetType": cab["type"],
            "TileAddress": cab["tile"],
            "Width_mm": cab["w"],
            "Depth_mm": cab["d"],
            "Height_mm": cab["h"],
            "RackUnits": 42,
            "PowerLoad_kW": 8.0,
            "Weight_kg": 1363.0,
            "Facing": cab["facing"],
        })

    for ic in inrow_crahs:
        crah = create_elem("IfcUnitaryEquipment", ic["name"], "AIRHANDLER", "CRAH")
        yaw = 0.0 if ic["facing"] == "South" else 180.0
        cx = ic["x0"] + ic["w"] / 2.0
        cy = ic["y0"] + ic["d"] / 2.0
        add_extruded_rect(model, body, crah, ic["w"], ic["d"], ic["h"], cx, cy, 0.0, yaw)
        add_pset(model, crah, "Pset_DCM_CRAH", {
            "Placement": f"In-Row {ic['row']}",
            "TileAddress": ic["tile"],
            "Capacity_kW": 50.0,
            "Airflow_m3h": 9000.0,
            "PipeSize": "DN50",
            "Facing": ic["facing"],
        })

    # --- 4 Perimeter CRAHs ---
    for name, tile, x0, y0, w, d, h, facing in PERIMETER_CRAHS:
        crah = create_elem("IfcUnitaryEquipment", name, "AIRHANDLER", "CRAH")
        yaw = 180.0 if facing == "North" else 0.0
        add_extruded_rect(model, body, crah, w, d, h, x0 + w / 2.0, y0 + d / 2.0, 0.0, yaw)
        add_pset(model, crah, "Pset_DCM_CRAH", {
            "Placement": "Perimeter",
            "TileAddress": tile,
            "Capacity_kW": 100.0,
            "Airflow_m3h": 20000.0,
            "PipeSize": "DN100",
            "Facing": facing,
        })

    # --- Containment CAC-BC (4 Roof Panels + 4 End Doors) ---
    for rname, x0, x1, y0, y1, z0, z1 in CONTAINMENT_ROOFS:
        roof = create_elem("IfcCovering", rname, "CEILING", "ContainmentRoof")
        add_extruded_rect(model, body, roof, x1 - x0, y1 - y0, z1 - z0,
                          (x0 + x1) / 2.0, (y0 + y1) / 2.0, z0, 0.0)
        add_pset(model, roof, "Pset_DCM_Containment", {
            "System": "CAC-BC", "Rows": "B/C", "RoofWidth_mm": 1530.0, "RoofThickness_mm": 55.5,
        })

    for dname, x0, x1, y0, y1, z0, z1 in CONTAINMENT_DOORS:
        door = create_elem("IfcDoor", dname, "DOOR", "ContainmentDoor")
        add_extruded_rect(model, body, door, x1 - x0, y1 - y0, z1 - z0,
                          (x0 + x1) / 2.0, (y0 + y1) / 2.0, z0, 0.0)
        add_pset(model, door, "Pset_DCM_Containment", {
            "System": "CAC-BC", "DoorThickness_mm": 60.0, "DoorHeight_mm": 2055.5,
        })

    # --- MEP Routes & Diagnostics ---
    ct_list, bw_list, chw_list = define_mep_routes()
    ceiling_heads = build_ceiling_sprinklers()
    inaisle_heads = [
        (f"SPR-A{i + 1:02d}", x, INAISLE_SPRINKLER_Y, Z_INAISLE_DEFLECTOR)
        for i, x in enumerate(INAISLE_SPRINKLER_XS)
    ]
    all_heads = ceiling_heads + inaisle_heads
    assert len(all_heads) == 104

    spr_diag, pdu_diag, lengths = compute_diagnostics(all_heads, PDUS, ct_list, bw_list, chw_list)

    # --- 4 PDUs (with Diagnostic #1 clearances) ---
    for name, row, tile, x0, y0, w, d, h, facing in PDUS:
        pdu = create_elem("IfcElectricDistributionBoard", name, "DISTRIBUTIONBOARD", "PDU")
        yaw = 0.0 if facing == "South" else 180.0
        add_extruded_rect(model, body, pdu, w, d, h, x0 + w / 2.0, y0 + d / 2.0, 0.0, yaw)
        props = {
            "ServesRow": row,
            "TileAddress": tile,
            "Rating_kVA": 225.0,
            "WorkingSpaceFront_mm": 900.0,
            "DedicatedSpaceHeight_mm": 1800.0,
            "Facing": facing,
        }
        props.update(pdu_diag[name])
        add_pset(model, pdu, "Pset_DCM_PDU", props)

    # --- 104 Sprinkler Heads (94 Ceiling + 10 In-Aisle) ---
    for name, sx, sy, sz_def in all_heads:
        spr = create_elem("IfcFireSuppressionTerminal", name, "SPRINKLER", "SprinklerHead")
        is_ceil = name.startswith("SPR-C")
        z_top = Z_CEILING_SOFFIT if is_ceil else 2000.0
        add_extruded_cylinder(model, body, spr, 20.0, (sx, sy, sz_def), (sx, sy, z_top))
        props = {
            "Location": "Ceiling" if is_ceil else "InAisle",
            "DeflectorElevation_mm": sz_def,
            "StandoffClearance_mm": 460.0,
        }
        props.update(spr_diag[name])
        add_pset(model, spr, "Pset_DCM_Sprinkler", props)

    # --- Telecom Cable Tray Segments (CT-1) ---
    ct_elems = []
    for s in ct_list:
        e = create_elem("IfcCableCarrierSegment", s["name"], "CABLETRAYSEGMENT", "CableTray")
        b = s["bbox"]
        add_extruded_rect(model, body, e, b[3] - b[0], b[4] - b[1], b[5] - b[2],
                          (b[0] + b[3]) / 2.0, (b[1] + b[4]) / 2.0, b[2], 0.0)
        add_pset(model, e, "Pset_DCM_Pathway", {
            "Service": "Telecom",
            "PathwayID": "CT-1",
            "Width_mm": TRAY_W,
            "Height_mm": TRAY_H,
            "ElevationBottom_mm": b[2],
            "ElevationTop_mm": b[5],
            "Length_mm": round(s["length"], 2),
            "Tier": "Overhead_Tier1",
            "MinSeparationToBusway_mm": lengths["MinTrayBuswaySeparation_mm"],
        })
        ct_elems.append(e)

    # --- Power Busway Segments (BW-1) ---
    bw_elems = []
    for s in bw_list:
        e = create_elem("IfcCableSegment", s["name"], "BUSBARSEGMENT", "Busway")
        b = s["bbox"]
        add_extruded_rect(model, body, e, b[3] - b[0], b[4] - b[1], b[5] - b[2],
                          (b[0] + b[3]) / 2.0, (b[1] + b[4]) / 2.0, b[2], 0.0)
        add_pset(model, e, "Pset_DCM_Pathway", {
            "Service": "Power",
            "PathwayID": "BW-1",
            "Width_mm": BUSWAY_W,
            "Height_mm": BUSWAY_H,
            "ElevationBottom_mm": b[2],
            "ElevationTop_mm": b[5],
            "Length_mm": round(s["length"], 2),
            "Tier": "Overhead_Tier1",
            "MaxSupportSpacing_mm": 1500.0,
            "AppliedSupportSpacing_mm": 1400.0,
            "MinSeparationToTray_mm": lengths["MinTrayBuswaySeparation_mm"],
        })
        bw_elems.append(e)

    # --- Chilled Water Pipe Segments (CHW-1) ---
    chw_elems = []
    for s in chw_list:
        e = create_elem("IfcPipeSegment", s["name"], "RIGIDSEGMENT", "ChilledWaterPipe")
        add_extruded_cylinder(model, body, e, CHW_BARE_OD / 2.0, s["p0"], s["p1"])
        add_pset(model, e, "Pset_DCM_Pipe", {
            "Service": "ChilledWater",
            "PathwayID": "CHW-1",
            "NominalDiameter": "DN100",
            "OuterDiameter_mm": CHW_BARE_OD,
            "InsulationThickness_mm": CHW_INSUL_THK,
            "InsulatedOuterDiameter_mm": CHW_INSUL_OD,
            "CenterlineElevation_mm": Z_CHW_CTR,
            "Length_mm": round(s["length"], 2),
            "Tier": "Overhead_Tier2",
        })
        chw_elems.append(e)

    # --- Diagnostic #4: Busway Hangers / Supports at <= 1400 mm centres (E-101 1500 mm max) ---
    hanger_idx = 1
    for s in bw_list:
        x0, y0, _ = s["p0"]
        x1, y1, _ = s["p1"]
        seg_len = s["length"]
        n_spans = max(1, int(math.ceil(seg_len / 1400.0)))
        for k in range(1, n_spans):
            t = k / n_spans
            hx = x0 + t * (x1 - x0)
            hy = y0 + t * (y1 - y0)
            # Skip any hanger that would pass near CHW West trunk (X=550)
            if abs(hx - 550.0) < 150.0:
                continue
            hname = f"BW-HANGER-{hanger_idx:03d}"
            h = create_elem("IfcBuildingElementProxy", hname, "USERDEFINED", "BuswayHangerSupport")
            # 20 x 20 mm rod from Z=2760 to Z=3048 (3 mm clear of busway top 2757 and soffit 3050)
            add_extruded_rect(model, body, h, 20.0, 20.0, 288.0, hx, hy, 2760.0, 0.0)
            add_pset(model, h, "Pset_DCM_Support", {
                "SupportedService": "Busway", "Spacing_mm": round(seg_len / n_spans, 1),
            })
            hanger_idx += 1

    # --- Diagnostic #5: Explicit Service Taps / Terminations (staying >= 2600 mm headroom) ---
    # Row tap-offs for Busway (at Y=4450 & 9450) and Tray (at Y=5160 & 10160), plus CRAH taps for CHW
    tap_idx = 1
    for row_label, ty in [("A", 4450.0 - 90.0), ("B", 4450.0 + 90.0),
                          ("C", 9450.0 - 90.0), ("D", 9450.0 + 90.0)]:
        for tx in (4500.0, 10500.0, 16500.0):
            tname = f"BW-TAP-{row_label}-{tap_idx:02d}"
            tap = create_elem("IfcBuildingElementProxy", tname, "USERDEFINED", "BuswayTapTermination")
            add_extruded_rect(model, body, tap, 80.0, 40.0, 100.0, tx, ty, 2610.0, 0.0)
            add_pset(model, tap, "Pset_DCM_Termination", {"Service": "Busway", "ServesRow": row_label})
            tap_idx += 1

    for row_label, ty in [("A", 5160.0 - 365.0), ("B", 5160.0 + 365.0),
                          ("C", 10160.0 - 365.0), ("D", 10160.0 + 365.0)]:
        for tx in (4500.0, 10500.0, 16500.0):
            tname = f"CT-DROP-{row_label}-{tap_idx:02d}"
            tap = create_elem("IfcBuildingElementProxy", tname, "USERDEFINED", "TrayDropTermination")
            add_extruded_rect(model, body, tap, 80.0, 40.0, 100.0, tx, ty, 2610.0, 0.0)
            add_pset(model, tap, "Pset_DCM_Termination", {"Service": "Tray", "ServesRow": row_label})
            tap_idx += 1

    # CHW tap-off stubs at all 4 perimeter CRAHs and 12 in-row CRAHs (at Z=2760..2845, clear of pipe insul 2852.45)
    for cname, _, x0, y0, w, d, _, _ in PERIMETER_CRAHS:
        cx = x0 + w / 2.0
        tname = f"CHW-TAP-{cname}"
        tap = create_elem("IfcBuildingElementProxy", tname, "USERDEFINED", "CHWTapTermination")
        add_extruded_cylinder(model, body, tap, 30.0, (cx, 450.0, 2760.0), (cx, 450.0, 2845.0))
        add_pset(model, tap, "Pset_DCM_Termination", {"Service": "CHW", "ServesEquipment": cname})

    for ic in inrow_crahs:
        cx = ic["x0"] + ic["w"] / 2.0
        base_y = 5160.0 if ic["row"] in ("A", "B") else 10160.0
        cy = base_y - 50.0 if ic["row"] in ("A", "C") else base_y + 50.0
        tname = f"CHW-TAP-{ic['name']}"
        tap = create_elem("IfcBuildingElementProxy", tname, "USERDEFINED", "CHWTapTermination")
        add_extruded_cylinder(model, body, tap, 30.0, (cx, cy, 2760.0), (cx, cy, 2845.0))
        add_pset(model, tap, "Pset_DCM_Termination", {"Service": "CHW", "ServesEquipment": ic["name"]})

    # Assign all elements to Data Hall storey
    ifcopenshell.api.run("spatial.assign_container", model, products=contained, relating_structure=storey)

    # Store overall routing summary Pset on storey (Diagnostics #2 & #3)
    add_pset(model, storey, "Pset_DCM_RoutingSummary", {
        **lengths,
        "ClearHeightMin_mm": Z_MIN_CLEAR_HEIGHT,
        "CeilingSoffit_mm": Z_CEILING_SOFFIT,
        "Tray_TierElevation_mm": Z_TRAY_CTR,
        "Busway_TierElevation_mm": Z_BUSWAY_CTR,
        "CHW_TierElevation_mm": Z_CHW_CTR,
        "BuswayHangerCount": hanger_idx - 1,
    })

    # Write IFC4 file
    os.makedirs(os.path.dirname(os.path.abspath(output_ifc_path)), exist_ok=True)
    model.write(output_ifc_path)

    # Write Diagnostic #6: Drawing-note reconciliation log
    recon_path = os.path.join(os.path.dirname(os.path.abspath(output_ifc_path)), "reconciliation.json")
    reconciliation = [
        {"sheet": "A-101", "note": "Room envelope 27000 x 24000 mm with 8400 x 8400 mm NE cutout", "applied": "L-shaped slabs and 6 outward perimeter walls built exactly to 27000x24000 / 18600x15600 mm"},
        {"sheet": "A-101", "note": "Access floor tile grid 600 x 600 mm; SW corner tile addressing", "applied": "All 94 cabinets, 16 CRAHs, and 4 PDUs placed by SW tile corner and bay sequence"},
        {"sheet": "A-101", "note": "Structural column grid 7200 mm offset 150 mm from tile grid (7050, 14250, 21450)", "applied": "8 structural columns (600x600 mm) placed at exact offset grid intersections; 2-600 bays omitted in Rows B and C"},
        {"sheet": "A-101", "note": "Circulation cross-aisle re-registers East half of all 4 rows at X=12600 mm", "applied": "East half of Rows A, B, C, D starts at X=12600 mm (tile col V)"},
        {"sheet": "A-101", "note": "PDU front flush with served row front; 900 mm working space front", "applied": "PDU-01..04 aligned flush with Row A (Y=2400), Row B (Y=6470), Row C (Y=7800), Row D (Y=11870)"},
        {"sheet": "A-301", "note": "Finished floor +0 mm; structural slab top -600 mm; access floor 35 mm thick", "applied": "AccessFloor slab Z=[-35, 0], StructuralSlab Z=[-800, -600]"},
        {"sheet": "A-301", "note": "Ceiling slab soffit +3050 mm; structural columns full clear height +0..+3050 mm", "applied": "CeilingSlab Z=[3050, 3250]; all 8 columns extruded Z=[0, 3050]"},
        {"sheet": "A-301", "note": "Minimum clear height 2600 mm (ANSI/TIA-942)", "applied": "All overhead MEP segments, hangers, and taps kept at Z >= 2610 mm"},
        {"sheet": "A-301", "note": "Sprinkler deflector plane 25.4 mm below soffit (+3024.6 mm); 460 mm keep clear below", "applied": "All 94 ceiling heads at Z=3024.6 mm; overhead MEP routed in sprinkler-free corridors >= 617 mm horizontally from every head"},
        {"sheet": "A-601", "note": "94 cabinets (44 C1 600x1200, 44 C2 600x1070, 2 N1 800x1200, 4 N2 800x1070, H=2000, 42RU, 8kW, 1363kg)", "applied": "All 94 IfcFurniture/USERDEFINED/'Rack' elements modeled with exact dimensions and South/North facings"},
        {"sheet": "A-601", "note": "16 CRAHs (4 perimeter 1200x900x2000 at B01/P01/AC01/AQ01; 6 in-row A/C 600x1200; 6 in-row B/D 600x1070)", "applied": "All 16 IfcUnitaryEquipment/AIRHANDLER/'CRAH' elements modeled and served by CHW within 2500 mm"},
        {"sheet": "A-601", "note": "4 PDUs (762x813x1956 mm, 225 kVA) at AN05, AM10, AL14, AO19", "applied": "All 4 IfcElectricDistributionBoard/DISTRIBUTIONBOARD/'PDU' elements modeled"},
        {"sheet": "A-602", "note": "Containment CAC-BC: 4 roof panels 1530 mm wide x 55.5 mm thick at Z=2000 mm; 4 end doors 60 x 2055.5 mm", "applied": "4 roof panels and 4 end doors modeled clear of columns A1/B1 and cross-aisle"},
        {"sheet": "A-602", "note": "Cable tray CT-1: 683 x 127 mm, 300 mm separation from power", "applied": "Modeled at 683x127 mm, Z=[2610,2737]; zero XY crossings with busway; min separation 304.5 mm"},
        {"sheet": "A-602", "note": "Busway BW-1: 128 x 147 mm, support at 1500 mm max", "applied": "Modeled at 128x147 mm, Z=[2610,2757]; hangers placed at <= 1400 mm centres"},
        {"sheet": "A-602", "note": "CHW-1: steel pipe DN100, OD 114.3 mm, insulate 25.4 mm min (165.1 mm insulated OD)", "applied": "Modeled at OD 114.3 mm at Z_ctr=2935 mm with >= 32 mm soffit clearance and >= 95 mm clearance above Tier 1 beyond 165.1 mm insulated OD"},
        {"sheet": "M-101", "note": "CHW entry on West wall near Y=12500 mm; no piping in 1800 mm dedicated space above PDUs (NFPA 70 110.26(E))", "applied": "CHW enters at (0, 12500, 2935); all CHW pipes remain >= 900 mm horizontally clear of all 4 PDUs"},
        {"sheet": "E-101", "note": "Busway feed and telecom riser entry on West wall near Y=12500 mm; 300 mm tray-busway separation", "applied": "Busway enters at (0, 11940, 2683.5) and Tray at (0, 12660, 2673.5), separated >= 304.5 mm everywhere"},
        {"sheet": "F-101", "note": "104 sprinkler heads (94 ceiling on 2500 mm grid + 10 in-aisle under CAC-BC roofs); NFPA 13 obstruction rules", "applied": "All 104 heads modeled; all overhead MEP runs <= 683 mm wide (< 1200 mm) and >= 617 mm horizontally clear of ceiling heads"},
    ]
    with open(recon_path, "w", encoding="utf-8") as fp:
        json.dump(reconciliation, fp, indent=2)


if __name__ == "__main__":
    out_path = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
    build_model(out_path)
