### Deliverables
- **Generator script**: [solution.py](file:///app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py) — self-contained Python script (`ifcopenshell==0.8.4` + `numpy` only, no PNG reads, deterministic, runs in ~1.3 s, writes IFC4 to `sys.argv[1]` defaulting to `output/model.ifc`).
- **Generated IFC4 model**: [model.ifc](file:///app/files/dc_model__hall_seed000_d000__mep_routing/output/model.ifc) (384 KB, 276 geometric products).
- **Drawing reconciliation log**: [reconciliation.json](file:///app/files/dc_model__hall_seed000_d000__mep_routing/output/reconciliation.json).

---

### Reconciled Hall Geometry (from Sheets A-101, A-301, A-601, A-602, M-101, E-101, F-101)
- **Room & Datum**: `27000 × 21000 mm` (45 × 35 tiles @ `600 × 600 mm`, origin at SW corner). Structural slab top `-600 mm`, access floor `-35..0 mm` (voided cleanly around all 6 columns), minimum clear height `+2600 mm`, ceiling slab soffit `+3600 mm`.
- **Structural Columns (6)**: `500 × 500 mm` full-height (`-600..3600 mm`) on grid `X ∈ {8400, 16800, 25200}`, `Y ∈ {8400, 16800}`.
- **Cabinets (128)**: `119 × C1` (`600 × 1200 × 2000 mm`) + `9 × N1` (`800 × 1200 × 2000 mm`) across 6 rows (`A=22, B=23, C=18, D=23, E=22, F=20`) with exact West-to-East sequences, cross-aisle at `X = 11400 mm`, and `SOUTH`/`NORTH` facings.
- **CRAHs (22)**: 4 perimeter units (`CRAH-01..04`, `1200 × 900 × 2000 mm` at South wall `B01, P01, AC01, AQ01`) + 18 in-row units (`600 × 1200 × 2000 mm`, 3 per row).
- **PDUs (6)**: `PDU-01..06` (`762 × 913 × 1959 mm`, 225 kVA) placed `1800 mm` east of each row, flush with the row fronts, with `1800 mm` dedicated electrical space above and `900 mm` working space in front.
- **Cold-Aisle Containment (`CAC-BC`, `CAC-DE`)**: 4 roof panels (`1400 mm` wide × `55.5 mm` thick, underside `+2000 mm`) + 8 end doors (`60 × 1200 × 2055.5 mm`, flush outside roof panel ends).
- **Fire Sprinklers (79)**: 63 ceiling heads on a `3000 × 3000 mm` grid (`X = 1500..25500`, `Y = 1500..19500`, deflector `+3346 mm`) + 16 in-aisle heads under containment roofs (deflector `+1890 mm`).

---

### Coordinated MEP Routing & Verification Results
All three services enter at the West wall `(X = 0, Y = 9900 mm)`, connect via flush butt-jointed straight axis-aligned segments (`0.000 mm` overlap, `0.000 mm` gap), and serve all 6 rack rows via the three hot aisles (`Y = 4500, 9900, 15300 mm`):

| Service | Class / Mark | Section (mm) | Tier & Centreline Z (mm) | Segments | Total Length | Entry Dist | Min Row Coverage |
|---|---|---|---|---:|---:|---:|---:|
| **Power Busway** | `IfcCableSegment` / `BW-1` | `120 × 147` | Overhead, `+2683.5` (`2610..2757`) | 5 | `59.88 m` | `0.0 mm` | `85.8%` |
| **Telecom Cable Tray** | `IfcCableCarrierSegment` / `CT-1` | `603 × 127` | Under-floor, `-136.5` (`-200..-73`) | 5 | `59.40 m` | `0.0 mm` | `85.8%` |
| **Chilled Water Pipe** | `IfcPipeSegment` / `CHW-1` | `OD 165.1` (`114.3 + 2×25.4` insul.) | Under-floor, `-450.0` (`-532.55..-367.45`) | 6 | `85.25 m` | `0.0 mm` | `85.8%` |

- **Schema & EXPRESS validation** (`ifcopenshell.validate(..., express_rules=True)`): **0 issues**.
- **Exact 3D clash detection** (`ifcopenshell.geom.tree`, `2 mm` tolerance across all 276 products): **0 hard clashes**.
- **Connectivity**: All 3 services form single connected networks reaching `(0, 9900)`.
- **CRAH coverage**: All 22 CRAHs (including all 4 South perimeter units via the `Y = 1800 mm` CHW header) are within **`1745.8 mm` (2D) / `1784.0 mm` (3D)** `≤ 2500 mm`.
- **Code compliance**:
  - Min overhead headroom: **`2610.0 mm`** (`≥ 2600 mm`).
  - Min vertical clearance below ceiling sprinklers: **`589.0 mm`** (`≥ 460 mm`, completely outside the 450 mm NFPA 13 obstruction band).
  - Min tray–busway separation: **`2683.0 mm`** (`≥ 300 mm`).
  - CHW in PDU `1800 mm` dedicated space: **0 violations**.

### Key Assumptions
- Structural column section is `500 × 500 mm`, matching the measured `F-101` column fill (`495 × 494 mm`) and clearing the adjacent ceiling sprinkler heads at `(16500, 16500)` and `(25500, 16500)` by `25 mm`.
- Per `A-602` Pathway Schedule ("Overhead or plenum") and the task statement ("The under-floor plenum is usable for routing"), Telecom Cable Tray and Chilled Water Pipe are routed in the `565 mm` under-floor plenum (`-600..-35 mm`) while Power Busway is routed overhead (`+2610..+2757 mm`), eliminating all crossings and floor penetrations.