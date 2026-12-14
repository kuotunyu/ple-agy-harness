Delivered the complete Tull Creek Data Hall PCW cleaning, flushing, and passivation turnover package to [`output/submission.zip`](file:///filesystem/final_batch4__mechanical_task5_pcw_flush_mop__blind/output/submission.zip) containing all seven required files (`flush_plan.csv`, `chemistry_plan.csv`, `acceptance_matrix.csv`, `schedule.csv`, `resources.json`, `constraint_register.csv`, `MOP.md`).

### Key Engineering Results

| Item | Result |
| :--- | :--- |
| **Total Programme Cost** | **$48,483.70** (Skids: $9,830.00 · Crews: $18,040.00 · Water: $4,936.58 · Sewer: $4,168.79 · Tanker Haul: $4,446.34 · Chemicals: $7,062.00) |
| **Governing Constraint (All 8 Circuits)** | `discharge_volume` (`margin 0.0074` — 496,284.1 gal sewered vs. 500,000 gal `SW-03 RevB` cap) |
| **Cascade Chain** | 7-link volume-ordered chain `C1 -> C5 -> C3 -> C4 -> C8 -> C2 -> C6 -> C7` saving **38,265.6 gal** of both makeup water and sewer effluent |
| **Effluent Haul-Off** | **26,466.3 gal** (`CHEM_CLEAN` spent cleaner from C4–C7 due to Cu > 1.0 mg/L and C8 due to Zn > 1.0 mg/L per `VD-06 Note 3` & `SW-03 RevB`) |
| **Hydrostatic Testing** | **C3, C5, C6, C7** tested at 127.5 psig for 120 min (Day 0, completed at 8.0 h <= TM-1 144 h) because `TR-0414`, `TR-0416`, `TR-0417`, `TR-0418` are missing from file (`01 91 13 cl. 1.3`); **C1, C2, C4, C8** accepted on file (`TR-0412`, `TR-0413`, `TR-0415`, `TR-0419`) and not retested |
| **Treatment & Turnover** | **Polysilicate-Azole** (`PS-330` + `TA-90` on copper circuits C4–C7) with **`RETAIN_AND_TOP_UP`** across all 8 circuits; Nitrite and Molybdate-Nitrite excluded by `SW-02` `Cl + SO4 = 860 mg/L > 800 ppm` (`UFC 3-230-13 cl. 6-2.2.2, 6-2.2.4`) |
| **Cleaners & Dispersant** | `CL-100` on C1–C5, C7; neutral-pH `CL-210` on aluminium/galvanized C6, C8 (`UFC 3-230-13 cl. 10-1.1`); `PD-45` at 4.0 ppm active polymer on all circuits (`cl. 5-3.7`) |
| **Fleet & Schedule** | `FS-1200-A` (7 days, first used Day 7 >= 48 h per `SI-05`), `FS-600-A` (8 days), `FS-600-B` (2 days); 22 total crew-shifts (`CREW-1`: 18, `CREW-2`: 4); 0 gal drawn on Day 6 (`SI-04`); all milestones met (`TM-1` 8.0/144 h, `TM-2` 242.6/528 h, `TM-3` 654.3/1056 h, `TM-4` 676.5/1128 h) |

### Key Conflicts Resolved & Exclusions Documented in `MOP.md`
- **`SW-03 RevB` vs. `SW-03 Rev A` / `RFI-031`**: Applied the reduced 500,000 gal sewer cap from `SW-03 RevB` (2026-07-21) with Rev A local limits carried forward.
- **`CX-02` vs. `01 91 13 cl. 1.3`**: Scheduled hydrostatic tests only for the four circuits lacking pressure chart evidence (`C3, C5, C6, C7`).
- **`SW-02 Note 1` vs. `C-101 SV-2/SF-1` vs. `UFC 3-230-13 Table 6-1`**: Used unsoftened `MAKEUP` for bulk flushing/rinsing and `SV-2` softened water (~5,225 gal/day capacity) for the small `FINAL_FILL` top-ups (`<= 2,580 gal/circuit`).
- **Excluded / Superseded / Cancelled Documents**: Recorded in `MOP.md` and excluded from `constraint_register.csv` (`UFC 3-240-13FN`, `M-PID-103 Rev A`, `SW-03` Rev A volume cap, `40 CFR 122`, `Section 22 11 23`, `RFI-009`, `VD-08`).