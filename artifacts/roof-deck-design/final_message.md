### Deliverable

The complete roof deck design package has been written to:
- `/filesystem/final_batch4__structural_task7_roof_deck_design__blind/output/submission.zip`

It contains all four required files at its root:
1. **`deck_design.xlsx`** — Complete schedules (`Zones`, `DesignBasis`, `Drifts`, `CalcSummary`, `Diaphragm`, `BOM`).
2. **`roof_deck_plan.dxf`** — Roof framing and deck zoning plan in feet (grid origin 1-A), with 14 closed `LWPOLYLINE` zone rectangles on `S-DECK-ZONE`, centered `TEXT` labels on `S-DECK-TEXT`, framing on `S-FRAMING`, and framed openings (`RO-1`, `RO-2`, `RO-3`) on `S-OPENING`.
3. **`constraint_register.xlsx`** — `Register` sheet with 81 atomic, verified requirements citing only current governing documents and verbatim clause values.
4. **`design_basis.md`** — Full design narrative covering document governance/conflict resolution, snow/wind/seismic bases, in-plane FE diaphragm analysis and classification, and zoning/cost optimization.

---

### Key Design Results

| Metric / Parameter | Value | Governing Limit / Basis |
|---|---|---|
| **Governing Geometry & Criteria** | `DC2-A-STR Rev C`, `EOR-DC-RD-01 Rev 2`, `A-201 Rev C`, `M-401 Rev C`, `S-101 Rev 3`, `LAT-2026-003 Rev 1`, `SNOW-2026-014` | Transmittal `T-118`, `OBD-DC2-A`, `UFC 3-301-01` |
| **Snow Basis** | `pg = 63 psf`, `Ce = 0.90`, `Ct = 1.0`, `Is = 1.10` → `pf = 43.66 psf`, `gamma = 22.19 pcf`, `hb = 1.968 ft` | `SNOW-2026-014`, `EOR-DC-RD-01 Rev 2` Sec 5 |
| **Roof Live Load** | `Lr = 20 psf` (unreduced; deck tributary area `18 sf <= 200 sf`) | `UFC 3-301-01 Table E-1` item 51, `EOR-DC-RD-01 Rev 2` cl 4.2 |
| **Key Snow Drifts** | `MEP-PH-1 W`: `104.28 psf` (`60.0 → 41.20 ft`); `SCR-N S`: `89.48 psf` (`164.0 → 147.85 ft`); `PARAPET N`: `34.01 psf` (`180.0 → 167.74 ft`); `RTU-1 E`: `98.17 psf` (`36.0 → 53.70 ft`) | `EOR-DC-RD-01 Rev 2` cl 5.4 & 5.5 |
| **Seismic Basis** | `SDS = 0.44`, `Ie = 1.25`, `R = 3.25`, `w_seismic = 26.73 psf` (`18.0 + 0.20 × 43.66`), `Fpx = 195.43 kip` | `EOR-DC-RD-01 Rev 2` Sec 7, `LAT-2026-003` Sec 5 |
| **Diaphragm Classification** | **Semi-rigid** in all lateral scenarios (`max rel. deflection / avg. frame drift = 0.97 <= 2.0`) | `EOR-DC-RD-01 Rev 2` cl 9.3 |
| **Governing Lateral Demands** | Max shear `921.9 plf` (`S08`), max deflection `1.417 in <= 1.60 in` (`S08`), max chord `30.47 kip <= 38.0 kip` (`S08`), max amplified collector `57.13 kip <= 58.0 kip` (`S10`) | `EOR-DC-RD-01 Rev 2` cl 9.2, `LAT-2026-003` Table 6-1 |
| **Deck Zoning** | **3 zones, 14 rectangles, 2 gages (18 ga & 22 ga; 16 ga excluded due to 14-wk > 9-wk lead time), 3 attachment patterns**: `Z1` (`18 ga 36/9 SCREW-10 @ 4`, `8,640 sf`), `Z2` (`22 ga 36/9 BP @ 4`, `15,768 sf`), `Z3` (`18 ga 36/7 SCREW-10 @ 3`, `17,784 sf`) | `EOR-DC-RD-01 Rev 2` cl 10.2–10.6, `OBD-DC2-A` Sec 5 |
| **Net Deck Area & Installed Cost** | `42,192 sf` net (`26,424 sf` 18 ga, `15,768 sf` 22 ga; `19,120` support fasteners, `8,388` sidelap connectors); total installed cost = **`$217,576.36`** | `CP-RD-2026` |

### Key Assumptions & Verification Notes
- **Framed Roof Openings**: `RO-1` (`x=[96,108], y=[48,60]`), `RO-2` (`x=[132,144], y=[120,132]`), and `RO-3` (`x=[180,210], y=[60,80]` → removes `y=[60,84]` on the 6 ft grid) remove 28 cells (`1,008 sf`) from the deck area and are modelled as zero-shear holes in the in-plane diaphragm FE model.
- **Seismic Weight Area**: `Fpx = 195.43 kip` is computed on the gross `240 ft × 180 ft = 43,200 sf` roof plan area per `EOR-DC-RD-01 Rev 2` cl 7.2 and `LAT-2026-003` cl 5.3.
- **In-Plane Diaphragm Analysis**: Verified using the 2D shear-panel (`40 × 6` bays with series harmonic-mean `G'`) and axial-bar (`EA` per `LAT-2026-003 Table 6-2`) FE model with braced-frame springs (`k/2` at each frame column line) and convergence checked down to `k_reg = 1e-5` (regularising spring force fraction `< 0.01% << 2%`). All 10 scenarios (`S01`–`S10`) pass with zero violations.