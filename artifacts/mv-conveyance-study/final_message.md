The 13.8 kV site distribution conveyance study package for Pacific Crest Space Force Annex (Solicitation FA4610-26-R-0031, Project PCSFA 24-0117) has been delivered to `/filesystem/final_batch4__electrical_task12_conveyance_study__blind/output/submission.zip`, containing at the zip root:
- `conveyance_study.xlsx` — all 11 template sheets (`Items`, `Segments`, `Structures`, `Pulls`, `Alternatives`, `Takeoff`, `LaborRates`, `EquipmentRates`, `Markups`, `Register`, `Findings`) with live Excel formulas in `LaborRates`, `Alternatives` (`SUMIFS` and full markup roll-up), and `Items`.
- `conveyance_study_report.md` — executive summary, estimating basis, labor/equipment rate tables, per-item engineering design and alternative comparison tables (labor hours, direct cost, total project cost, and cost/LF for all 34 evaluated alternatives), and Government-furnished document findings.

### Key Results — Recommended Conveyances

| Item | Feeder | Recommended Type | Cable / OH Conductor | Sets | Design Current (A) | Governing Ampacity/Set (A) | Route Length (ft) | Total Project Cost ($) | Cost/LF ($/LF) |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| C01 | F1 (SS-1 → MB-1 MSG-A) | **CEDB** | 500 kcmil MV-105 | 2 | 640 | 331.5 | 858.9 | $270,010.87 | $314.37 |
| C02 | F2 (SS-1 → MB-1 MSG-B) | **OH** | 350 kcmil MV-105 / 336.4 ACSR | 2 | 560 | 299.1 | 1,331.4 | $239,232.50 | $179.69 |
| C03 | F3 (SS-1 → CUP-1 SWG-C1) | **CEDB** | 500 kcmil MV-105 | 1 | 400 | 466.1 | 342.8 | $72,292.20 | $210.86 |
| C04 | CF-2 (CUP-1 → LS-2 TX-LS2) | **CEDB** | 250 kcmil MV-105 | 1 | 60 | 291.6 | 1,209.7 | $224,520.06 | $185.60 |
| C05 | A-3 (MB-1 MSG-A → USS-A1) | **RMC** | 250 kcmil MV-105 | 2 | 200 | 160.0 | 400.0 | $208,869.37 | $522.17 |
| C06 | F4 (SS-1 → GH-1 TX-GH1) | **OH** | 250 kcmil MV-105 / 1/0 ACSR | 1 | 40 | 196.0 | 1,802.8 | $112,281.34 | $62.28 |
| C07 | CF-1 (CUP-1 → W-3 TX-W3) | **CEDB** | 250 kcmil MV-105 | 1 | 120 | 291.6 | 643.6 | $104,958.26 | $163.09 |
| **TOTAL** | **All 7 Circuits** | | | | | | | **$1,232,164.60** | |

### Key Engineering & Cost Highlights
- **Short-Circuit Withstand (PCSFA-IEDS 2.4):** Available bus fault currents at 0.5 s backup clearing (16.5 kA at SS-1, 14.2 kA at SWG-C1, 15.8 kA at MSG-A) all exceed 4/0 AWG capability (14.1 kA at 0.5 s), establishing **250 kcmil** (16.6 kA at 0.5 s) as the minimum MV cable size project-wide.
- **Route & Shared-Infrastructure Optimization:**
  - **C02 & C06 (`OH`):** Routed outside the congested industrial area (`y < 300` and east of `x = 1150` for C02), saving ~$126.3k on C02 and ~$238.0k on C06 compared to CEDB while maintaining ≥20 ft SS-1 Bus A/B separation (IEDS 4.4).
  - **C04 & C07 (`CEDB`):** Share a 375 ft corridor along `y = 1083` (including the 50 ft Mission Drive HDD crossing and shared manhole `MH-C04-1` at `(1030, 1083)`), split 50/50 per RFP 3.7; routing east of the `RR-SPUR-2` bumper post (`x = 1002`) eliminates a railroad crossing on C07.
  - **C03 (`CEDB`):** Direct diagonal across Parking Lot P-1 (saw-cut/patched, reinforced + 5 ft beyond edges) with a 54-in-cover crossing under gas line G-4 eliminates a manhole.
  - **C05 (`RMC`):** Only admissible indoor conveyance (`TRAY-LD` excluded by UFC 3-520-01 Art. 328; `TRAY-EN` requires 18 in vertical space vs. 14–16 in available on A-501; `EMT` prohibited in equipment rooms per UFGS 26 20 00 3.1.6.2(c) and jams at D/d = 3.12). Uses 2 sets of 250 kcmil in 5 in RGS (320 A ≥ 200 A, D/d = 3.63, no jamming).
- **Markups & Rates:** CA20260022 Mod 5 (29 CFR 1.6(c)(2)(ii)(A)), EP 1110-1-8 Vol. 7 Region VII rates adjusted for jobsite diesel ($4.38/$2.26) and gasoline ($5.12/$2.49), BLS PPI WPU102603 conductor indexing (494.096/482.612) + 9.5% sales tax, JOOH 9.5%, HOOH 4.5%, weighted-guidelines profit 7.9494%, effective 15-month Class B bond rate 1.3175%, UFS 3-701-01 Table 4-2 escalation factor 1.019388 (2026-09-15 to midpoint 2027-08-18), contingency 5.0%, SIOH 5.7%, and Area Cost Factor = 1.00 (UFS 3-701-01 4-1.1).

### Findings Reported in Government-Furnished Documents (7 Total)
1. **F-01 (`E-001` Rev B):** Lists F1 51P pickup as 560 A vs. governing `Protective Device Settings Schedule Rev D` (640 A).
2. **F-02 (`TD-15AL-133` Rev 3):** General catalogue SWBP limit 1,000 lb/ft superseded by approved submittal `SUB-33 71 02-07` (600 lb/ft).
3. **F-03 (`Attachment J-3`):** Attaches CA20260022 Mod 2, superseded by Mod 5 (2026-08-06, ≥10 days before 2026-10-08 sealed bid opening).
4. **F-04 (`Government_Estimate_Template_PCSFA_FY26.xlsx`):** Improperly applies MILCON ACF 1.16 to a bottom-up local estimate (prohibited by UFS 3-701-01 4-1.1; used 1.00).
5. **F-05 (`C-101` Rev 4):** Shows W-12 top depth as 72 in vs. governing `SUE-24-0117` measured 56 in (Mission Drive HDD routed at 84 in cover for ≥12 in vertical clearance).
6. **F-06 (`GEO-24-0117` Table 2):** Classifies all 12 borings as OSHA Type B despite granular sand and shallow groundwater in B-7 (SP 3–9 ft, GW 4.0 ft) and B-10 (SM 2–12 ft, GW 3.0 ft), which are Type C per 29 CFR 1926 Subpart P Appendix A.
7. **F-07 (`C-101` Rev 4):** Omits retained tree T-208 `(170, 395, 14" DBH)` from `TS-24-0117` and plots tree circles at 0.8 ft/in DBH instead of the 1.0 ft/in TPZ radius required by IEDS 4.14.