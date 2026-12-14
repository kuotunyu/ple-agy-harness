The complete 95% construction documents deliverable package has been generated, verified, and written to [submission.zip](file:///filesystem/final_batch4__mechanical_task3_ct_heat_lcc__blind/output/submission.zip).

### Package Contents (`output/submission.zip`)
1. `CT_SCHEDULE_CUP.dxf`, `CT_SCHEDULE_ANNEX.dxf`, `CT_SCHEDULE_LAB.dxf` — cooling tower schedules (`M-CTWR-SCHD`), closed support-frame plan outlines in M-401 Revision C roof coordinates (`M-CTWR-PLAN`), and revisioned title blocks (`G-TBLK`).
2. `CT_CALC_CUP.xlsx`, `CT_CALC_ANNEX.xlsx`, `CT_CALC_LAB.xlsx` — five-sheet calculation workbooks (`DesignPoint`, `OffDesign` with 180 scenario bins summing to 8,760.0 hr/yr, `WaterBalance`, `Energy`, and `LifeCycleCost`).
3. `constraint_register.csv` — 88 atomic rows mapping every adopted governing document and clause/table/revision, with zero superseded or cancelled documents cited as authority.
4. `design_basis.md` — governing criteria, required conflict-resolution and governing-constraint lines, climatic/psychrometric/water-chemistry/LCC methods, and design margins.

### Key Results

| Plant | Selected Plant | Flow (gpm) | CWS Reset (Floor / Offset) | COC (Max) | Peak Demand / MCC Spare (kW) | Annual Makeup / Alloc. (kgal) | LCC (USD) | Basic Design LCC (USD) | Net Savings (USD) | Governing Constraint (Margin) |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---|
| **CUP** | 4 × `CTX-0600-S`, `SS-304`, `DE-2`, Prem. 20 hp (91.7%) | 1,800.0 | 62.1 °F / +11.5 °F | 4.14 (4.142) | 515.07 / 528.00 | 9,671.4 / 10,300 | $5,646,740 | $5,891,448 | **$244,708** | `electrical capacity` (`0.0245`) |
| **ANNEX** | 4 × `CTX-0600-S`, `SS-304`, `DE-2`, Prem. 20 hp (91.7%) | 1,800.0 | 79.4 °F / +11.5 °F | 4.00 (4.001) | 570.73 / 590.00 | 12,588.5 / 12,600 | $7,638,726 | $7,900,808 | **$262,082** | `water allocation` (`0.0009`) |
| **LAB** | 3 × `CTX-0900-H`, `SS-304`, `DE-2`, Prem. 20 hp (91.7%) | 2,028.0 | 57.4 °F / +8.9 °F | 3.88 (3.881) | 634.81 / 641.14 | 16,915.0 / 17,400 | $7,769,016 | $8,064,176 | **$295,160** | `electrical capacity` (`0.0099`) |

### Key Criteria & Engineering Determinations
- **Conflict resolutions:** Adopted `UFC 3-410-01 2-4.2.4` over `GSA PBS-P100 5.3.1` for tower sizing wet-bulb (80.0 °F = 75.0 + 5.0 °F from Phoenix Sky Harbor 2022–2024 FM-15/FM-16 POR; redundancy evaluated at 81.0 °F = 76.0 + 5.0 °F per `GSA PBS-P100 5.1.3` and `RFI-031`); adopted `UFM 3-230-13` (2026) over superseded `UFC 3-230-13` (2023); adopted `M-401 Revision C` over superseded `M-401 Revision B`.
- **Site & utility updates incorporated:** `PW-LTR-019` Amendment No. 1 (ANNEX annual allocation reduced to 12,600 kgal/yr); `RFI-034` (MCC-R3 spare capacity reduced by 18.86 kW for EF-L7/L8/L9 to 641.14 kW); WQP 2022-07-26 complete analysis of record (`WT-01` PSI ≥ 5.60 at achieved design CWR).
- **Freeze protection (`DC-02 5.4`):** 99.6% annual dry-bulb is 41.0 °F (> 32 °F), so `BASINHEATER = NO`.
- **Evaporation formulation (`DC-02 7`):** `SATURATED-EXIT` declared and used consistently across schedules, water balances, allocation checks, and `EC-01` LCC pricing.
- **Economic basis (`10 CFR 436`, `EC-01`, NIST 2025 Annual Supplement):** 3.0% DOE real discount rate (1.5% implied inflation), 1-yr construction + 25-yr service = 26-yr study period, delay-adjusted `UPVStarElectricity = 15.335223`, `UPVNonFuel = 16.905969`, and `UPVStarWater = 21.777005` (real water escalation via Fisher equation). Conservative scheduled design CWS (86.5 / 87.0 / 87.5 °F) provides 17.5–20.0% thermal capability margin while all cells sit strictly inside single `S-401` framing zones with ≥ 6 ft air-inlet clearances and 35–46 ft separation from outdoor air intakes.