### Deliverable

- **IFC4 BIM Model:** [`submission/model.ifc`](file:///app/files/frontier__DCBim__p6_002/submission/model.ifc) (ISO-10303-21 STEP text, IFC4 schema, SI `METRE` units, 166 entities, 43 unique valid IFC GUIDs, 0 dangling references).

### Site Layout & Building Program

All 7 program items are modeled as `IfcBuilding` entities aggregated under `SITE_p6_002` with extruded `Body` (`SweptSolid`) solids, `IfcBuildingStorey` entities, and complete `DCD_Layout` property sets (`LayoutId`, `LayoutType`, `Phase`, `HeightM`, `GrossFloorAreaM2`):

| Building | Type | Phase | Footprint (m²) | Storeys | Height (m) | GFA (m²) | Location (m) |
|---|---|---|---|---|---|---|---|
| `DH_P1` | `data_hall` | 1 | 4,600.0 (aspect 1.84) | 2 (0.0, 4.5 m) | 9.0 | 9,200.0 | `[82, 174] × [24, 74]` (south area) |
| `DH_P2` | `data_hall` | 2 | 4,600.0 (aspect 1.84) | 2 (0.0, 4.5 m) | 9.0 | 9,200.0 | `[66, 158] × [208, 258]` (north area) |
| `SUB` | `substation` | 1 | 1,260.0 | 1 (0.0 m) | 10.0 | 1,260.0 | `[242, 272] × [172, 214]` (NE, screens `CTP`) |
| `CTP` | `cooling_plant` | 1 | 816.0 | 1 (0.0 m) | 3.0 | 816.0 | `[276, 300] × [204, 238]` (NE, behind `SUB`) |
| `GEN` | `generator_yard` | 1 | 520.0 | 1 (0.0 m) | 3.0 | 520.0 | `[202, 228] × [240, 260]` (north, ≥29.5 m from occupied) |
| `BRM` | `berm` | 1 | 464.0 (convex 4-vertex) | 1 (0.0 m) | 8.0 | 464.0 | Rotated 58 × 8 m at `(202, 231)`, −40° (SW of `GEN`) |
| `RET` | `stormwater_retention` | 1 | 2,400.0 | 1 (0.0 m) | 0.0 (`z ∈ [-0.3, 0]`) | 2,400.0 | `[5, 65] × [5, 45]` (SW corner) |

### Networks & Key Verification Results (`DCD_Networks` on `IfcSite`)

An independent STEP/IFC4 parser and full 17-constraint verifier confirmed compliance for **both Phase 1 alone and Full Build-Out (Phase 1 + Phase 2)**:

- **Access & Wetlands:** Single south-frontage entrance at `(180, 0)` routing north through the upland corridor (`x = 180`, 17.0 m road-edge clearance to both `WET1` and `WET2`, ≥ 8.0 m buffer); all occupied/hazardous buildings within 6.0–12.0 m of road centerline (≤ 18.0 m); all buildings ≥ 15.16 m from wetlands and ≥ 20.0 m from lot lines (exemptions for `BRM`/`RET`).
- **Hazard Separation & Coverage:** `GEN` ≥ 29.53 m from all occupied structures (≥ 28.0 m); lot coverage 8.03% (Phase 1) / 13.17% (Full) ≤ 15.1%.
- **Stormwater:** `RET` = 2,400.0 m² ≥ 1,690.2 m² required (11.8% of impervious area, conservatively including `BRM` + full paved roadways).
- **3D Noise & Visual Screening:**
  - Phase 1: `R1 = 37.68 dB(A)`, `R2 = 38.64 dB(A)` (≤ 42.35 dB(A)).
  - Full Build-Out: `R1 = 38.13 dB(A)`, `R2 = 38.66 dB(A)` (≤ 42.35 dB(A)).
  - `GEN` centroid and all 4 top corners (at `z = 3.0 m`) are 100% visually blocked from both `R1` and `R2` (eye height `1.7 m`) by Phase 1 structures (`BRM` / `DH_P1`) with > 5.0 m vertical height margin.
- **MV System & Design-to-Cost:**
  - Continuous MV routing (`MV_UTIL_SUB`, `MV_SUB_DH1`, `MV_SUB_DH2`) from `(320, 195)` through `SUB` to `DH_P1` and `DH_P2`, strictly outside all building footprints (0 cross-phase interference) and within 0.5–0.71 m of served structures (≤ 5.0 m).
  - Phase 1 weighted cost: **294.42** (`MV = 199.62 m`, `Road = 316.00 m`) ≤ **314.0** cap (and MV length 199.62 m ≥ 193.33 m max centroid-to-centroid straight-line distance).
  - Full build-out weighted cost: **386.00** (`MV = 282.80 m`, `Road = 344.00 m`) ≤ **473.0** cap (below `reference_cost = 454.7`).

### Assumptions

- Standard 6.0 m fire-apparatus road width (`width_m: 6.0`, matching `docs/example.ifc`).
- `DH_P2`'s `count: 2` in `agent_view.json` represents cumulative `data_hall` count at Phase 2 (2 data halls total per the brief prose and 15.1% lot-coverage limit).
- All buildings include `IfcBuildingStorey` entities and all five `DCD_Layout` keys matching `docs/example.ifc` conventions (`IFCLABEL` for text values, `RET` extruded from `z = -0.3` to `0.0`).