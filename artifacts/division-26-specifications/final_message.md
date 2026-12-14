### Deliverable Summary

The final submittal package has been written and verified at [submission.zip](file:///filesystem/final_batch4__electrical_task8_electrical_specs__blind/output/submission.zip) (352 KB), containing:

1. **`specs/`** — Six tailored Division 26 UFGS project specification sections (per SOW 3.9, Army design-bid-build, English inch-pound units, UFS 1-300-02 format with literal paragraph/list numbering, zero unresolved brackets or blanks, reconciled references, valid project-manual cross-references, and SOW Table 2 submittal reviewer codes):
   - `specs/26 05 73 POWER SYSTEM STUDIES.docx`
   - `specs/26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx`
   - `specs/26 24 13 SWITCHBOARDS.docx`
   - `specs/26 32 15 ENGINE-GENERATOR SET, STATIONARY (STANDBY).docx`
   - `specs/26 36 23 AUTOMATIC TRANSFER SWITCHES.docx`
   - `specs/26 51 00 INTERIOR LIGHTING.docx`
2. **`design_basis.xlsx`** — Complete electrical design basis workbook with all seven required sheets: `Sections` (6 rows), `Feeders` (17 rows), `ShortCircuit` (11 rows), `Photometric` (36 rows), `StepLoad` (3 rows), `Register` (32 governing requirements), and `Findings` (14 documented defects and resolutions).

---

### Key Engineering Results

- **Feeders (FDB-01 + IFC + CDS-7 + RDS-1 + IES-26 4.6/4.7):**
  - All 17 feeders sized with copper conductors (`XHHW-2` feeders, 75 °C terminations, 0.9 PF) against coordinated IFC one-way routed lengths (`MSB` 251.5 ft, 6×4/0 Cu in 4 in PVC Sch 40, VD 1.475%, fill 12.73%; `GEN-ATSL` 219.0 ft, 1×#4 Cu in 1.25 in PVC Sch 40, VD 1.447% ≤ 2.0% emergency limit; `GEN-ATSE` 225.0 ft, 1×4/0 Cu in 2.5 in PVC Sch 40, VD 1.318%, fill 34.05%).
  - **Model Defect (`F-01`):** Feeder `LE1` (125 A at 208 V) is modelled in 1.25 in EMT (1.496 in²), where minimum compliant #1 AWG Cu (130 A) yields 51.27% fill (> 40%). Revised to **1.5 in EMT** (2.036 in², 37.67% fill ≤ 40%, VD 0.166% ≤ 2.0%).
- **Short-Circuit Study (SCB-01 + UP-4410 Rev 2 + DD-03 + UFC 3-520-01 3-2):**
  - Recalculated with the upsized 1000 kVA utility transformer (`Z = 5.75%`, `X/R = 6.5`; primary 250 MVA, `X/R = 12`) and coordinated IFC feeder lengths/conductors:
    - `MSB` (480 V): **17.52 kA** available → **18 kA** minimum rating (no series ratings).
    - `H1A` (15.57 kA), `ATS-E` (15.54 kA), `HE1` (14.56 kA) → **18 kA** minimum rating.
    - `HM1` (11.46 kA), `H2A` (10.54 kA), `ATS-L` (11.03 kA) → **14 kA** minimum rating (UFC 3-520-01 480 V floor).
    - `LP1A` (5.86 kA), `LP2A` (4.06 kA), `LC1` (2.79 kA), `LE1` (2.86 kA) → **10 kA** minimum rating (UFC 3-520-01 208 V floor).
- **Interior Photometrics (PCB-01 + IES-26 11.6/11.7 + IFC + LM-63):**
  - As-modelled building had whole-building interior LPD = **0.2940 W/ft²** (> 0.285 W/ft² limit), 2 under-lit rooms (`102` Open Office A at 22.60 fc; `116` Communications Room at 21.08 fc), and 3 severely over-lit rooms (`140` Training Room at 60.24 fc; `198` & `280` Unit Storage at 28.17 fc each).
  - Revised those 5 rooms per PCB-01 para 8 (`102`: 18→24 L1; `116`: 4→5 L5; `140`: 30→16 L1; `198`: 16→6 L5; `280`: 16→6 L5). All 36 spaces now meet IES-26 11.6 illuminance and uniformity targets within ±10% margin, and whole-building interior LPD is **0.2680 W/ft²** (≤ 0.285 W/ft²).
- **Generator Step-Load Sequence (GSB-01 + IES-26 10.6/10.7 + GEN-1 + M-601):**
  - Minimum compliant sequence is **3 steps** (total running load 144.0 kVA = 115.2 kW ≤ 150 kW):
    - **Step 1 (ATS-L, Art. 700, ≤ 10 s):** `EGRESS-LTG, FIRE-ALARM, COMM-MNS, ELEV-CTRL` — 40.0 kVA start, **2.50%** dip, **0.80 s** recovery.
    - **Step 2 (ATS-E, Art. 702, 30 s after ATS-L):** `AHU-1, CHWP-1, RECEPT-HE1` — 159.8 kVA start, **9.07%** dip, **1.33 s** recovery.
    - **Step 3 (ATS-E, Art. 702, delayed step):** `AHU-2, CHWP-2, EF-1-4` — 167.0 kVA start, **9.14%** dip, **1.33 s** recovery.
  - All steps comply with IES-26 10.7 (≤ 15% dip, ≤ 3.0 s recovery).

---

### Key Assumptions & Document Resolutions

- **Precedence & Superseded Material:** Applied SOW 1.5 precedence and excluded superseded/non-governing files (`OPR Rev A`, `E-601 Rev B`, `UP-4410 Rev 1`, `VA PG-18-10`, `10 CFR 434/435`, and IFC `E-SUPERSEDED` segments).
- **Motor Starting & Motor Fault Contribution:** Followed `M-601` and `GSB-01` para 3 (across-the-line locked-rotor kVA for AHU-1/AHU-2 with no reduced-voltage credit) and retained `E-601`/`SCB-01` motor FLA basis (77.6 A at HE1, 182 A at HM1) while verifying that M-601's 103.4 A at HE1 (+0.10 kA) does not alter any 18 kA standard equipment rating; both discrepancies are logged on `Findings` (`F-08`, `F-09`, `F-10`).