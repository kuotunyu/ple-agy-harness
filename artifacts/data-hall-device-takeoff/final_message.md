The device takeoff and priced bill of materials have been delivered to `/filesystem/final_batch4__electrical_task17_ec_0205_d100__blind/output/submission.zip`, containing all five required files (`takeoff.csv`, `locations.csv`, `bom.csv`, `register.csv`, and `basis.md`).

### Key Results

| Metric | Result |
|---|---|
| **Basket Total (Work Required — Attribution Rows)** | **$17,933.05** |
| **Purchase Total (With 5% Spare Stock & Whole Cartons)** | **$21,116.30** |
| **Total Scheduled Devices** | **242** across 15 active type marks (`R8` = 0, `F6` = 0) |
| **Governing Issue** | **Addendum No. 02 (2026-08-07)** postdates Rev 2 drawings (2026-07-27) and IFC (2026-07-24); Item 02-1 deletes 4 clouded `R1`s in Grid Bay `A1` on `E-201` and adds 2 `R2`s (`DRY-MASONRY`) at the 1st and 2nd deleted positions from the south |
| **Unresolved Symbols (0 Quantity Carried)** | **2 instances** of a square-enclosing-a-diamond symbol not in `E-001`: `E-232` Grid Bay `A4` (PDU Gallery 2 of 7) and `E-233` Grid Bay `C4` (PDU Gallery 6 of 7) |
| **While-in-Use Extra-Duty Hood** | Required by Spec 26 20 00 2.3 / UFGS 26 20 00 2.12.2 for `DAMP` and `R5` receptacles; absent from `device_catalogue_2026.md`, documented in `basis.md` with no BOM line carried |

### Device Takeoff Summary (`takeoff.csv`)

| Type Mark | Qty | Condition Split | Sources |
|---|---:|---|---|
| `R1` | 51 | `DRY-MASONRY`: 19, `DRY-STUD`: 19, `RATED-2HR`: 10, `DAMP`: 3 | `E-201`–`E-204`, `E-231`–`E-233` (net of ADD-02 `-4` in `E-201` bay `A1`) |
| `R2` | 8 | `DRY-STUD`: 6, `DRY-MASONRY`: 2 | `E-232`, `E-233`, plus ADD-02 `+2` in `E-201` bay `A1` |
| `R3` | 8 | `DRY-STUD`: 7, `DAMP`: 1 | `E-231`–`E-233` |
| `R4` | 6 | `IG`: 6 | `E-202`, `E-233` |
| `R5` | 32 | `DRY-STUD`: 28, `DAMP`: 4 | `E-201` (4 drawn in Entry Vestibule) + Keynote `<2>` (28 CRAH units: 4 perimeter + 24 in-row per `A-101`/`A-102`/`M-101` Rev 2) |
| `R6` | 4 | `EMERGENCY`: 4 | `E-201`, `E-203`, `E-231`, `E-233` |
| `R7` | 6 | `ACCESS-FLOOR`: 6 | Keynote `<3>` (6 PDUs per `A-601`/`A-102`) |
| `R8` | 0 | — | Legend entry with no instances |
| `J1` | 38 | `DRY-MASONRY`: 18, `RATED-2HR`: 13, `DRY-STUD`: 5, `DAMP`: 2 | `E-201`–`E-204`, `E-231`, `E-232` |
| `P1` | 7 | `DAMP`: 3, `DRY-STUD`: 3, `RATED-2HR`: 1 | `E-201`–`E-203`, `E-231`–`E-233` |
| `F1` | 12 | `DRY-MASONRY`: 8, `RATED-2HR`: 2, `DRY-STUD`: 2 | Keynote `<1>` (8: 4 North + 4 South bays on `P2`) + Keynote `<4>` (4 egress doors: `D-01`, `D-02` in `P-P1`; `D-04` in `W-W`; `D-05` in `W-E`; `D-03` non-egress excluded) |
| `F2` | 4 | `RATED-2HR`: 2, `DRY-STUD`: 1, `DAMP`: 1 | `E-211`, `E-231`, `E-233` |
| `F3` | 3 | `DRY-MASONRY`: 1, `DRY-STUD`: 1, `RATED-2HR`: 1 | `E-211`, `E-233` |
| `F4` | 6 | `CEILING`: 6 | `E-211` |
| `F5` | 30 | `ACCESS-FLOOR`: 30 | `E-211` (25), `E-232` (2), `E-233` (3) |
| `F6` | 0 | — | Legend entry with no instances |
| `D1` | 27 | `CEILING`: 27 | `E-211` (25), `E-231` (1), `E-232` (1); Div 23 furnished, Div 26 install-only (`INS-DUCT-DET`) |

### Verification Performed
- Verified all 5 deliverables inside `output/submission.zip` for exact schema headers, exact agreement between `takeoff.csv`, `locations.csv`, and `bom.csv` attribution rows, exact unit-price band selection from `price_list_2026Q2.md` based on total required quantity, `>=5%` spare stock and whole-carton rounding on all 17 `(PURCHASE)/(STOCK)` rows, and complete coverage of all 23 clauses (`E-01` through `E-22`, including `E-04b`) in `register.csv`.