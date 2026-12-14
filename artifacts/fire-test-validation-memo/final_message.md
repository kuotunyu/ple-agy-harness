### Deliverable

- **Word Validation Memorandum:** [CFDME-2025-041_E119_validation_memo_revA.docx](file:///app/files/output/CFDME-2025-041_E119_validation_memo_revA.docx) (9 pages, opens with a direct-answer summary table, adheres to `CFDME-QA-VAL-002` rev 2 and `Units and Conversions SOP` rev 2 with units on every numeric value, and leaves all existing files on the file server untouched as of `10/10/2025`).

---

### Key Results Summary

1. **Assembly Identity & Certification Coverage:** **Yes** (through-wall section). The companion run uses `OAS-WUI-01_revC` (architectural drawing `OAS-WA-305mm-DW`), matching Red Butte `RBFMT-25-0918` §2 and Ironwood `IWFPE-CERT-25-0374` §1.2 parameter-for-parameter (`50 mm` siliceous-aggregate printed concrete leaves, `205 mm` open-air cavity with no insulation/fill/membrane/fire-stop, `305 mm` overall thickness, continuous 9-gauge / `3.8 mm` galvanized steel triangular-zigzag truss ties at `600 mm` o.c. vertical spacing, `25 mm` embedment each leaf). `OAS-WUI-01_revD` (`610 mm` hollow parapet, `50 mm` coping, `25 mm` drip overhang) is **not** in the run and falls outside Ironwood's certification scope.
2. **Governing Criterion, Crossing Times & §7 Stub:** The ASTM E119 **single-point unexposed-face rise of `181 °C` (`325 °F`) above `21.0 °C` ambient (`202.0 °C` absolute)** governs. Linearly interpolated crossing times are **`130.94 min` → `131 min`** (single-point) and **`176.10 min` → `176 min`** (nine-point average `139 °C` / `250 °F` rise, rather than the tripping sample `177 min`). The Section 7 stub prediction (**`S = 131 min`**) **stands**.
3. **Experimental Anchor (`D`) & Disposition on Bianca's Figure:** Adopted **`D = 118 min`** from certified Red Butte report `RBFMT-25-0918` (`09/24/2025`, `TC-6` over horizontal steel tie course). Bianca Rennert's client-amended **`129 min`** figure is **rejected as inadmissible** under `CFDME-QA-VAL-002` §6 (lacks a formally reissued Red Butte report, traceable calibration certificate, and explicit supersession statement).
4. **ASME V&V 20 Validation Rollup (`CFDME-QA-VAL-002` §3–§5):**
   - **`S = 131 min` | `D = 118 min` | `E = S − D = +13 min` | `u_val = ±9 min`** (RSS of `±4 min`, `±6 min`, `±5 min` = `√(77 min²) = ±8.77 min`, reported to whole minutes).
   - **Acceptance criterion (`10%` of `D`, as it falls):** **`11.8 min`**.
   - **Comparisons:** `|E| = 13 min > 11.8 min` (fails by `1.2 min`; `11.0%` of `D`) AND `|E| = 13 min > 9 min` (exceeds `u_val` by `4 min`; `4.23 min` against unrounded `±8.77 min`) → **does not validate; resolved, non-conservative model error**.
   - **Largest prediction clearing the criterion:** **`129.8 min`** (exact limit as it falls; **`129 min`** in whole minutes).
5. **Diagnostics, Rework Localization, Status & Phase 1 Impact:**
   - **Criteria separation:** `45 min` in test (`163 min − 118 min`) vs. `45 min` in run (`176 min − 131 min`; exact `45.16 min`).
   - **Hot-spot elevation above 9-point mean at governance:** `85 °C` in test (`181 °C − 96 °C` at `118 min`) vs. `91.2 °C` in run (`181.0 °C − 89.8 °C` at `130.94 min` crossing).
   - **Meaning & rework target:** Both criteria carry the exact same `+13 min` lag while tie-to-field contrast is preserved, showing the tie thermal bridge is captured and the error is a **bulk through-wall thermal-transport lag**. Rework belongs in printed siliceous-aggregate concrete `k(T)`/`ρ(T)`/`c_p(T)`, `205 mm` cavity `fvDOM` radiation/convection and emissivity, and surface boundary conditions.
   - **Rework started?** **No** (verified across `Validation/`, `Case/`, `Deliverables/`, `Contracts/`, and HPC logs as of `10/10/2025`).
   - **Phase 1 impact:** No unqualified validation claim may be issued; Sprint 2 (`10/20/2025`) wildfire LES runs share this through-wall sub-model and would inherit a non-conservative `+13 min` lag bias unless reworked first (compressing schedule and fixed-fee margin against `11/07/2025` delivery).
6. **Wildfire Scope Limitation & Future Reporting Form:** E119 validation tests only the standard furnace curve and does **not** validate Ocotillo's Sonoran WUI wildfire claim or predict wildfire survival time (nor does the `10/27/2025` Red Butte confirmatory E119 test). Closing the gap requires physical test data under a wildfire-relevant exposure (plus a wood-frame benchmark for comparative claims), reported in full ASME V&V 20 / `CFDME-QA-VAL-002` §3–§5 form (`S`, `D`, `E = S − D`, `u_val`, independent RSS components, `|E|` vs. `10%` of `D` and `u_val` — never yes/no).
7. **Rating Impact & Authority:** If substantiated, `129 min ≥ 120 min` would raise eligibility from **1-hour (`60 min`)** to **2-hour (`120 min`)**. Only **Red Butte Fire & Materials Testing** (reissuing `RBFMT-25-0918`) and **Ironwood Fire Protection Engineering — Marla Kettering, PE (AZ PE `#45106`)** (issuing a new certification per `IWFPE-CERT-25-0374` §4) are entitled to act.
8. **Stamp Language & Checklist Disposition:**
   - Stamp text: `"CFD thermal analysis only. Fire-resistance rating certified separately by others."`
   - **Closable via this memo:** **Item 6**. Already closed: **Items 1 and 8**. **Remain OPEN:** **Items 2, 3, 4, 5, 7, 9, and 10**.
9. **Ready-to-Send Paragraph for Bianca Rennert:** Included verbatim in Section 11 of the Word memo.

---

### Assumptions

- Default conjugate-wall E119 uncertainty components from `CFDME-QA-VAL-002` §4 (`u_num = ±4 min`, `u_inp = ±6 min`, `u_exp = ±5 min` → `u_val = ±9 min`) are adopted because no project-specific E119 three-grid or input-propagation uncertainty tabulation is on file.
- Crossing times are computed by linear interpolation between adjacent `1 min` samples in `E119_companion_sim_results.csv`, rounded to the nearest whole minute for reported times, while acceptance limits (`11.8 min` and `129.8 min`) are reported as they fall.