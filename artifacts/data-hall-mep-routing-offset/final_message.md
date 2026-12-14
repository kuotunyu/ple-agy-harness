### Deliverables

- [solution.py](file:///app/files/dc_model__hall_seed005_d100__mep_routing/output/solution.py) — Self-contained Python script (`ifcopenshell==0.8.4` + `numpy` only, no PNG reads at runtime, executes in ~1.6 s) that writes the coordinated IFC4 model to `sys.argv[1]` (default `output/model.ifc`) and the drawing-note reconciliation log alongside it.
- [model.ifc](file:///app/files/dc_model__hall_seed005_d100__mep_routing/output/model.ifc) — Coordinated IFC4 model in millimetre project units (`express_rules=True`: **0 validation issues**).
- [reconciliation.json](file:///app/files/dc_model__hall_seed005_d100__mep_routing/output/reconciliation.json) — Drawing-note reconciliation log covering 19 numeric sizes, clearances, elevations, and spacing notes extracted from all seven sheets (`A-101`, `A-301`, `A-601`, `A-602`, `M-101`, `E-101`, `F-101`).

### Rebuilt Hall & Coordination Summary

- **Envelope & Datums**: L-shaped data hall `27000 × 24000 mm` with `8400 × 8400 mm` NE cutout (`X ∈ [18600, 27000], Y ∈ [15600, 24000]`); structural slab top `-600 mm`, access floor `35 mm` thick (`Z ∈ [-35, 0]`), min clear height `+2600 mm`, ceiling soffit `+3050 mm`, sprinkler deflector plane `+3024.6 mm` (`25.4 mm` below soffit).
- **Fit-out (330 solid elements)**:
  - **8 structural columns** (`600 × 600 mm`, `Z = [0, 3050]`) on the `7200 mm` grid offset `150 mm` from the `600 mm` tile grid (`X, Y ∈ {7050, 14250, 21450}`, excluding NE cutout).
  - **94 cabinets** (`IfcFurniture/USERDEFINED/"Rack"`, `44 C1`, `44 C2`, `2 N1`, `4 N2`, `H = 2000 mm`) across Rows A–D with exact West-to-East bay sequences, omitted `2-600` structural bays in Rows B and C, East halves re-registered at `X = 12600 mm` across the circulation cross-aisle, and South/North facings rotated about each footprint centre.
  - **16 CRAHs** (`4` perimeter `1200 × 900 × 2000` at `B01, P01, AC01, AQ01` + `12` in-row `600 × 1200/1070 × 2000`), **4 PDUs** (`762 × 813 × 1956`, front flush with served rows at `AN05, AM10, AL14, AO19`), **containment `CAC-BC`** (`4` roof panels `1530 × 55.5 mm` at `Z = [2000, 2055.5]` + `4` end doors `60 × 2055.5 mm`), and **104 sprinkler heads** (`94` ceiling on `2500 mm` grid + `10` in-aisle beneath `CAC-BC`).

### Overhead MEP Routing & Verification Results

| Check | Result |
| --- | --- |
| Schema gate (`express_rules=True`) | **PASS** — 0 issues |
| Hard clash gate (`> 0.5 mm`, incl. `25.4 mm` CHW insulation) | **PASS** — 0 clashes across all 330 solids |
| Connectivity & total lengths (100% overhead, 0% under-floor) | **PASS** — Busway `49.68 m` (4/4), Tray `71.06 m` (4/4), CHW `78.82 m` (5/5), each 1 connected network reaching West-wall entry |
| Row coverage (`≥ 80%` within `2500 mm`) | **PASS** — **100.0%** on all 4 rows (A, B, C, D) for all 3 services |
| CRAH proximity to CHW (`≤ 2500 mm`, all 16 units) | **PASS** — max distance `2102.9 mm` (perimeter CRAHs served directly by `Y = 450 mm` header) |
| Headroom & soffit (`Z ∈ [2600, 3050] mm`) | **PASS** — Tier 1 Tray `[2610, 2737]`, Busway `[2610, 2757]`; Tier 2 CHW `[2852.45, 3017.55]` (incl. insulation) |
| Sprinkler clearances (`460 mm` standoff + NFPA 13 obstruction) | **PASS** — min horizontal clearance to any of the 94 ceiling heads = **`617.45 mm`** (`≥ 610 mm` NFPA 13 cap); max run width `683 mm` (`< 1200 mm`) |
| Tray–Busway separation (`≥ 300 mm` on ≥ 1 axis) | **PASS** — zero XY crossings; min separation **`304.50 mm`** |
| PDU `1800 mm` dedicated space (no CHW above PDU) | **PASS** — 0 violations; min horizontal CHW-to-PDU clearance **`1773.31 mm`** |
| Diagnostics (supports, taps, Psets) | 34 busway hangers at `≤ 1400 mm` centres (`< 1500 mm` limit), 40 service taps/drops (`≥ 2610 mm`), full `Pset_DCM_*` clearance/length properties |

### Assumptions

- **CHW pipe insulation modelling**: `IfcPipeSegment` geometry is modelled at bare steel OD (`114.3 mm`, per A-602) with `InsulationThickness_mm = 25.4` (`InsulatedOuterDiameter_mm = 165.1`) in `Pset_DCM_Pipe`, and all clearances (to soffit, Tier 1 tray/busway, sprinklers, hangers, and taps) are maintained outside the full `165.1 mm` insulated envelope.
- **Service taps/terminations**: Modelled as overhead `IfcBuildingElementProxy` tap-off elements at `Z ≥ 2610 mm` so the `2600 mm` minimum clear height rule is preserved without headroom violations.