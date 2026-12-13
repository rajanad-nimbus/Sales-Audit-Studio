# Functional tests

This log records functional tests run against the Sales Audit system. Each test lists what was set up, the steps,
and the expected and actual result of every step. Add each new test as its own section, using the next number.

Code-level tests (unit, integration, component) are listed separately in [TECHNICAL_TESTS.md](TECHNICAL_TESTS.md).

Lifecycle scenarios below run in-process; rows marked component test verify the UI with stubbed API responses.
The same kind of business scenarios, run against the running application with RTLOG files uploaded in the
browser, are in [E2E_BUSINESS_TESTS.md](E2E_BUSINESS_TESTS.md).

| ID | Test | Run on | Result |
| --- | --- | --- | --- |
| [FT-001](#ft-001-pos-control-arrives-but-the-pos-sales-file-does-not) | POS control arrives but the POS sales file does not | 8 Dec 2026; 12 Dec preflight | Initial run failed; clean-data E2E retest **blocked before writes** by audit readiness |
| FT-002 | Post-voided sale does not count | 8 Dec 2026 (automated) | Failed, fixed, **Passed** |
| FT-003 | Paid out and paid in move expected till cash | 8 Dec 2026 (automated) | Failed, fixed, **Passed** |
| FT-004 | Aborted (void) transaction is not a sale | 8 Dec 2026 (automated) | Passed |
| FT-005 | Even exchange nets to zero | 8 Dec 2026 (automated) | Passed |
| FT-006 | Redelivered POS file is not counted twice | 8 Dec 2026 (automated) | Passed |
| FT-007 | Gap in transaction numbers | 8 Dec 2026 (automated) | Passed |
| FT-008 | Transaction older than the back-dating limit | 8 Dec 2026 (automated) | Passed |
| FT-009 | Tender does not cover the sale | 8 Dec 2026 (automated) | Passed |
| FT-010 | Sale includes a Product absent from synced Product data | 8 Dec 2026 (automated) | Passed |
| FT-011 | Post void of a transaction not on file | 8 Dec 2026 (automated) | Passed |
| FT-012 | Till declares less cash than sales | 8 Dec 2026 (automated) | Passed |
| FT-013 | Post void of a sale already exported | 9 Dec 2026; retested 11 Dec (automated) | Failed, fixed, **Passed** |
| FT-014 | Paid out sent without a reason | 9 Dec 2026 (automated) | Passed |
| FT-015 | Paid out sent with a reason | 9 Dec 2026 (automated) | Passed |
| FT-016 | Pull and loan of till cash | 9 Dec 2026 (automated) | Passed |
| FT-017 | Clean day raises no error | 9 Dec 2026 (automated) | Passed |
| FT-018 | Sale 2 arrives with no tender record | 9 Dec 2026 (automated) | Passed |
| FT-019 | A sale item is sent with a return sign | 9 Dec 2026 (automated) | Passed |
| FT-020 | Sale 2 ($50.00) is paid by card | 9 Dec 2026 (automated) | Passed |
| FT-021 | A day with only a till total and Day Close | 9 Dec 2026 (automated) | Passed |
| FT-022 | A day with only the $10.00 return | 9 Dec 2026 (automated) | Passed |
| FT-023 | A file whose sale has no item records | 9 Dec 2026 (automated) | Passed |
| FT-024 | Sale 2 is split $20.00 cash and $30.00 card | 9 Dec 2026 (automated) | Passed |
| FT-025 | The $10.00 return is paid back on card | 9 Dec 2026 (automated) | Passed |
| FT-026 | A second, fuller file arrives later for the same day | 9 Dec 2026 (automated) | Passed |
| FT-027 | Base day with Store, Register, Cashier and Item references loaded | 9 Dec 2026 (automated) | Passed |
| FT-028 | Sales arrive for store 9999, which is not in the Store reference | 9 Dec 2026 (automated) | Passed |
| FT-029 | A sale on register 002, which is not in the Register reference | 9 Dec 2026 (automated) | Passed |
| FT-030 | A sale by cashier C9, who is not in the Cashier reference | 9 Dec 2026 (automated) | Passed |
| FT-031 | $20.00 tax on a $100.00 item at 5.25% | 9 Dec 2026 (automated) | Passed |
| FT-032 | $3.00 tax on a $100.00 item at 5.25% | 9 Dec 2026 (automated) | Passed |
| FT-033 | Unknown Product with all other references valid (same business scenario as FT-010) | 9 Dec 2026 (reference matrix) | Passed — regression path; not counted as a distinct business scenario |
| FT-034 | A $8.00 manual discount with no discount type or promotion | 9 Dec 2026 (automated) | Passed |
| FT-035 | The same discount with a type and promotion | 9 Dec 2026 (automated) | Passed |
| FT-036 | A clean audited day is exported to RMS (item totals) | 9 Dec 2026 (automated) | Passed |
| FT-037 | The day has an unresolved error (unknown item) | 9 Dec 2026 (automated) | Passed |
| FT-038 | The day was already delivered | 9 Dec 2026 (automated) | Passed |
| FT-039 | The $50.00 sale was post-voided | 9 Dec 2026 (automated) | Passed |
| FT-040 | A late sale arrives for an audited day | 9 Dec 2026 (automated) | Passed |
| FT-041 | Two registers; 001 declares $30.00 (right), 002 declares $45.00 of $50.00; Store balancing level | 9 Dec 2026 (automated) | Passed |
| FT-042 | Register 001 is $5.00 over and 002 is $5.00 short; Store balancing level | 9 Dec 2026 (automated) | Passed |
| FT-043 | The missing transaction (number 2) arrives in a later file | 9 Dec 2026 (automated) | Passed, differs from ReSA |
| FT-044 | A stored transaction is sent again with different items | 9 Dec 2026 (automated) | Passed |
| FT-045 | A return names its original sale (transaction 1) | 9 Dec 2026 (automated) | Passed |
| FT-046 | A return names transaction 99, which is not on file | 9 Dec 2026 (automated) | Passed |
| FT-047 | A return takes back 3 tees against a sale of 2 | 9 Dec 2026 (automated) | Passed |
| FT-048 | A historical total has only one comparison source | 11 Dec 2026 (component); 12 Dec desktop replay | Passed — both one-source variants; available amount and missing side remain clear |
| FT-049 | A missing Product is added by ERP sync after POS sale | 11 Dec 2026 (automated lifecycle) | Passed — ERP batch, rule recheck, Store Day re-total and Finance review |
| FT-050 | Product sync schedules the right Store Day follow-up | 11 Dec 2026 (Foundation endpoint) | Passed — open/closed jobs; committed sync survives simulated queue failure |
| FT-051 | Agent review summary is unavailable | 11 Dec 2026 (component) | Passed — visible failure state and retry |
| FT-052 | Case summary changes with the selected case | 11 Dec 2026 (component) | Passed — prior-case summary cleared during next case load |
| FT-053 | Investigation trace shows evidence lookups and rejected citations | 11 Dec 2026 (component); 12 Dec desktop replay | Passed — lookup inputs, outcomes and rejected IDs visible |
| FT-054 | Agent provider rate-limit failures are distinguishable in observability | 11 Dec 2026 (API + component); 12 Dec desktop replay | Passed — aggregate groups by safe cause and labels provider rate limits clearly |
| FT-055 | Non-sale transaction details use neutral transaction terminology | 12 Dec 2026 (component + desktop UI) | Passed — ID is the page title; type appears under Transaction; no detail rows are fabricated |
| FT-056 | Total history identifies an unrecorded definition revision | 12 Dec 2026 (component + desktop UI) | Passed — missing revision is stated precisely; values and re-total provenance remain visible |
| FT-065 | Store Day blocks on a partial POS delivery manifest | 12 Dec 2026 (desktop UI) | Passed — 2 of 3 expected records, close gate held, case and transaction drilldown available |
| FT-066 | One transaction raises both Product-not-found and tender-balance findings | 12 Dec 2026 (in-process + synthetic desktop UI; live E2E attempt) | Rule path and independent-finding desktop interaction passed; live E2E-04 and E2E-90 were **Blocked before writes** because no approved rule release is loaded and one failed audit job needs review |
| FT-067 | Audit retry waits until approved rules are restored | 12 Dec 2026 (API + component + desktop Chrome) | Passed — retry is blocked with a clear reason while the approved Sales Audit rule release is unavailable; no Retry action is shown |
| FT-073 | Finance cannot load agent approval proposals while audit configuration is unavailable | 12 Dec 2026 (API + component + live desktop UI) | Passed — explains the configuration blocker, links to System Health, and keeps Retry available |
| FT-074 | Stale-batch recovery links respect user role permissions | 12 Dec 2026 (component + live desktop UI) | Passed — Sales Auditor receives escalation guidance, Finance gets System Health, Admin gets Imports |
| FT-075 | Needs decision metric opens only decision-ready cases | 12 Dec 2026 (API + live desktop UI) | Passed — count and filter match 161 cases; returned cases are In Review and Ready for Decision |

Result values: **Passed**, **Failed**, **Blocked** (could not be run), and **Retest pending** (fixed, not yet rerun).

---

## FT-001: POS control arrives but the POS sales file does not

| | |
| --- | --- |
| Purpose | Check that a store day is not closed while its POS sales are missing, and that other store days are not held back by it. |
| Run on | 8 December 2026, local Docker environment; 12 December 2026, E2E readiness preflight |
| Store and business date | Store 9753, business date 7 December 2026 |
| Result | Initial run failed. The application fix has automated coverage, but the manual retest is **not passed**: its attempted date already had POS sales, Day Close, and an existing control file. A 12 December clean-data E2E attempt stopped at readiness preflight before creating or uploading data. |

### Setup

- Store 9753 is active in Foundation data, with items QA-SHIRT, QA-TEE and QA-JACKET.
- POS source: switched **off**, and Day Close is required.
- Shopify source: on, with a daily store day cutoff of 23:59 UTC.
- Automatic audit after import and automatic store day close: both on.
- No other data existed for the store. All transaction, store day and case data had been cleared beforehand.

### Test data

The POS file, `fixtures/rtlog/RTLOG_9753_20261207.DAT`, contains:

| Transaction | Items | Tender |
| --- | --- | --- |
| 1 Sale | QA-SHIRT 1 × $20.00, QA-TEE 2 × $10.00 | Cash $40.00 |
| 2 Sale | QA-JACKET 1 × $50.00 | Cash $50.00 |
| 3 Return | QA-TEE 1 × $10.00 | Cash refund $10.00 |
| Cash declaration | | $80.00 |
| Day Close | | |

The supporting feeds, `fixtures/rtlog/simple-9753-20261207-supporting-feeds.json`, contain:
- a POS control total of 3 transactions and $80.00;
- an ERP posting of $80.00;
- a paid Shopify order of $20.00 and its day total.

### Steps and results

| # | Step | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| 1 | Upload the POS file in Imports → Upload → Oracle Retail RTLOG. | The file is refused because the POS source is switched off, and nothing is loaded. | Refused: "POS is switched off. Turn it on in Imports, Sources." No transactions were loaded. | Passed |
| 2 | Load the POS control total. | The store day for 9753 on 7 December opens and waits for POS: "Waiting for POS Day Close". It is not closed. | At 15:50:02 UTC the store day opened, was totaled and was **closed** automatically. The Shopify cutoff (23:59 UTC on 7 December) had passed, so the day was treated as finished. POS was ignored because no POS sales had arrived. | **Failed** |
| 3 | Check the cases for the store day. | No missing-data case while the day is still waiting for POS. If the POS data has not arrived by the time the day ends, one case is raised for the missing data. | Two cases were opened as soon as the day closed: "Incomplete Feed" (3 transactions expected, none received) and "Store day with no orders". | **Failed** |
| 4 | Load the ERP posting and the Shopify order and day total. | Accepted. The 7 December store day stays open. | Accepted. The 7 December store day was already closed. | **Failed** |
| 5 | Check the store day for 9753 on 8 December. | Handled on its own. Whether 7 December is complete neither opens nor holds back 8 December. | 8 December opened automatically at 15:50:02 UTC, when 7 December was closed. Its own status was unaffected by 7 December. | Passed |

### Defect and fix

**Defect.** The day-end check waited for POS only once POS sales or register activity had arrived. If the POS sent
nothing at all, the online cutoff alone ended the day, even though a POS control total showed sales were expected.

**Fix, made on 8 December 2026:**
- POS now counts as expected for a day as soon as anything from POS arrives for it, including only its control
  total. The day then waits for POS Day Close and cannot be closed by another source's cutoff.
- For a store whose POS cannot send Day Close, an administrator can now set a cutoff in Imports → Sources →
  "Stores whose POS does not send Day Close". That store's day ends at the cutoff, and anything still missing is
  then raised as an Incomplete Feed case. Each change is recorded in the activity log.
- Store days remain independent of each other.

**Second defect, found while retesting.** The store day screen and the automatic close used a second copy of the
day-end check, which the first fix had missed. It still closed the day on the Shopify cutoff. Both copies now use
the same rule.

Automated tests for the fix:
- `backend/apps/store_days/tests/test_functional_ft001.py` runs this whole scenario end to end;
- `backend/apps/store_days/tests/test_store_pos_cutoff.py` covers the day-end rules and the cutoff settings;
- `frontend/components/PosCutoffCard.test.tsx` covers the cutoff settings card.
- `e2e/scenarios/index.mjs` now includes **E2E-89**, which delivers control/ERP/online totals without uploading a POS file and checks the pending Day Close state and Store Day screen. `node --test e2e/lib/app.test.mjs e2e/lib/report.test.mjs e2e/scenarios/index.test.mjs` passed **14 tests**. The running-app replay has not yet run; the local service ports are inaccessible from this test session.

### Retest status

**Manual retest pending.** Docker access was unavailable during the attempted retest, so the local running app was
used. Before importing anything, the test date **5 December 2026** was assumed to be empty; that assumption was
wrong. The date already contained POS sales, a POS Day Close marker, Shopify data, and an existing POS control
declaration. The uploaded control record therefore tested a duplicate declaration against existing sales, not the
intended “control arrives, POS sales do not” flow. No POS sales file was uploaded during this attempt.

The POS source was temporarily enabled for the control upload and restored to **off** afterward. The extra $80.00
control declaration left the 5 December Store Day's POS Control Declared total at $160.00 against $80.00 calculated,
with an $80.00 variance. The totals were recalculated to version 5 and are not stale, but the variance remains. The
Store Day is Auditing, and the day must not be presented as a passed clean retest. Existing data was not deleted.

**Separate defect found.** Reconciliation previously compared each newly archived control manifest with all POS
transactions for that Store Day, while Store Day totals included both archived and processed manifests. A second
control declaration could therefore leave a totals mismatch without the matching reconciliation finding. The
reconciliation now aggregates archived and processed control manifests by Store, currency, and business date before
comparing them with the transaction scope. Regression coverage confirms one incomplete-feed finding and no duplicate
open case on rerun.

On 12 December, `E2E_WEB=http://localhost:3100 E2E_API=http://localhost:8001 node run.mjs E2E-89` stopped before scenario setup. Readiness returned: no approved Sales Audit rule release; oldest waiting job **294 minutes**; stalled queue; and no active worker. The runner reported **0 passed, 0 failed, 1 blocked**. It sent no feeds, uploaded no POS file, selected no Store/day, and changed no application data. This is a service-readiness blocker, not a scenario result.

On the subsequent 12 December review, `localhost:3001` and `localhost:8001` were not accepting connections, and Docker was unavailable in the session. The clean-data running-app replay remains unverified; no new live scenario was attempted and no application data was changed.

Later on 12 December, both local services were reachable again. Re-ran `node run.mjs E2E-89`; readiness preflight blocked the scenario because no approved Sales Audit rule release was loaded and one failed audit job needed review. Result: **0 passed, 0 failed, 1 blocked**. The runner stopped before choosing a Store/day, sending feeds, or uploading a POS file; no application data was changed. The clean-data replay remains pending until Finance/IT restores an approved rule release and reviews the failed job.

Separate synthetic desktop UI layer completed on 12 December: as Finance, opened an empty Store Day without a case or transaction fixture. It showed **Waiting for complete source controls**, **No data**, provisional rule checks, zero cases, and the missing source-close boundary. Import / Export showed no control records, Store Status History showed **Unaudited**, and Closure had no request or evidence-basis form. The 1440×1000 browser flow returned HTTP 200 with 0 errors and 0 overflow. API calls were intercepted; no control feed or POS file was sent. This verifies the user-visible FT-001/E2E-89 state, while the separate full business E2E remains correctly blocked before writes by its rules/job preflight. [Screens and route audit](../exports/ui-audit/e2e89-source-intake-ui-2026-12-12/). No new scenario ID or business record was added.

Automated coverage: `backend/apps/store_days/tests/test_functional_ft001.py` covers the missing POS/Day Close gate;
`backend/apps/ingest/tests/test_reconciliation_run_audit.py::test_additional_control_manifest_reconciles_the_full_store_day_scope`
covers repeated control declarations and idempotent case creation. These tests do not replace the pending clean-data
manual retest. Select a date verified empty for Store 9753 (including transactions, controls, Day Close, Shopify, and
Store Day totals), replay the full scenario once, and record the observed API/UI state before marking FT-001 passed.

---

## FT-002 to FT-012: Oracle ReSA scenarios

These scenarios follow Oracle Retail Sales Audit: the transaction types and audit steps in the ReSA 15.0.1 User
Guide (`documents/resa-1501-ug.pdf`) and the tender total definitions in the client's total setup workbook.

**How they were run:** as automated tests against an in-memory database, through the same RTLOG import that
Imports → Upload uses. They have **not** been replayed by hand in the running application.

**Base data:** store 9753, 6 December 2026: two cash sales ($40.00 and $50.00), one $10.00 cash return, a $80.00
cash declaration and Day Close. Each scenario changes only what it describes.

Test files, in `backend/apps/store_days/tests/`: `test_functional_ft002.py` (FT-002), `test_functional_ft003.py`
(FT-003) and `test_functional_resa_import.py` (FT-004 to FT-012).

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-002 | Sale 2 ($50.00 cash) is post-voided; the till declares $30.00. | The voided sale stays on file but counts nowhere: 2 transactions, net sales and cash $30.00, no audit of the voided sale. | First run: the voided sale still counted (3 transactions). After the fix: as expected. | Failed, then **Passed** |
| FT-003 | $15.00 paid out and $5.00 paid in; the till declares $70.00. | Cash $70.00, declared $70.00, over/short $0.00. Sales unchanged at $80.00. | First run: cash stayed $80.00, so a correct till showed $10.00 short. After the fix: as expected. | Failed, then **Passed** |
| FT-004 | A fourth transaction of type VOID (aborted at the till). | Recorded as till activity; sales and cash unchanged. | As expected. | Passed |
| FT-005 | An even exchange: one item back, one of the same value out. | Stored as one return and one sale; net sales and cash unchanged. | As expected. | Passed |
| FT-006 | The same POS file is delivered twice. | The second delivery creates nothing; totals unchanged. | As expected. | Passed |
| FT-007 | Transaction 2 is absent (numbers 1 and 3 arrive). | A "Missing Transaction Number" case. | As expected. | Passed |
| FT-008 | The back-dating limit is 0 days and the file is for an earlier date. | The transactions are not loaded. | As expected. | Passed |
| FT-009 | A $50.00 sale with only $45.00 tendered. | A "Transaction Out of Balance" case. | As expected. | Passed |
| FT-010 | A sale includes a Product code absent from synced Product data. | A "Product not found" case. | As expected. | Passed |
| FT-011 | A post void naming transaction 99, which does not exist. | A "Void Without Original Transaction" case; totals unchanged. | As expected. | Passed |
| FT-012 | The till declares $70.00 against $80.00 of net cash. | Cash over/short $10.00. The sign is calculated less declared, so positive means short. | As expected. | Passed |

### FT-002 fix: post voids

**Defect.** A post void was only checked for naming a transaction on file. The original stayed in totals, summaries,
reconciliation and exports.

**Fix, made on 8 December 2026.** One rule in `backend/apps/transactions/scope.py` now decides which transactions
count. It leaves out duplicate copies, deleted transactions and post-voided originals (same store, business date,
register and transaction number). It is applied wherever totals, summaries, matching and exports read transactions.
The voided sale remains visible in transaction search.

### FT-003 fix: paid ins and paid outs

**Defect.** Paid ins and paid outs were recorded as till activity but never reached the tender totals.

**Fix, made on 8 December 2026.** Tender totals such as CASH now include them, as the workbook definitions do
(only loans and pulls are left out). Sales totals are unaffected. A movement with no tender record counts as cash.

### Changed expected figures

The workbook fixture for store 9751 on 17 November contains a post void of a $9.00 sale ($1.00 of it tax), a $2.00
paid in and a $1.00 paid out. Its recorded checkpoints assumed neither fix, so they were updated: CASHTOTAL 31 → 23,
CASHTOTALO 5 → −3, SLSCLBSI 19 → 11, SLSTAXACC 2 → 1. See `fixtures/rtlog/README.md`.

The two "clean day" fixtures for stores 9754 (20 November) and 9755 (21 November) declared net cash sales only,
ignoring the $2.00 paid in and $1.00 paid out in the same files. Their cash declarations were raised by $1.00
($25.00 → $26.00 and $16.50 → $17.50) so that the days still audit clean.

### Still open

- A sale that was **already exported** and is then post-voided gets no reversal record in the export files.
  The audit now raises a case for it (FT-013); the reversal is made by hand in the receiving system.
- Store day totals calculated before these fixes are not recalculated until the day is totaled again.
- A paid in or paid out loaded before 8 December 2026 counts as cash, because its tender was not kept.
- The Cash Office check now takes paid ins and paid outs from the POS records, as ReSA does. Where the POS sent none for a register or cashier, the paid out typed on the declaration is still used.

## FT-013: Post void of a sale already exported

| | |
|---|---|
| Scenario | A day is loaded and its $50.00 sale is exported. The post void of that sale arrives in a later file. |
| Expected | The audit raises a case so the sale can be reversed in the receiving system. |
| Actual before the fix | The sale dropped out of Sales Audit and nothing reported that a copy had already been sent. |
| Actual after the fix | A "Post Void After Export" case for $50.00. A post void received before any export raises nothing. |
| Closing the case | Finance waives validation with a rationale, after the reversal is made in the receiving system. |
| Automated test | `backend/apps/store_days/tests/test_functional_ft013.py` |

Run as an automated test only, with the export record created by the test; not replayed by hand in the app.
Auto-investigation is disabled for this test because it verifies the export control, not an external model run.
Like other audit errors with no configured export impact, an open case holds that store day's further exports.

## FT-014 to FT-016: POS register activity

Same base day as FT-002 to FT-012 (store 9753, 6 December 2026). Automated only, not replayed by hand.
Test file: `backend/apps/store_days/tests/test_functional_resa_register.py`.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-014 | A $5.00 paid out arrives with no reason code; the till declares $75.00. | A "Missing Paid-In/Out Reason" case is opened. | As expected. | Passed |
| FT-015 | The same paid out arrives with reason MISC. | No missing-reason case. | As expected. | Passed |
| FT-016 | A $20.00 pull, or a $20.00 loan, is sent; the till declares $80.00. | The event is stored; CASH stays $80.00, cash over/short $0.00, sales unchanged. | As expected. | Passed |

## FT-017 to FT-026: Oracle ReSA audit and tender scenarios

Same base day as FT-002 to FT-012. Automated only, not replayed by hand.
Test file: `backend/apps/store_days/tests/test_functional_resa_audit.py`. Each result matched the expected one.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-017 | Clean day raises no error | No audit error is raised. | As expected. | Passed |
| FT-018 | Sale 2 arrives with no tender record | A tender-missing error is raised (TENDER_MISSING). | As expected. | Passed |
| FT-019 | A sale item is sent with a return sign | A MISSING_REFUND error is raised; no other error. | As expected. | Passed |
| FT-020 | Sale 2 ($50.00) is paid by card | CASH $30.00, POS Net $80.00. | As expected. | Passed |
| FT-021 | A day with only a till total and Day Close | Zero transactions, CASH $0.00, no error. | As expected. | Passed |
| FT-022 | A day with only the $10.00 return | POS Net and CASH are -$10.00. | As expected. | Passed |
| FT-023 | A file whose sale has no item records | The file is refused (422) and nothing is stored. | As expected. | Passed |
| FT-024 | Sale 2 is split $20.00 cash and $30.00 card | CASH $50.00, POS Net $80.00, over/short $0.00 against a $50.00 till. | As expected. | Passed |
| FT-025 | The $10.00 return is paid back on card | POS Net $80.00, CASH $90.00. | As expected. | Passed |
| FT-026 | A second, fuller file arrives later for the same day | Only the 2 new transactions are added; 3 in total. | As expected. | Passed |

### 12 December: FT-018 desktop agent and resolution lifecycle

Replayed the existing `tender_missing-pos-receipt-has-no-tender-rows` fixture; this is a deeper UI check of FT-018, not a new scenario. The receipt links to a transaction ID and shows that no tender rows arrived. The agent leaves both possible causes inconclusive and says not to infer a tender from the sale total. The case now requires POS journal, transaction detail, and tender/payment evidence: it shows 67% completeness, the POS journal as available, and the absent payment record as unavailable. No manual evidence-request action is offered; the case remains unverified until the matching source data is synchronized.

The desktop correction lifecycle was also replayed with a Finance-reviewed, evidence-backed correction rationale: proposal, independent approval, blocked premature closure, transaction re-audit, Finance Store Day reopen with rationale, re-total, and Finance recheck. The final case and investigation statuses both show Resolved/Closed. The scenario uses synthetic API state; it does not claim that the source fixture itself contains the separate payment evidence cited by the auditor.

Passed — focused desktop Playwright replay of Cases, Transaction, Corrections, and Store Day at 1440×1000; HTTP 200, 0 browser errors, 0 horizontal overflow. Ontology workflow tests: 25 passed. Screenshots: [agent findings and evidence gap](../exports/ui-audit/missing-tender-lifecycle-2026-12-12/screens/missing-tender-agent-findings_desktop.png) · [correction impact preview](../exports/ui-audit/missing-tender-lifecycle-2026-12-12/screens/missing-tender-balance-preview_desktop.png) · [resolved case](../exports/ui-audit/missing-tender-lifecycle-2026-12-12/screens/missing-tender-lifecycle_closed-case_desktop.png) · [route audit](../exports/ui-audit/missing-tender-lifecycle-2026-12-12/route-audit.json).

FT-019 records what the system does today for a sale item sent with a return sign; confirm with the client that
MISSING_REFUND is the error ReSA would raise.

## FT-027 to FT-035: Oracle ReSA scenarios with reference data

Base data: store 9753 with register 001, cashier C1 and items SHIRT and COAT loaded as references; one $100.00
sale of a shirt, 5.25% tax, paid in cash. Each scenario sends one file that breaks one rule. Automated only, not
replayed by hand. Test file: `backend/apps/store_days/tests/test_functional_resa_reference.py`.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-027 | Base day with Store, Register, Cashier and Item references loaded | No error. | As expected. | Passed |
| FT-028 | Sales arrive for store 9999, which is not in the Store reference | STORE_NOT_FOUND. | As expected. | Passed |
| FT-029 | A sale on register 002, which is not in the Register reference | REGISTER_NOT_FOUND. | As expected. | Passed |
| FT-030 | A sale by cashier C9, who is not in the Cashier reference | CASHIER_NOT_FOUND. | As expected. | Passed |
| FT-031 | $20.00 tax on a $100.00 item at 5.25% | TAX_MISMATCH. | As expected. | Passed |
| FT-032 | $3.00 tax on a $100.00 item at 5.25% | TAX_MISMATCH. | As expected. | Passed |
| FT-033 | Unknown Product with all other Store, Register, and Cashier references valid | SKU_NOT_FOUND. This repeats the FT-010 business condition in the separate reference-rule matrix; it is a regression assertion, not a second unique scenario. | As expected. | Passed — duplicate business condition; retained as reference-matrix coverage |
| FT-034 | A $8.00 manual discount with no discount type or promotion | DISC_REASON_REQ. | As expected. | Passed |
| FT-035 | The same discount with a type and promotion | No error. | As expected. | Passed |

All nine matched. Not yet covered: discount larger than the item price or the sale, and tender rules (unknown
tender, reference required, over limit), which also need approved rules or tender references.

**Duplicate-condition tracking:** FT-010 and FT-033 both test initial `SKU_NOT_FOUND` detection; E2E-04 is its
browser-level presentation check. Count these as one business condition across different test layers, not three
distinct audit scenarios. FT-037 tests export gating after that finding, while FT-049 tests the separate ERP-sync,
revalidation and Finance-close lifecycle.

## FT-036 to FT-042: ReSA export and balancing behaviour

ReSA exports only audited store days, once, and balances at the level set in system options. Same base day as
FT-002 to FT-012. Automated only, not replayed by hand. Test files in `backend/apps/store_days/tests/`:
`test_functional_resa_export.py` (FT-036 to FT-040) and `test_functional_resa_balancing.py` (FT-041, FT-042).

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-036 | A clean audited day is exported to RMS (item totals) | One record per item and sale/return: SHIRT sold 1 ($20.00), TEE sold 2 ($20.00), JACKET sold 1 ($50.00), TEE returned 1 ($10.00). | As expected. | Passed |
| FT-037 | The day has an unresolved error (unknown item) | Nothing is exported. | As expected. | Passed |
| FT-038 | The day was already delivered | Nothing is exported a second time. | As expected. | Passed |
| FT-039 | The $50.00 sale was post-voided | The export has no JACKET sale; the other items are unchanged. | As expected. | Passed |
| FT-040 | A late sale arrives for an audited day | The day shows Re-Totalling/Auditing Required and nothing is exported. After Finance reopens, re-totals and closes it again, the late sale is exported (JACKET sold 2, $100.00). | As expected. | Passed |
| FT-041 | Two registers; 001 declares $30.00 (right), 002 declares $45.00 of $50.00; Store balancing level | Store over/short is $5.00 short; CASH $80.00. | As expected. | Passed |
| FT-042 | Register 001 is $5.00 over and 002 is $5.00 short; Store balancing level | Store over/short is $0.00: the store level nets the registers. | As expected. | Passed |

### Fixed: Register-level Over/Short (OVRSHT_B)

With the balancing level set to Register, the seeded OVRSHT_B returned 100.00 for register 002 and 60.00 for
register 001 in the FT-041 data. The workbook formula adds every tender total with no declared side, and it lists
both CASH and the CASHTOTAL aggregate that repeats it, so each register's sales were counted twice.

**Fix, 9 December 2026.** At Register or Cashier level OVRSHT_B is now what the register accounts for minus what it
declared, tender by tender, counting each tender once. FT-041 gives 0.00 for register 001 and 5.00 (short) for
register 002; FT-042 gives -5.00 and 5.00. The workbook catalog itself is unchanged.

## FT-043 to FT-047: Missing transactions and returns

Same base day as FT-002 to FT-012. Automated only. Test file:
`backend/apps/store_days/tests/test_functional_resa_lifecycle.py`.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-043 | The missing transaction (number 2) arrives in a later file | The register gap closes. ReSA clears the error on re-audit. | The case stays open for fresh-source validation. Its page now shows whether the current sequence still has gaps, is indeterminate because source records are missing/sparse, or has no gaps across checkable sequences. | Passed, differs from ReSA |
| FT-044 | A stored transaction is sent again with different items | The stored sale is not changed; the changed copy is held for review. | As expected: 1 copy quarantined, nothing created, the original items unchanged. | Passed |
| FT-045 | A return names its original sale (transaction 1) | The return is linked to the sale; no error. | As expected. | Passed |
| FT-046 | A return names transaction 99, which is not on file | A 'Return sale link unresolved' case. | As expected. | Passed |
| FT-047 | A return takes back 3 tees against a sale of 2 | A 'Return Exceeds Original Sale' case. | As expected. | Passed |

### FT-043 control decision: preserve reviewer validation and show current sequence state

The case is not auto-closed when a later POS file fills the gap. It remains open until a reviewer validates it
against a fresh POS transaction, preserving the established human control. The Case page now reads the current
Store Day sequence summary: active gaps block validation; dismissed gaps require a Finance waiver; no or sparse
numbered records are reported as indeterminate; only checkable, gap-free sequences prompt review of the late
transaction and revalidation. The current-sequence summary is read-only and can be refreshed. Backend, component,
and Case Detail interaction tests cover these states. The desktop replay verified the no-source state; the live
POS arrival/validation lifecycle remains automated-only and has not been replayed against live data.

## FT-048: A historical total has only one comparison source

This is a Totals Review display case, separate from missing POS transactions or missing total definitions. The existing audit-trail tests already cover both sources unavailable; FT-048 adds the two distinct one-source states so they are not repeatedly retested as the same missing-source scenario.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-048 | Open a historical total revision where either its calculated or declared source is unavailable | The unavailable side is labeled Missing; the available amount remains visible; the variance identifies which comparison source is unavailable. | Both one-source states retain the available $100.00 value and show the correct unavailable-source label in component tests and the desktop replay. | Passed — 2 component-test variants + desktop UI replay |

Verification: `frontend/components/totals/TotalHistory.test.tsx`, test “shows a missing calculated/declared source without hiding the available amount.” The component test stubs the API response; it does not establish live-service behavior.

## FT-049: A missing Product is added by ERP sync after POS sale

This is the post-detection ERP setup lifecycle, not another initial unknown-Product detection test (FT-010; FT-033 is the same detection condition in the reference-rule matrix).

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-049 | POS sends a sale for a Product absent from the applied reference data; an ERP batch creates the Product with an effective date after the sale, then a corrected ERP batch gives it sale-date validity. | Initial audit raises Product-not-found. Product setup remains invalid while sale-date effectiveness is missing. After the corrected sync, transaction re-audit clears the error; Finance must reopen the Store Day, re-total it from transaction data, and review the fresh Product check before the case closes. POS transaction data remains unchanged. | The reviewed batch preview/apply path created and updated the Product; the first sale-date check remained invalid; the second recheck cleared `SKU_NOT_FOUND`; production re-total calculated POS Net at $100.00; corrected-detail review closed the case only with a total created after the Product update. | Passed — focused lifecycle test |

**12 December UI replay:** the same business path now passes as a desktop user journey with all APIs intercepted by synthetic fixtures. Finance's premature close was blocked without losing its rationale. The Finance user opened the case-linked Product batch, reviewed and applied the ERP sync, opened the saved batch result, returned to the case, refreshed transaction audit, reopened and re-totaled the Store Day as a second Finance user, then completed the fresh Finance recheck. The case closed only after one linked transaction passed Product validation and the totals were current. The harness also rejects direct Foundation writes and verifies the preview token, run ID, uploaded Product/effective date, and transaction/case/store/date context. HTTP 200, 0 browser errors, 0 horizontal overflow. This adds user-flow evidence to FT-049; it is not another business scenario. [Case recheck evidence](../exports/ui-audit/product-setup-full-ui-lifecycle-2026-12-12/screens/case-closure-recheck-evidence-desktop.png) · [ERP batch result](../exports/ui-audit/product-setup-full-ui-lifecycle-2026-12-12/screens/product-erp-batch-applied_desktop.png) · [process detail](../exports/ui-audit/product-setup-full-ui-lifecycle-2026-12-12/screens/product-erp-batch-process-detail_desktop.png) · [route audit](../exports/ui-audit/product-setup-full-ui-lifecycle-2026-12-12/route-audit.json). The first two replay attempts intentionally failed closed on no Product code and unverified/mismatched source code; the successful replay used the existing explicit verified-source fixture and preserved the mismatch guard.

**12 December UI replay — receipt-supported replacement Product branch:** the linked receipt identifies `SKU-REPLACEMENT-17` while the transaction carries a different Product code. The Sales Auditor reviewed the evidence and proposed a governed line correction; a different Finance user approved it. Finance could not close before the Store Day was recalculated. After transaction re-audit and Store Day re-total, Finance completed the fresh case recheck and the case closed. The evidence table keeps `POS-RECEIPT-LINE-17` visible and links it to the source transaction. HTTP 200, 0 browser errors, 0 horizontal overflow. All APIs were intercepted with synthetic fixtures; no live transaction, Foundation data, or ERP was changed. This covers the business-approved correction remedy within FT-049 and does not add a duplicate scenario ID. [Receipt and recheck evidence](../exports/ui-audit/product-correction-full-ui-lifecycle-2026-12-12/screens/case-closure-recheck-evidence-desktop.png) · [Correction preview](../exports/ui-audit/product-correction-full-ui-lifecycle-2026-12-12/screens/product-correction-impact-preview_desktop.png) · [Final case](../exports/ui-audit/product-correction-full-ui-lifecycle-2026-12-12/screens/cases_bfd63080-1277-46be-82b8-da9c7cba8cec_desktop.png) · [Route audit](../exports/ui-audit/product-correction-full-ui-lifecycle-2026-12-12/route-audit.json).

Verification: `backend/apps/ingest/tests/test_pos_error_correction_lifecycle.py::test_product_created_after_missing_item_detection_requires_new_totals_before_case_closes`. This is in-process route/service coverage using the real ERP batch and Store Day re-total logic; it is not a browser E2E or live ERP integration test.

## FT-050: Product sync schedules the right Store Day follow-up

This checks the automation handoff after an ERP Product correction, distinct from the Product validity and case-close assertions in FT-049.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-050 | Sync a Product used by transactions on both an Open and a Closed Store Day; then simulate audit-queue failure on a later Product correction. | The Open day receives a settle job; the Closed day remains closed and receives an audit-only job. If scheduling fails after the ERP batch commits, the response must say the sync succeeded but affected days need manual review; Product data must not be rolled back or appear safe to retry. | Both affected totals became stale; the Open day received one settle job, the Closed day one audit job, and each stayed in its original state. On simulated queue failure, the Product update remained committed and the response reported manual Store Day follow-up. | Passed — Foundation endpoint lifecycle test |

Verification: `backend/apps/controls/foundation/tests/test_erp_sync_batch.py::test_product_and_store_rows_apply_as_one_reviewed_erp_batch_and_invalidate_days`. This tests the local queue handoff and failure response, not worker execution or live ERP delivery.

**12 December desktop UI review:** renamed the broad `Partner & inventory mappings` tab to `Source mappings` to make the Foundation navigation shorter and describe its purpose in system-neutral language. Opened the empty Source mappings view and ERP batch upload form as the local Administrator. The view offered no direct Add/Edit/Save action; the upload form did not offer Apply before a file was uploaded and previewed. Both screens loaded without browser errors, and the interaction sent no non-GET requests. [Source mappings](../exports/ui-audit/foundation-source-mappings-current-2026-12-12/screens/source-mappings_desktop.png) · [ERP batch upload](../exports/ui-audit/foundation-source-mappings-current-2026-12-12/screens/source-mappings-upload_desktop.png). No new business scenario was added.

## FT-051: Agent review summary is unavailable

This is an agent-observability failure state. It is separate from case findings and recommendation logic: a failed summary lookup must not look like a complete review pack.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-051 | Open a case when the agent review-summary endpoint fails, then retry after it becomes available. | The case shows a concise unavailable state and an explicit retry; after recovery, the decision authority summary appears. | The failed lookup shows “Agent review summary unavailable.” Retry reloads the pack and displays the Finance approval decision. | Passed — component interaction test + Finance desktop replay |

Verification: `frontend/components/cases/CaseReviewPack.test.tsx::shows a failed summary request and lets the user retry it`. The Finance desktop replay held all initial case-pack requests at 503 until the user clicked Retry, then returned the review pack. The user saw the explicit unavailable state first and recovered to “Finance approval required,” with the reason “Evidence is incomplete”; the route returned HTTP 200 with **0 browser errors and 0 overflow** after excluding the expected synthetic 503 responses from browser-error reporting. Synthetic API fixture only; no case decision or provider call occurred. [Recovered review pack](../exports/ui-audit/case-review-pack-retry-finance-current-2026-12-12/screens/case-review-pack-retry_desktop.png) · [route audit](../exports/ui-audit/case-review-pack-retry-finance-current-2026-12-12/route-audit.json).

## FT-052: Case summary changes with the selected case

This is a case-boundary data-isolation check, not an investigation result scenario.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-052 | Open a second case while its agent review summary is still loading. | The prior case's decision summary is removed immediately and is never shown as the new case's result. | The earlier “Handled automatically” summary disappears while the second case request is pending. | Passed — component interaction test |

Verification: `frontend/components/cases/CaseReviewPack.test.tsx::does not show the prior case summary while another case is loading`. This tests the client state boundary; live route transitions remain unverified.

## FT-053: Investigation trace shows evidence lookups and rejected citations

This is the user-facing agent trace for one investigation that succeeds partially: a Product lookup returns no match, a transaction-detail lookup fails, a separate reference lookup returns one record, and the result includes a citation ID not returned by any lookup. It is distinct from the review-summary fetch failure (FT-051) and from source-rule outcome testing.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-053 | Open the recorded investigation run in Agent Activity. | Each lookup shows its tool, scope, outcome and result count; failed lookups are explicit; evidence IDs and rejected citations remain distinguishable. | Product returned 0; transaction-detail failure showed no result; reference lookup showed 1; `SOURCE-1` remained cited and `GHOST-9` was explicitly rejected as unreturned. | Passed — component test + desktop UI replay |

Verification: `frontend/components/audit/AgentActivity.test.tsx::shows each investigation lookup, its filters, outcome, and rejected citation IDs`. A Finance desktop replay showed `SOURCE-1` only under Evidence IDs and `GHOST-9` under Rejected citations, with the exact statement that it was not returned by recorded lookups and that related claims remain inconclusive. Product lookup showed zero records; transaction-detail lookup showed failure/no result; the separate reference lookup showed one record. The route returned HTTP 200 with **0 browser errors and 0 overflow**. The component suite stubs the saved event; the Playwright replay also used synthetic API data, so neither claims live trace production. This extends FT-053's rendered workflow evidence and adds no scenario. [Agent trace](../exports/ui-audit/agent-rejected-citation-finance-current-2026-12-12/screens/agent-activity-rejected-citation_desktop.png) · [route audit](../exports/ui-audit/agent-rejected-citation-finance-current-2026-12-12/route-audit.json).



## FT-054: Agent provider rate-limit failures are distinguishable in observability

This is an operator-facing agent reliability scenario. It uses the safe classified failure code already recorded with a run; it does not expose raw provider errors or imply that failed runs produced findings.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-054 | Record a failed run whose SDK terminal state is `api_error` and whose safe failure code is `provider_rate_limit`; open Agent Observability. | Aggregate failure reason identifies provider rate limiting instead of grouping the run under generic API error. The table presents a readable cause, while per-run traces remain available for diagnosis. | The API grouped the run as `provider_rate_limit`; the UI displayed “Provider rate limit.” The regression failed before the implementation because the API returned `api_error`. | Passed — API/component tests + desktop UI replay |

Verification: `backend/apps/agents/tests/test_observability.py::test_failure_summary_groups_provider_api_errors_by_safe_failure_code` and `frontend/components/agents/AgentsHub.test.tsx::labels aggregate provider failures by the safe cause instead of the SDK API error`. Live app data showed a 14-day sample with 562 runs and 429 failures; the old aggregate grouped 268 as `api_error`. This is a local demonstration dataset, not a production reliability measure. The running service on port 3001 was not restarted, so its read-only endpoint still reflects the old grouping until the API is redeployed/restarted.

**12 December desktop replay:** As Finance, opened Agents → Observability with synthetic API responses. The page showed 4 runs and 2 failures, separated one provider rate-limit failure from one turn-limit failure, and recommended that IT Admin check provider quota, rate limits, and service health before retrying. Run counts agreed across the daily, agent, model, tool, and failure-reason tables. The route returned HTTP 200 with **0 browser errors and 0 overflow**. This rendered replay does not replace the note above about the unrestarted local API. [Rate-limit guidance](../exports/ui-audit/agent-rate-limit-guidance-finance-current-2026-12-12/screens/agent-provider-rate-limit-guidance_desktop.png) · [route audit](../exports/ui-audit/agent-rate-limit-guidance-finance-current-2026-12-12/route-audit.json).


## FT-055: Non-sale transaction details use neutral transaction terminology

This checks that a non-sale transaction type is not presented as a sale. The desktop replay used a synthetic API fixture and also verified the source-detail gap and related Store Day context; no application data was changed.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-055 | Open a non-sale transaction with no item, tax, discount, or tender detail. | The system transaction ID is the page title; its type appears under the neutral **Transaction** heading; absent detail stays explicit and no Sale/payment classification is implied. | A 1440×1000 desktop replay showed transaction ID `e71bdd99-161e-47c6-9a37-bdc8bbcaf533` as the title, type **Order** under Transaction, and “No item, tax, discount, or tender rows were received.” The source-reported transaction number remained “Not provided.” The available desktop fixture was a non-sale Shopify Order rather than an ERP Posting, so this verifies the shared non-sale UI path and the component test continues to cover the ERP Posting-specific type. | Passed — component test + desktop UI replay |

Verification: `frontend/app/transactions/[id]/page.test.tsx::labels a non-sale posting under Transaction rather than Sale and payment` and the desktop route audit passed with HTTP 200, 0 browser errors, and 0 overflow. A refreshed fixture preserves Quantity as missing for the empty-detail Order; the expanded “Fields unavailable” list names Quantity instead of showing a fabricated zero. [Screenshot](../exports/ui-audit/core-sales-audit-routes-2026-12-12/transactions_e71bdd99-161e-47c6-9a37-bdc8bbcaf533_desktop.png) · [route audit](../exports/ui-audit/core-sales-audit-routes-2026-12-12/route-audit.json). Synthetic API data; no transaction or source record was changed.


## FT-056: Total history identifies an unrecorded definition revision

This checks traceability in the Total audit trail. A missing revision reference must not imply that the whole definition is unavailable.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-056 | Open Total audit trail rows whose stored `definition_revision` is null. | The version column says the definition revision was not recorded; values and re-total history remain visible. | A 1440×1000 desktop replay showed “Definition revision not recorded,” retained calculated/declared values, prior amount, Finance actor, timestamp, and reason, and did not show “Definition unavailable.” | Passed — component test + desktop UI replay |

Verification: `frontend/components/totals/TotalHistory.test.tsx::says when a total has no recorded definition revision` and the desktop route audit passed with HTTP 200, 0 browser errors, and 0 overflow. [Screenshot](../exports/ui-audit/ft-056-null-total-revision-current-2026-12-12/screens/totals_desktop.png) · [route audit](../exports/ui-audit/ft-056-null-total-revision-current-2026-12-12/route-audit.json). Synthetic total-history response; no persisted totals were changed.

## FT-057: Waiting audit jobs with no active worker are reported accurately

This is an operator-facing audit pipeline scenario. A queue can be stalled because no worker is active even when no job has entered the running state; the worker health check must not show `OK` in that condition.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-057 | Leave a pending audit job with zero active workers, then inspect System Health and Audit Jobs. | Worker health warns that waiting jobs have no active worker; the Audit Jobs panel explains the missing worker in plain language. | Diagnostics reports `1 waiting job(s) have no active audit worker`; the panel shows 1 waiting, 0 running, 0 workers, and 300 minutes oldest wait. Both health rows link to the panel. | Passed — backend, component, and desktop UI replay |

Verification: `backend/apps/jobs/tests/test_pipeline_health.py::test_waiting_jobs_without_any_worker_make_the_worker_check_warn` and `frontend/components/diagnostics/AuditJobsPanel.test.tsx::explains when jobs are waiting without an active worker` pass. The 1440×1000 synthetic desktop replay returned HTTP 200, 0 browser errors, and 0 overflow; its fixture keeps approved rules healthy so the worker failure is isolated. [Screenshot](../exports/ui-audit/ft057-no-worker-desktop-2026-12-12/screens/diagnostics_health_desktop.png) · [route audit](../exports/ui-audit/ft057-no-worker-desktop-2026-12-12/route-audit.json). A separate regression replay of the missing approved-rules state also passed after its IT recovery link was aligned to the current policy status page. No audit job, worker, rule release, or business data was changed; this does not verify a live worker deployment.

## FT-058: Keep the Total audit trail focused on its table

The table already shows prior values, version, actor, and recorded reason. The page subtitle repeated those same fields in a long sentence.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-058 | Open Total audit trail with recorded re-total provenance and a missing-source comparison. | The title leads directly into the filters and data table; each row shows available values and provenance without repeating the column description above the table. When the current calculated source is unavailable, the trail does not report a numeric change from its stored placeholder amount; any known prior amount remains visible. | A 1440×1000 Finance replay showed Calculated as Missing, Declared $100.00, Calculated source unavailable, current version, prior $90.00, **Current amount unavailable** instead of a $10.00 change, Finance actor, timestamp, and re-total reason. | Passed — component, backend, and desktop UI replay |

Verification: `frontend/components/totals/TotalHistory.test.tsx` — **15 passed**, including the missing-calculated vs missing-declared distinction and re-total provenance; backend history test — **2 passed**, verifying unavailable calculated sources do not produce a delta while a missing declared source still allows one. The separate FT-048 one-source Finance replay exposed cramped Variance labels, so the table gives that column 18% width and adjusts Version to 17% and Change to 15%. The updated FT-058 desktop replay returned HTTP 200, 0 browser errors, and 0 overflow; the prior amount and complete re-total provenance remain visible without a false delta. [FT-058 provenance and missing source](../exports/ui-audit/total-history-missing-source-review-2026-12-13/screens/total-audit-trail-provenance-with-missing-source_desktop.png) · [route audit](../exports/ui-audit/total-history-missing-source-review-2026-12-13/route-audit.json). Workbook totals coverage is documented separately in the Totals workbook coverage audit above; this screen check does not repeat that catalog verification.

## FT-059: Closed-day reconciliation action has concise guidance

This is a copy/UI regression on the existing Store Day reconciliation flow, not a new business case.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-059 | Open a closed Store Day and inspect its source-reconciliation action. | The tooltip says what the action does and confirms it does not change close status; it omits unrelated Finance ledger/export explanation. The action still runs, recovers from a temporary error, and leaves operational close unchanged. | Tooltip shortened to “Checks source matches after close and creates cases. Does not change close status.” Existing click/retry/close-state assertions pass. | Passed — Store Day detail interaction suite |

Verification: `frontend/app/store-days/[storeId]/[date]/page.test.tsx` — **75 passed**, TypeScript passed.

### 12 December: Transaction list shows currency beside each amount

Review of the existing mixed-currency desktop queue found that rows displayed formatted amounts without their ISO currency codes. Added the code beneath each list amount and to the Transaction detail amount label, so individual figures retain currency context; the aggregate still requires a single selected currency. The transaction list suite passed **22 tests** and the transaction detail suite passed **68**, both with TypeScript. This is a display-quality regression on the existing transaction flow, not a new sales-audit business scenario. A later populated CAD desktop replay confirmed the amounts and currency codes remain readable at 1440×1000; see the 12 December populated mixed-currency queue entry below.

### 12 December: Transaction list empty state

The current desktop empty state keeps the transaction filters available, removes misleading zero-count cards, and offers one direct path to Imports. The existing interaction test verifies the empty result and Imports link; a 1440×1000 Playwright replay of `/transactions` returned HTTP 200 with no browser errors or horizontal overflow. [Screenshot](../exports/ui-audit/transactions-empty-state-current-2026-12-12/screens/transactions_desktop.png) · [route audit](../exports/ui-audit/transactions-empty-state-current-2026-12-12/route-audit.json). Synthetic empty result only; no transaction data was changed. No new business scenario added.

### 12 December: Case queue currency context

The populated Cases queue also showed exception and exposure values without ISO currency codes. Added the case currency below both amounts, including a concise fallback for unknown currency that does not repeat the warning; the existing case-queue page suite covers both CAD and unknown currency. `npm test -- --run app/cases/page.test.tsx` passed **11 tests**, including TypeScript. This extends currency clarity across core audit worklists without adding a business scenario. A later populated CAD desktop replay confirmed currency labels, amount alignment, and long Store ID truncation at 1440×1000; see the 12 December populated mixed-currency queue entry below.

### 12 December: Case next step reflects agent and source status

The queue labeled an incomplete-evidence case **Complete evidence**, even though manual evidence entry/request actions were removed and the agent was still investigating or awaiting source synchronization. Queue rows now say **Investigation in progress** or **Await source data** for those states; the existing case queue suite verifies both and confirms the stale **Complete evidence** action is absent. `npm test -- --run app/cases/page.test.tsx` passed **11 tests**, including TypeScript. This updates the existing queue-state flow rather than adding a scenario.

### 12 December: Action Center currency context

The Action Center queue also showed monetary values without ISO currency codes. Its Amount and Exposure columns now show the row currency; grouped amounts, proposed-case amounts, and the selected-exposure summary retain currency context as well. `npm test -- --run app/actions/page.test.tsx` passed **30 tests**, including TypeScript; the design-system and Prettier checks passed. No business scenario was added.

### 12 December: Full frontend regression after core audit UI updates

Ran `npm test` after the agent trace and currency-context updates across Transactions, Cases, and the Action Center, plus the case queue source-wait labels. TypeScript passed and all **1,326 tests across 106 files** passed. Vitest emitted existing jsdom “Not implemented: navigation to another Document” notices in navigation-related tests; they did not fail the suite.

### 12 December: Agent, authorization, and scenario-ledger checkpoint

Re-ran the autonomous-agent and specialist backend tests together with role assignment and access policy tests: **526 passed, 1 skipped**. The full frontend regression above remains green. `scripts/check_sales_audit_scenario_ledger.py` confirms **50 unique business scenario IDs** and **165 valid local evidence references**; its shared-link list is informational and does not represent repeated scenario execution. No scenario was added in this checkpoint.

The in-app browser bridge was unavailable, but the local Playwright desktop audit ran against a fresh frontend on port 3100 with all API responses intercepted by synthetic fixtures. The first pass exposed a missing `/api/diagnostics/audit-jobs` response in the route harness; after adding a contract-shaped empty-queue response, all **50 desktop routes** returned HTTP 200 with **0 browser errors and 0 horizontal overflow**. The same current bundle then passed the targeted FT-055 and FT-056 desktop replays above. [Full 50-route desktop audit](../exports/ui-audit/current-worktree-desktop-50-routes-2026-12-12/route-audit.json). No shared app data was modified. **FT-001 still needs its clean-data running-application E2E replay**; the route-mocked UI checks do not substitute for that backend lifecycle.

### 12 December: Case findings visual hierarchy

Flattened the always-visible Investigation findings section inside the recommendation card. Findings now use a simple divider instead of a second bordered card, reducing nested-card weight while keeping every result, rationale, and cited-record link on the page. The Case Detail suite passed **285 tests** and the design-system check passed. A current 1440×1000 Product case replay showed all five findings, rationales, and cited-record links inline without a disclosure control; the route returned HTTP 200 with 0 browser errors and 0 horizontal overflow. [Screenshot](../exports/ui-audit/case-findings-flattened-current-2026-12-12/screens/cases_bfd63080-1277-46be-82b8-da9c7cba8cec_desktop.png) · [route audit](../exports/ui-audit/case-findings-flattened-current-2026-12-12/route-audit.json). No case scenario was added.

## FT-060: Unknown evidence lookup status is not shown as completed

The observability API marks unrecognized lookup outcomes as `unknown`. Previously, Agent Activity presented every status other than failure or skipped as **Completed**, which could overstate what an agent verified.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-060 | Open an investigation trace with a recorded result count but an unknown lookup status. | The lookup is labeled **Status not recorded**, uses a warning style, and the trace says the checks cannot be fully verified; it is never labeled Completed. | The status stays explicitly unknown and the saved-run completeness warning identifies missing lookup status. | Passed — Agent Activity interaction test |

Verification: `frontend/components/audit/AgentActivity.test.tsx::does not label a lookup with an unknown recorded status as completed` passed. The focused suite passed **14 tests**; TypeScript, design-system, Prettier, and `git diff --check` passed. A Finance desktop replay now also shows **Status not recorded · 1 record**, the reviewer-verification warning, and the run under Needs attention; route result HTTP 200, no browser errors or overflow. The full frontend run passed **1,327 tests across 106 files** at the time of the original fix. The replay uses synthetic API data; no agent provider or business record was changed. This extends FT-060's user-flow evidence and does not add a business scenario. [Unknown lookup status](../exports/ui-audit/agent-unknown-lookup-status-finance-current-2026-12-12/screens/agent-activity-unknown-lookup-status_desktop.png) · [route audit](../exports/ui-audit/agent-unknown-lookup-status-finance-current-2026-12-12/route-audit.json).

### 12 December: Health check links an unloaded rule release to its owner view

When no approved audit rule release is loaded, the System Health row now offers **View approved rules**, opening Sales Audit controls, which displays the current release state and points rule authoring/publishing to Ontology Studio. The link is absent when the release check is healthy. The System Health component suite passed **7 tests**, including both blocked and healthy release states; TypeScript, Prettier, and `git diff --check` passed. Fresh 1440×1000 desktop replays showed all 16 healthy checks and the 3-of-16 readiness blockers; the blocked-state replay followed the link to the owner notice. Both full runs passed **50 desktop routes** with **0 browser errors and 0 horizontal overflow**. [Healthy screenshot](../exports/ui-audit/health-link-healthy-2026-12-12/screens/diagnostics_health_desktop.png) · [blocked screenshot](../exports/ui-audit/health-link-readiness-blocked-2026-12-12/screens/diagnostics_health_desktop.png) · [blocked route audit](../exports/ui-audit/health-link-readiness-blocked-2026-12-12/route-audit.json). The route audit now uses a complete, status-accurate System Health fixture rather than an empty list of checks. This adds a recovery path to the existing readiness scenario and does not add a new business scenario. Browser replays used synthetic responses and do not verify live rule publishing or worker recovery.

### 12 December: Frontend regression checkpoint

`npm test` passed TypeScript and **1,328 tests across 106 files** after the current desktop UX updates. Vitest printed seven jsdom “Not implemented: navigation to another Document” notices; the suite passed.

### 12 December: Remove repeated System Health description

Desktop review showed nearly identical descriptions in the System Health page header and health panel. Removed the outer subtitle so the health panel owns the single refresh/readiness description; the table still presents every check. The System Health page and component suites passed **8 tests**, TypeScript passed, and the design-system check passed. This is a copy/layout correction to the existing diagnostics flow, not a new business scenario.

### 12 December: Label the saved agent trace as a past run

The saved-run drawer title said **Run on case**, which reads like a start action. It now says **Agent run · case number**. A one-route desktop replay opened the saved `CASE-TRACE` run and showed its Completed outcome, inconclusive finding, three evidence checks (complete, partial, failed), and prompt version; route result HTTP 200, no browser errors or overflow. The Agents Hub suite passed **37 tests**, TypeScript and Playwright syntax checks passed. [Screenshot](../exports/ui-audit/agent-trace-title-current-2026-12-12/screens/agent-evidence-trace_desktop.png) · [route audit](../exports/ui-audit/agent-trace-title-current-2026-12-12/route-audit.json). Synthetic API data; no agent was actually run.

### 12 December: Populated mixed-currency queues stay readable at desktop width

The prior currency screenshots used empty queues and did not verify list layout. Replayed populated Cases and Transactions lists at 1440×1000 with synthetic CAD rows. Visual review found case amounts wrapping inside the number and a long Store ID colliding with the adjacent amount cell. Case amounts now stay intact, and long Store IDs are ellipsized within their cell while the full ID remains available from its title. The refreshed 2-route replay returned HTTP 200, 0 browser errors, and 0 horizontal overflow; the follow-up Cases replay also passed. `frontend/app/cases/page.test.tsx` passed **11 tests** and `npx tsc --noEmit` passed. Screenshots: [Cases](../exports/ui-audit/cases-queue-clipped-store-id-current-2026-12-12/screens/cases_desktop.png), [Transactions](../exports/ui-audit/currency-list-desktop-populated-current-2026-12-12/screens/transactions_desktop.png); [2-route audit](../exports/ui-audit/currency-list-desktop-populated-current-2026-12-12/route-audit.json), [follow-up case audit](../exports/ui-audit/cases-queue-clipped-store-id-current-2026-12-12/route-audit.json). Synthetic API data only; no business scenario or application record was added or changed.

### 12 December: Totals workbook coverage audit

Compared the installed totals catalog with `documents/System_ReSA Total setup.xlsx`. The source SHA-256 matches the checked-in workbook snapshot; all **192 workbook totals** map once to the catalog, the **58 combined formulas** match the workbook operand graph, **133 source restrictions** match their executable criteria, and the catalog’s eight helper totals are accounted for. The test set also exercises every workbook total’s source-selection path and near-match rejection, plus effective dates, combined totals, location traits, Store/Register/Cashier balancing, multi-currency rejection, Over/Short composition, re-total impact, and Store Day checkpoints. No unsupported GL journal or POS-to-GL variance workflow was added; audited total export remains a downstream Finance handoff.

Verification: `.venv/bin/python -m pytest apps/totals/tests apps/store_days/tests/test_workbook_rtlog_checkpoints.py apps/store_days/tests/test_functional_ft001.py -q` — **497 passed**. Totals Review, Miscellaneous Totals, Total audit trail, and total-definition lifecycle UI suites — **54 passed**. A 1440×1000 desktop replay filtered a populated Miscellaneous Totals table to Tax and showed its reporting category, calculated USD amount, Store Day link, and definition revision; HTTP 200, 0 browser errors, 0 horizontal overflow. [Screenshot](../exports/ui-audit/totals-misc-tax-category-desktop-current-2026-12-12/screens/totals_desktop.png) · [route audit](../exports/ui-audit/totals-misc-tax-category-desktop-current-2026-12-12/route-audit.json). Synthetic API data; no persisted totals were changed.

### 12 December: Role matrix matches the supported user model

Confirmed the role assignment API exposes only Finance, IT Admin, and Sales Auditor as assignable business roles. Platform Administrator access comes from Ontology Studio; Viewer is a limited fallback. Neither Internal Auditor nor Sales Audit Manager is assignable in this application. Current Oracle Retail Sales Audit Security Guide (Chapter 2) lists Sales Audit Application Administrator, Sales Audit Analyst, Sales Audit Manager, and Financial Manager; it does not list an Internal Auditor role. Oracle permits retailer-specific role mappings, so Sales Audit Studio uses its own three-role business model rather than copying every default role. Verification: `backend/.venv/bin/python -m pytest apps/security/tests/test_role_assignments.py -q` — **12 passed**; `frontend/app/settings/access/page.test.tsx` — **1 passed**. No role or scenario was added.

### 12 December: Specialist routing has a primary owner and bounded co-review

Re-audited the specialist map against the ontology and mismatch scenarios. Every ontology exception has exactly one primary specialist with a validated read-only tool allowlist; cross-domain co-reviews route complementary checks for duplicate identity, Shopify refund/order, bank/deposit, and timing scenarios. The fan-out limit preserves deferred primary/co-review work for the lead investigator and records it in the trace. Evaluation fixtures and UI scenario contracts cover every ontology exception, with no duplicate business scenario added. Verification: `.venv/bin/python -m pytest apps/agents/tests/test_specialists.py apps/agents/tests/test_specialist_tools.py apps/agents/tests/test_evaluation_fixtures.py -q` — **215 passed**; `frontend/components/agents/AgentsHub.test.tsx` and `frontend/components/audit/AgentActivity.test.tsx` — **51 passed**. SQLite emitted existing Python 3.12 date-adapter deprecation warnings in evaluation fixtures; no failures.

### 12 December: Current-build frontend regression and desktop route sweep

Repeated `npm test` after the current UI changes: TypeScript passed and **1,328 tests across 106 files** passed. Vitest printed existing jsdom “Not implemented: navigation to another Document” notices; they did not fail tests. A fresh current-bundle Chromium replay then visited all **50 registered desktop routes** at 1440×1000 using intercepted synthetic API responses: 50 returned HTTP 200, with 0 browser errors and 0 horizontal overflow. This verifies current page rendering and layout only; route mocks do not verify live backend lifecycles. [Route audit](../exports/ui-audit/current-worktree-desktop-50-routes-final-2026-12-12/route-audit.json). The Store Day detail route in this sweep uses a no-source synthetic case; its empty state is not evidence of a populated totals lifecycle. FT-001 remains the only tracked live run explicitly blocked by readiness and unavailable services.

### 12 December: Missing source data waits for sync instead of requesting evidence

Agent recommendations for incomplete or suppressed source records now use **Awaiting Source Data** and **Source Sync Recheck**. The case remains open, the approval gate stays blocked, and the workflow explains that corrected/synchronized records must arrive before re-evaluation; it does not imply that the auditor can request evidence. Legacy recommendations are still safely rendered as source-data waits. Verification: ontology narrative, return lifecycle, assistant response, and judgment-rule backend suites — **54 passed**; source lineage/evaluation fixtures — **164 passed**; Case detail UI — **285 passed**; TypeScript typecheck passed. No new business scenario was added; this updates the existing missing-source-data flow.

### 12 December: Current frontend suite after source-sync recommendation update

`npm test` passed TypeScript and **1,328 tests across 106 files** on the current worktree. Vitest printed existing jsdom navigation notices that did not fail the suite. `scripts/check_sales_audit_scenario_ledger.py` also passed with **50 unique scenario IDs** and **165 valid local evidence references**; shared test references are informational and do not indicate scenario reruns. Live browser interaction remains unavailable because the frontend and backend services are not listening on ports 3001 and 8001.

### 12 December: Populated Cases queue desktop replay

Started an isolated frontend on port 3100 and replayed `/cases` at 1440×1000 with a synthetic Product-not-found case in CAD. The row showed its case number, business date, type, owner, source-data next step, Store, exception and exposure amounts with currency, evidence completeness, priority, and status. The route returned HTTP 200 with 0 browser errors and 0 horizontal overflow. The longer exception type wrapped to two lines; a width reallocation trial made Owner and Next step wrap, so the existing balanced allocation was retained. [Screenshot](../exports/ui-audit/cases-layout-desktop-review-2026-12-12/screens/cases_desktop.png) · [route audit](../exports/ui-audit/cases-layout-desktop-review-2026-12-12/route-audit.json). Synthetic responses only; no application records were read or changed.

### 12 December: Sales Auditor opens a case from the queue

Replayed the same Product-not-found work from the current populated case queue as Sales Auditor. Selecting **High** applied the priority filter to the server query; clearing it restored the queue before the user opened the matching case. Case detail retained the type, business date, Store Day link, source-data wait state, exception amount, missing Transaction detail/Product lookup, and case-scoped findings. Following **View Store Day** opened the exact Store and October 1, 2026 page; its Status table showed the source controls were missing, audit was in progress, and the Product case remained open. Opening **Review close readiness** showed a **Close readiness** section with the exact source-boundary blocker, and exposed neither a close request button nor an evidence-basis form. This extends the existing case workflow and adds no new business scenario.

Verification: Playwright returned HTTP 200 with 0 browser errors, bad responses, or overflow at 1440×1000. Synthetic API responses; no case or Store Day was changed. [Queue](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/screens/cases_desktop.png) · [High priority filter](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/screens/case-queue-high-priority-filter_desktop.png) · [opened case](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/screens/case-queue-opened-case_desktop.png) · [linked Store Day](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/screens/case-to-store-day_desktop.png) · [close readiness](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/screens/case-to-store-day-close-readiness_desktop.png) · [route audit](../exports/ui-audit/cases-sales-auditor-queue-current-2026-12-12/route-audit.json).

### 12 December: Case agent status uses auditor-facing language

The Product-not-found case detail called the fallback **No LLM · rules active** and described work as a “deterministic review” with “no structured finding.” Reworded these states as **Rules-only review**, **automated checks**, and **no conclusion**, preserving the key facts: the specialist did not complete its review, no cause was confirmed, evidence checks ran, and human approval is still blocked until source data is available. The same desktop replay checked Overview, Records & evidence, and Activity & notes for removed request/provide-evidence controls and passed the no-findings visibility check. A refreshed current-build replay also confirms the Next step names the missing Transaction detail and Product lookup, states approval is blocked until source data is available, and provides the required re-audit → Store Day re-total → Finance recheck sequence. Case detail, Agent Mode, Agent Activity, and Agents Hub suites passed **344 tests**; the broader current frontend suite passed **1,350 tests across 107 files**. The route returned HTTP 200 with 0 browser errors or overflow. [Screenshot](../exports/ui-audit/product-missing-case-detail-desktop-2026-12-12/screens/cases_163b19fa-cc5f-4834-9371-897f465ec3b6_desktop.png) · [route audit](../exports/ui-audit/product-missing-case-detail-desktop-2026-12-12/route-audit.json). This updates the existing missing-Product flow, not a new or repeated business test case.

### 12 December: Policy waits for source sync instead of requesting evidence

Removed `RequestEvidence` from newly evaluated policy outcomes and the Policy Engine capability description. Incomplete or amount-unverified cases now return `AwaitingSourceData`; approval and automatic-approval gates stop on that outcome. The Agents screen describes the behavior as **Mark Awaiting Source Data**, and a desktop route assertion rejects evidence-request wording. Legacy stored recommendations and old policy rows continue to render safely as source-data waits. Verification: focused backend policy, approval, bulk-action, narrative, and agent-config tests — **73 passed**; Agents Hub, Agent Activity, and Case Detail UI suites — **336 passed**, including TypeScript. The 1440×1000 Agents desktop route returned HTTP 200 with 0 browser errors or overflow. [Screenshot](../exports/ui-audit/agent-language-desktop-2026-12-12/screens/agents_desktop.png) · [route audit](../exports/ui-audit/agent-language-desktop-2026-12-12/route-audit.json). This refines the existing missing-source-data flow and adds no business scenario.

### 12 December: Live E2E preflight identifies unavailable approved rules

Attempted the existing `E2E-04` Product-not-found journey against ports 3001/8001. The first preflight found no active audit workers and a 421-minute waiting-job backlog. Started the repository-configured four-worker service and rechecked; the worker blocker cleared, but the run remains **Blocked before upload** because no approved Sales Audit rule release is loaded. No scenario data or Foundation data was written. Docker then rebuilt the current backend/frontend worktree on the existing ports; frontend production build and TypeScript passed. E2E-04 must be replayed after a governed approved rule release is available.

### 12 December: Agent failure count opens its diagnostic breakdown

Live Agents showed **172 failed runs in its latest 200 AI-assisted runs**. The failure metric now opens Observability when the count is nonzero, taking the user directly to the period breakdown, failure reasons, and run traces. Clicking the metric in the running app opened the failure table; the displayed 14-day data showed a **24% run completion rate**, led by provider rate limits (268), timeouts (87), and provider errors (45). This exposes the problem for diagnosis; the underlying provider failures are not resolved by this UI change. The Agents Hub suite passed **38 tests**, including TypeScript. Live browser route returned HTTP 200 with no page errors. [Live desktop screenshot](../exports/ui-audit/live-agent-failure-drilldown-port-3001-2026-12-12.png). No agent run or audit data was changed.

### 12 December: Source-wait cases do not invite repeated investigation

A live legacy case with a proposed source-sync recommendation still showed **Re-run investigation** while evidence was unchanged. Case detail now waits for the source event when a proposed recommendation is **Awaiting Source Data**; the action reappears after a fresh source recheck supersedes that recommendation. The case screen keeps the source gap visible and offers no evidence-request action. The Case Detail suite passed **285 tests**, including the new no-rerun assertion; the production frontend build/typecheck passed. A live 1440×1000 replay of the same case returned HTTP 200, with 0 page errors, 0 rerun buttons, 0 evidence-request controls, and no legacy request wording. [Live desktop screenshot](../exports/ui-audit/live-legacy-source-wait-case-port-3001-2026-12-12.png). This updates the existing missing-source-data workflow; no business scenario or case data was added or changed.

### 12 December: Source synchronization restores the authorized recheck path

Verified the next state of the same workflow: once fresh source data marks the recommendation **Needs Review**, Finance can rerun the investigation; the fresh result replaces the stale source-wait recommendation and can move to the normal approval gate. The frontend transition test passed within the **285-test Case Detail suite**. The evidence-freshness, POS correction, and rule-configuration lifecycle backend suites passed **28 tests**, confirming synchronized changes stale prior snapshots and recommendations, cancel pending workflows, and return active cases to **Needs Review**. No new business scenario or live source data was inserted.

### 12 December: Agent run details show prompt versions in a table

The live failed-run drawer wrapped 28 prompt-version identifiers into a dense paragraph. Replaced that line with a visible **Prompt / Version** table, keeping every version and making the audit context scannable. Agents Hub passed **38 tests**, including the run trace and prompt-version table; typecheck and Prettier passed. Live browser replay returned HTTP 200 with no page errors and showed the failure explanation, provider attempt, four completed evidence checks, case link, and all **28 prompt-version rows**. [Live desktop screenshot](../exports/ui-audit/live-agent-run-detail-port-3001-2026-12-12.png). No agent run was changed.

### 12 December: Product-not-found evidence and cause are distinguished

Reviewed a live Product-not-found case where the specialist said the cause remained inconclusive, but the generic evidence-coverage record was labeled **Supported Finding · High**. New investigations now record that generic row as **Evidence Summary · Not assessed** and lower recommendation confidence when the only cited cause assessment is inconclusive; evidence completeness alone is not causal confidence. The specialist rationale and cited hypotheses remain the cause assessment. The Case UI maps historical coverage-only rows to “Evidence summary” and displays the known historical Product absence conclusion as “Historical · unverified” when source-code verification is missing. Verification: backend narrative workflows — **24 passed**; Case detail UI — **286 passed**; TypeScript typecheck and Ruff lint passed. No live case was modified and no new business scenario was added.

The same case’s Overview repeated the full agent-written summary and hypotheses, while Activity already presents the cited hypotheses in a table. Overview rationale now uses the existing 280-character summary rule; the complete run and cited evidence remain available in Activity. The Case Detail test asserts that long historical rationale is visibly shortened, with the unverified status and linked source gap still on screen. Case Detail remains **286/286 passing** with typecheck passing.

### 12 December: Transaction review and POS import interaction sweep

Ran the transaction queue, transaction detail, and Imports interaction suites together: **118 tests across 3 files passed**. These cover transaction ID navigation/copy, mixed-currency amounts, split tender, reconciliation versus audit status, Product source-code comparison, return linkage, correction permissions, audit refresh gates, CSV preview-before-ingest, POS event-log blockers, batch retries, and multi-Store upload outcomes. The scenario ledger still has **50 unique SA IDs** and **165 checked local evidence references**; its 14 shared test references are explicitly reported for review and do not create duplicate scenario IDs. This is mounted UI coverage, not a live upload or external ERP/POS test. No scenario data was changed.

### 12 December: Store Day close and totals review interaction sweep

The Store Day queue, Store Day detail, Total audit trail, and Miscellaneous Totals suites passed **125 tests across 4 files**. Coverage includes source-readiness gates, audit and sign-off stages, separate operational close approval, current-versus-historical total versions, unavailable comparisons, variance explanations, late data, and filtered miscellaneous totals. Store Day Agent and FT-013 backend lifecycle tests passed **29 tests**, including automated close eligibility and incomplete-source boundaries. Mounted UI and backend service tests only; no live Store Day was closed or changed.

### 12 December: Agent retries are bounded for transient provider failures

Investigation providers now retry once for rate limits, service errors, timeouts, and connection failures, using a valid bounded `Retry-After` where provided. Authentication and invalid-request failures remain terminal. The Claude SDK path does not restart the investigation after any evidence tool ran. Agent run details now identify why a provider retry happened. Verification: investigator and observability backend suites — **84 passed**; Agents Hub — **38 passed**; TypeScript and Ruff lint passed. Provider execution was not exercised live, so this verifies retry behavior with controlled failures, not provider availability or reduced production failure rates.

### 12 December: Governed correction proposal and review flow

Reviewed the transaction correction path end to end at the interaction and service-test layers. Proposal UI passed **68 tests** across the correction queue and proposal form, including Sales Auditor proposal access, Finance/independent approval, maker-checker rejection, evidence-backed Product/item/tender/tax changes, source-history visibility, and audit/Store Day follow-up. Four backend correction and POS correction-lifecycle suites passed **106 tests**, covering stale proposal rejection, immutable source lineage, correction arithmetic/signs, and re-audit/Store Day recalculation. No correction was submitted to live data; services remained unavailable for browser replay.

**12 December desktop UI replay — Tax Detail correction:** on the existing Tax mismatch fixture, the Sales Auditor changed the summary tax from $2.50 to the receipt-supported $7.50 and submitted it with evidence and rationale. A different Finance user approved it; the transaction then showed $7.50 tax and passed the refresh check. The prior Store Day total remained $2.50 and stale until Finance reopened the closed day with a reason and re-totaled it. Version 2 showed Tax $7.50, Sales $107.50, and Net Sales $100.00. The totals stayed marked **Provisional** and operational close stayed open because the fixture has no source control total. HTTP 200, 0 browser errors, 0 horizontal overflow. All APIs were intercepted with synthetic fixtures; no live transaction or totals changed. This adds rendered interaction evidence to the existing tax correction path, not a duplicate business scenario. [Finance review queue](../exports/ui-audit/tax-correction-review-retotal-2026-12-12/screens/tax-correction-awaiting-finance_desktop.png) · [Store Day re-total](../exports/ui-audit/tax-correction-review-retotal-2026-12-12/screens/tax-correction-retotaled-store-day_desktop.png) · [Route audit](../exports/ui-audit/tax-correction-review-retotal-2026-12-12/route-audit.json).

### 12 December: Bulk agent investigation failure recovery

The Action Center bulk investigation UI suite passed **30 tests**, including the user-visible partial result and retry wording. A new backend regression verifies that when one investigation fails, earlier successful cases remain committed, the failed case is rolled back and reported as skipped, and later cases in the batch continue. Backend Action Center/bulk investigation suites passed **29 tests**. The live app was unavailable on port 3001, so this verifies the rendered interaction contract in component tests and the backend request flow, not a live browser replay.

### 12 December: Action Center investigation confirmation clarity

Removed approval-only financial and policy warnings from the Investigate, Escalate, and Advance confirmations. Investigation now tells auditors that completed cases save independently and failed cases can be retried; while it runs, the confirm button reads **Investigating…**. Approval-specific limits remain on the Approve confirmation. The focused Action Center suite passed **30 tests**, and the full frontend passed **1,330 tests across 106 files** with TypeScript. The scenario ledger passed (**50 unique IDs, 165 local references**). Live browser replay remains unavailable because ports 3001 and 8001 are not listening.

### 12 December: SA-040 Sales Auditor bulk investigation desktop replay

The current frontend was rebuilt on port 3001 and the existing Action Center Playwright scenario replayed as Sales Auditor. The harness now submits the action for this role instead of only checking that the button is enabled. The visible partial result listed the skipped reason and opened the case with Records & evidence selected. HTTP 200, **0 browser errors, 0 bad HTTP responses, 0 horizontal overflow**. Screenshot and route trace: [`SA-040 Sales Auditor bulk investigation`](../exports/ui-audit/sa040-bulk-investigation-sales-auditor-2026-12-12/). API calls were intercepted with synthetic responses; no case data or agent provider was changed. This expands the role layer for SA-040 without duplicating its business scenario.

### 12 December: Diagnostics warnings link to the work queues

Live readiness showed six actionable checks, including a critical missing approved rule release and warnings for batch, feeds, unmatched transactions, stale Store Days, and overdue cases. Added one concise recovery link beside each non-healthy check; healthy checks remain link-free. At 1440×1000, read-only browser navigation from Diagnostics reached Transactions, Store Days, and Action Center successfully with HTTP 200, no browser errors, and no horizontal overflow. Live counts remained visible and no case, total, rule, or feed data was changed. Screenshot: [`live Diagnostics readiness`](../exports/ui-audit/live-readiness-diagnostics-2026-12-12.png). `SystemHealth.test.tsx` passed **8 tests** and the full frontend passed **1,331 tests across 106 files**, including TypeScript.

### 12 December: Diagnostics recovery links respect each role’s routes

Refined the live-readiness warning actions to follow the role’s actual screen access. Finance stays on its own Data feeds tab and sees Store Days for batch follow-up; IT goes to Imports feed/batch sections. Overdue case warnings open Action Center when available, otherwise Cases; IT is not sent into a case queue it cannot access. Audit queue warnings jump directly to the audit-job panel. Focused System Health coverage now passes **10 tests** with TypeScript passing. The full frontend suite previously passed **1,332 tests across 106 files** before the final fallback branch; the targeted regression covers that final branch. All links were read-only destinations; no audit data changed.

### 12 December: Agent Observability turns failure counts into a next step

A read-only live Chrome review of Agents → Observability found **562 runs**, **429 failures (24% completion)** and **$20.76** recorded spend over the selected 14-day window. Provider rate limits were the largest recorded cause (**268 runs**); timeouts accounted for 87 and provider errors 45. Added a short recommendation above the metrics: check provider quota/rate limits/service health with the IT Admin, then review affected cases and retry after recovery. It names run counts and denominator, and does not present failed runs as validated conclusions. Focused Agents Hub tests passed **39/39**; the full frontend passed **1,334 tests across 106 files**. Current live desktop replay showed the recommendation with no browser errors or horizontal overflow. Screenshot: [`Agent Observability recommendation`](../exports/ui-audit/live-agent-recommendation-2026-12-12.png). These are historical live metrics; no run or case was changed.

### 12 December: Current desktop route and live user-flow review

Replayed the current desktop bundle across all **50 registered routes** with synthetic API responses: 50 HTTP 200, zero browser errors, zero horizontal overflow. This is route rendering/layout coverage; it does not substitute for live business transactions. A separate read-only Chrome review loaded actual Agent Observability metrics and the recommendation above. Live business E2E remains gated because no approved audit-rule release is loaded; no POS upload, audit, or Store Day mutation was attempted during this pass.

The current business E2E preflight was also exercised for E2E-01 against the live app. It stopped before selecting an ERP-synced Store, uploading a POS file, or creating audit records because no approved audit-rule release is loaded. Result: **Blocked before start**. The gate is preserved so business scenarios cannot produce misleading results or mutate audit data without the governed rules in place.

### 12 December: Sidebar identifies decision work instead of saying “waiting”

The live Action Center summary distinguishes **161 cases needing a decision** from **81 awaiting source evidence**. The sidebar’s 161 count was labeled only “waiting,” which could be mistaken for agent work in progress. It now says **“161 decisions needed”**, matching the underlying summary metric. Sidebar regression and current live Chrome verification passed; the full frontend remains **1,335/1,335 passing**. The live screenshot also shows the count beside the Agent Observability recommendation: [`desktop evidence`](../exports/ui-audit/live-agent-recommendation-2026-12-12.png).

### 12 December: Timed-out agent runs expose measured duration

A live parent-run trace completed four evidence lookups and then timed out without a conclusion or provider retry. The case retained the completed specialist checks, showed that no lead conclusion was returned, and kept the existing deterministic recommendation. The current 90-second timeout is configured, but historical run latency was not recorded, so the exact provider-vs-timeout cause cannot be separated. Agent runs now record each provider-attempt duration and total elapsed time; the run detail shows duration when available. This is diagnostic instrumentation only: timeout and retry policy were not increased. A red regression for a failed SDK run after completed evidence now passes. Full Agents backend suite: **510 passed, 1 skipped**; full frontend: **1,335 passed**. Two focused run-persistence/observability checks passed after the final API assertion. No provider call or case mutation was made.

### 12 December: Request-evidence UI removal regression review

Checked the Case Detail implementation and legacy recommendation fixtures. There is no user-facing request or prepare-request action; the records tab remains available to review existing evidence and source gaps. Evidence request mutation routes are unregistered, and old records remain available for historical review. Case Detail passed **286 tests**, including the legacy-label and no-request-control assertions. Full frontend suite/typecheck passed: **1,335 tests across 106 files**. The scenario ledger still has **50 unique IDs / 165 valid references**; no business scenario was added or repeated. Chrome/Edge visual inspection could not run because the computer-use browser host was unavailable, so this is code-and-mounted-test verification only.

### 12 December: Core audit information remains visible and role names stay generic

Reviewed the mounted Case Detail and Access page regressions against the current UX preferences. Investigation findings render in a visible labeled section/table rather than a disclosure; the targeted Case Detail suite passed **286 tests**. The access screen lists the assignable business roles as **Finance, IT Admin, and Sales Auditor**, labels the default **Viewer** separately, and does not expose an Internal Auditor or Store Manager role. Those assertions passed in the full frontend suite (**1,335 tests across 106 files**). The audit scope includes Case Detail, transaction detail, and Store Day detail; source scan found no `<details>/<summary>` disclosure controls in those three core review pages. Chrome had no accessible native window (`cgWindowNotFound`) and the browser host remained unavailable, so rendered desktop inspection is still outstanding; no stale screenshots were treated as current-state evidence.

### 12 December: Business missing-Product resolution remains aligned with ERP ownership

Compared the current Product-not-found recommendation paths with the business case: a receipt-confirmed existing Product can be proposed as a governed transaction correction; a genuinely absent Product goes through the ERP sync batch; both paths require transaction re-audit, Store Day re-total, and Finance recheck before closure. Conflicting/incomplete POS versus transaction codes block both remedies, and a Product already in the current lookup is reviewed for status/effective dates instead of duplicated. Existing coverage is in `CaseResolutionPaths.test.tsx` and `FoundationData.test.tsx`; the latest full frontend run passed **1,335 tests across 106 files**. No new scenario or repeated test was added. This is a source-to-mounted-test review; live ERP upload/re-audit remains outside this UI check, and rendered browser inspection remains outstanding while Chrome/browser access is unavailable.

### 12 December: Product resolution steps shortened

Removed repeated post-correction wording from the existing SA-005 panel. The user now sees the ERP-create-and-sync action, sale-date validity check, one next-step sequence (transaction re-audit → Store Day re-total → submit for Finance recheck), and one closure condition (all lines pass, totals are current, Finance approves). Existing Product resolution suite passed **27 tests**, Foundation sync suite passed **18 tests**, and the related Case Detail integration assertion passed **1 test**. TypeScript, Prettier, and `git diff --check` passed. This is an update to SA-005, not a new scenario. Local app services are stopped and browser access is unavailable, so no live visual replay was possible.

### 12 December: Store Day close blocker guidance

When a Store Day is not eligible for operational close, the Closure section now lists the API's exact blockers (source boundary and missing/stale totals) instead of presenting a blank evidence-basis field and disabled request button. The request form appears only when close is ready and no request is pending; a pending request shows its approval status instead of offering a duplicate. The approved Finance flow and two-person control remain unchanged. Store Day detail passed **76 tests**, including blocked readiness, duplicate-request suppression, request submission, independent approval, and source-boundary behaviors. TypeScript, Prettier, and `git diff --check` passed. No Store Day record was changed; live browser review remains unavailable.

### 12 December: Full frontend regression after core audit UI refinements

The full frontend suite passed **1,336 tests across 106 files**, with TypeScript included. This reran existing UI and functionality checks after the SA-005 resolution-copy refinement and Store Day close-readiness changes; it introduced no business scenario IDs and did not access live audit data. The mounted suites verify interaction behavior; rendered desktop review remains unavailable because the app/browser services are not accessible in this environment.

### 12 December: Agent run chart exposes exact daily counts

The Observability chart previously conveyed completed/failed counts through bar height and hover text only. Added a visible table directly below it with business date, completed, failed, and total run counts, matching the selected period. Regression coverage uses one day with 2 completed and 1 failed run and checks all four visible values. `AgentsHub.test.tsx` passed **39 tests** with TypeScript. This is a user-facing observability improvement, not a new business scenario; no live agent run or case was changed. Live browser rendering remains unverified because browser/app access is unavailable.

### 12 December: Agent daily run counts agree with run history on desktop

The synthetic Observability run-history fixture reported two runs but omitted the daily bucket, producing a misleading empty chart/table. Updated the fixture to report the two completed runs on 5 December and added a browser assertion for the visible row (2 completed, 0 failed, 2 total). Replayed Agents → Observability at 1440×1000; the chart and table agreed with the Runs metric and the historical run drawer still opened with the cited finding and both evidence checks. Route returned HTTP 200 with no browser errors or overflow. Captures: [`daily totals`](../exports/ui-audit/continued-agent-desktop-2026-12-12/screens/agent-observability-daily-runs_desktop.png) and [`run trace`](../exports/ui-audit/continued-agent-desktop-2026-12-12/screens/agent-run-history-trace_desktop.png). This is synthetic UI flow coverage; no live agent run, case, or business record changed.

### 12 December: Current desktop route sweep

The current frontend bundle rendered all **50 registered desktop routes** using synthetic API responses: 50 HTTP 200, 0 browser errors, and 0 horizontal overflow. This verifies route loading and layout only; live audit processing was not attempted. Report: [`desktop route audit`](../exports/ui-audit/continued-all-routes-desktop-2026-12-12/route-audit.json).

### 12 December: Agent run, daily, and tool totals agree in desktop replay

The synthetic run-history fixture now reports the same four tool calls in the run KPI, tool table, and two-run traces: 2 `list_transactions` and 2 `lookup_item_catalog`, with no failures. The Playwright flow asserts those visible rows and the daily total row before opening the older run; the detail drawer still opens and shows its cited finding and trace. Replay at 1440×1000 passed with HTTP 200, 0 browser errors, and 0 overflow. This updates the existing Observability UI check, not an additional Sales Audit business scenario. Screenshot: [`agent daily and tool totals`](../exports/ui-audit/continued-agent-desktop-2026-12-12/screens/agent-observability-daily-runs_desktop.png).

### 12 December: Product-not-found evidence tab desktop review

Opened the existing synthetic Product-not-found case and selected Records & evidence. The tab visibly distinguishes unavailable transaction detail and Product lookup, states that no reconciled source records are linked, and gives the post-sync recheck next step; no evidence-request action is present. The rendered table has no hidden sections, browser errors, or horizontal overflow. This confirms the missing-source UI state only; it does not claim a Product resolution or live ERP sync. Screenshot: [`Product-not-found evidence`](../exports/ui-audit/current-case-evidence-review-2026-12-12/screens/cases_163b19fa-cc5f-4834-9371-897f465ec3b6_desktop.png).

### 12 December: FT-043 case shows whether the register sequence is actually checkable

Kept the reviewer-validation control for a late transaction; the case does not auto-close. The Store Day sequence API now reports exact active/dismissed gap counts and whether each observed register has enough numbered records to check. The case page distinguishes unresolved gaps, Finance-dismissed gaps, no source numbers, sparse register data, and checkable gap-free sequences. Only the last state points the reviewer to inspect the late POS transaction and revalidate; source absence is explicitly indeterminate. The existing FT-043 lifecycle/backend validation suites passed **73 tests**; new component and Case Detail interaction coverage passed with the full frontend (**1,343 tests across 107 files**, TypeScript included). Chromium replayed the existing no-source `missing-transaction-no-evidence-no-cause` case: it showed that the gap cannot be rechecked, offered Store Day/record review, and did not claim that the gap cleared (HTTP 200, 0 browser errors, 0 horizontal overflow). [Screenshot](../exports/ui-audit/missing-transaction-sequence-current-2026-12-12/screens/cases_c71d8832-dba2-420e-91d4-6b30fd7df310_desktop.png). No business records were changed; the late-POS arrival remains automated lifecycle coverage rather than a live replay.

### 12 December: Approved-policy recovery follows role authority

A read-only preflight of the running app found that its database and schema were healthy, but no approved audit-rule release was loaded. Audit and Store Day re-total actions were unavailable; the production readiness endpoint also reported a failed audit job, 12 stale Store Day totals, 681 unreconciled older transactions, and 13 overdue cases. The policy status showed a configured Ontology connection whose last refresh failed with `HTTPStatusError`.

This exposed a recovery-path mismatch: the health check linked to a read-only local rules page, while IT refreshes the approved policy from Settings → Connections. Finance could also see a refresh button that the API rejects. Updated the health link so IT is sent to the refresh action and Finance to policy status, and hid the refresh action from Finance while stating who can refresh it. Focused System Health and Settings UI tests passed **24/24**; full frontend/typecheck passed **1,346 tests across 107 files**. System Health formatting and `git diff --check` passed.

The browser access host was unavailable, so no current rendered desktop replay was possible. The actual approved-policy refresh was not invoked: it sends the configured API credential to the external Ontology endpoint. No POS, case, transaction, or Store Day data was changed. Live audit E2E remains blocked until an authorized IT user restores a complete approved release. This is an operational UI fix, not a new or repeated Sales Audit business scenario; no SA/FT scenario ID was added.

### 12 December: Agent run history shows the trigger and keeps historical sources unknown

A read-only review of live aggregate telemetry clarified the earlier 14-day failure metric: all 562 runs occurred on 8–10 December, with 541 on 9 December (421 failed), 15 on 10 December (8 failed), and 6 on 8 December (none failed). There were no runs in the last 24 hours. The failures were 268 provider rate limits, 87 timeouts, 45 provider errors, 17 turn limits, and 12 investigation runtime errors. A 12-run detail sample had four rate-limited runs, each with one recorded 1-second retry. No current `DEMO-SC-` cases were linked to this run set; the original trigger for most historical runs was not recorded, so I cannot attribute that spike to automatic work or user-initiated work.

New agent and specialist runs now record whether they started from Case Detail, the Action Center, an automatic batch, or Assistant chat. Observability groups runs by trigger, and the run detail names its trigger. Historical rows without this field display **Not recorded**; no origin was inferred or backfilled. This makes the next provider-capacity review actionable without changing retry policy based on a single historical burst.

Verification: all **510 agent backend tests passed (1 skipped)**; full frontend/typecheck passed **1,346 tests across 107 files**; Ruff, Prettier for Observability, and `git diff --check` passed. Read-only diagnostics and a small redacted run sample only; no live model call or business-data mutation. Browser host remains unavailable, so desktop visual replay was not possible. No new Sales Audit scenario ID was added.

## FT-061: Audit Events filters survive tab navigation

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-061 | Set an Audit Events filter or open a filtered link, switch to another Audit & Activity view, then return to Events. | Event type, actor, description search, and date filters remain in the URL and restore the same filtered view. Event filters use separate URL keys so they do not overwrite Agent Activity filters. | The initial regression failed because Events ignored its URL parameters. Tests cover deep-link restoration and switching tabs while retaining separate Events and Agent Activity filters. The desktop replay selected Case created, switched to Integrity and back, restored the filter, and reloaded the same event. | Passed — full frontend/typecheck passed **1,356 tests across 107 files**; Finance desktop replay returned HTTP 200 with 0 browser errors, bad responses, or overflow. Synthetic events only; no audit events were changed. |

Current desktop evidence: [filtered Audit Trail](../exports/ui-audit/audit-trail-filter-nav-current-2026-12-12/screens/audit-trail-filtered-export_desktop.png) · [route audit](../exports/ui-audit/audit-trail-filter-nav-current-2026-12-12/route-audit.json). The flow also verified the filtered CSV export retained its event type and date range.

## FT-062: Audit Trail distinguishes an empty history from a filtered result

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-062 | Open an empty Audit Trail, then apply an event filter that returns no rows. | The trail reports that integrity is not established and the list says no events are recorded. A filtered empty result says no events match the filters and offers Clear filters. | Desktop replay exposed the inaccurate unfiltered “No events match” message and the duplicate empty-trail explanation. The table now distinguishes unfiltered and filtered empty states; the integrity banner is concise. | Passed — component interaction tests; final frontend/typecheck passed **1,348 tests across 107 files**; current desktop Playwright replay returned HTTP 200 with 0 browser errors or horizontal overflow. Screenshot: [`Audit Trail empty state`](../exports/ui-audit/audit-empty-state-2026-12-12/screens/audit_desktop.png). Synthetic API data only; no audit events were changed. |

### 12 December: Product-not-found transaction detail desktop review

Replayed the existing synthetic `sku_not_found-pos-status-suppressed-code` case through its transaction-detail URL at 1440×1000. The title is the transaction ID; the finding identifies the omitted Product code and links to its case. Both Overview and Details and source are present on one page. The source section shows the source system, source record ID, status, receive time, event time, delivery, and payload hash; the original payload action remains available. The `#details` anchor lands on that section. Playwright confirmed the ID and both review sections, HTTP 200, 0 browser errors, and 0 horizontal overflow. This exercises existing Product-not-found coverage, not a new business scenario. [Screenshot](../exports/ui-audit/transaction-detail-product-status-2026-12-12/screens/transaction_detail_source_desktop.png) · [route check](../exports/ui-audit/transaction-detail-product-status-2026-12-12/route-audit.json). Synthetic API responses only; no transaction or business record was changed.

## FT-063: Missing AI provider explains the owner and next step

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-063 | Open Agents when provider credentials are not configured and inspect the investigation setting. | The UI distinguishes the active rule-based checks from unavailable AI investigations, names the IT Admin action and deployment settings, and keeps the AI setting disabled with matching guidance. | The no-provider banner now names the IT Admin and deployment configuration; the disabled toggle gives the same setup direction. The Agents IT Admin desktop replay showed the rule-based fallback and separate AI status without overflow or browser errors. | Passed — AgentMode and Agents Hub interaction tests (47 tests); desktop Playwright route replay returned HTTP 200 with 0 browser errors and 0 horizontal overflow. Synthetic provider state only; no credential or business data was changed. Screenshot: [`Agents provider readiness`](../exports/ui-audit/agent-provider-readiness-2026-12-12/screens/agents_it_admin_desktop.png). |

## FT-064: Finance can dismiss and restore a false transaction-number gap

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-064 | In Store Day > Missing transactions, mark register R1 transaction 51 as not expected, then restore it to review. | Dismissal requires a reason; the result is confirmed inline; the stored reason is visible; restoring returns the gap to Needs review. | Finance could not dismiss before entering a reason. After entry, the confirmation appeared inline without a covering toast, the reason remained visible, and Restore to review returned the gap to Needs review. A refreshed desktop replay confirms the readiness table keeps the case count and “Review cases” action in separate columns while the sequence-gap action remains visible. | Passed — component interaction tests; desktop Playwright flow at 1440×1000; HTTP 200, 0 browser errors, 0 horizontal overflow. Synthetic API fixtures only; no live Store Day data changed. This extends sequence-gap UI coverage and adds no new business scenario. [Reason field](../exports/ui-audit/sequence-gap-finance-decision-2026-12-12/screens/sequence-gap-reason-field_desktop.png) · [restored state](../exports/ui-audit/sequence-gap-finance-decision-2026-12-12/screens/store-days_DEMO-010A574886ABB579_2026-10-01_desktop.png) · [route audit](../exports/ui-audit/sequence-gap-finance-decision-2026-12-12/route-audit.json). |

### 12 December: Desktop sidebar keeps identity in one place

The signed-in name and role were repeated in the top-bar user menu and the sidebar footer. Removed the duplicate, non-interactive sidebar identity block; the top-bar menu remains the account and role location. The footer retains only the product attribution. Sidebar interaction tests verify navigation works and that the footer no longer repeats the user or role. No business scenario ID added.

Rendered with the IT Admin synthetic profile at 1440×1000: `/agents` returned HTTP 200 with 0 browser errors and 0 horizontal overflow. Refreshed the [Agents provider readiness screenshot](../exports/ui-audit/agent-provider-readiness-2026-12-12/screens/agents_it_admin_desktop.png); the top-bar user and role remain visible, and the sidebar ends with product attribution only.

### 12 December: AG-009 specialist-conflict flow refreshed against current case UI

Replayed the existing duplicate-sales specialist-conflict scenario as a Sales Auditor. Approval stayed blocked while specialists disagreed; after the auditor entered a rationale and selected the cited finding, the case became ready for decision. Both source transactions, their separate product lines and tender rows, and the POS journal links remained visible. The desktop harness now also fails if this case shows the removed “Required evidence requests answered” metric or a “Request evidence” action; the current screen shows **Evidence completeness**. Refreshed the previously saved AG-009 screenshots and route audit, which still showed a stale metric and a legacy role label. The route returned HTTP 200 with 0 browser errors and 0 horizontal overflow. Existing scenario only; no new business scenario ID or business-data mutation.

### 12 December: Role model checked against the configured app and Oracle Sales Audit

No assignable `Internal Auditor` role exists in this app. Its three assignable business roles are IT Admin, Finance, and Sales Auditor; separate platform roles are Administrator (identity-provider controlled) and Viewer (default read-only). Sales Auditor handles case/transaction investigation and correction proposals; Finance owns independent correction approvals, Store Day re-total review, and close decisions; IT Admin owns technical configuration and provider/integration setup. This aligns to Oracle Retail Sales Audit's role responsibilities without copying its role names: Oracle's current Security Guide lists Sales Audit Application Administrator, Sales Audit Analyst, Sales Audit Manager, and Financial Manager, and allows roles/privileges to be changed or extended. No extra Internal Auditor role is needed for the current Sales Audit flows; add one only if a distinct read-only assurance audience becomes a product requirement.

Verification: backend access/role-assignment tests **31 passed**; frontend role matrix and assignment tests **8 passed**. Existing role tests only; no new business scenario ID.

### 12 December: Tender reference empty state and settings role clarity

The desktop review found that the empty tender table said “Every tender is accepted until you define the first one,” despite ERP ownership and read-only UI controls. Replaced it with an explicit statement that tender-type reference checks remain inactive until ERP data is synchronized, while missing-tender-detail checks still run. Renamed the shared settings shell from “Admin” to “Settings” so a Sales Auditor does not see an administrator title; the screen still exposes only sections allowed for that role and no ERP upload action.

Verification: TenderTypes component tests **3 passed**; backend unknown-tender and reference tests **8 passed**; Sales Auditor desktop replay of `/settings/tenders` returned HTTP 200 with 0 browser errors and 0 horizontal overflow. No business scenario ID added. [Tender settings screen](../exports/ui-audit/tender-reference-empty-state-2026-12-12/screens/settings_tenders_sales_auditor_desktop.png) · [route audit](../exports/ui-audit/tender-reference-empty-state-2026-12-12/route-audit.json).

## FT-065: Store Day blocks on a partial POS delivery manifest

This is the received-versus-expected source delivery count scenario (`incomplete-feed-manifest-counts-show-truncation`). It differs from FT-001, where control files arrive but the POS sales file is absent.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-065 | Open the Store Day for a POS delivery manifest declaring 3 transactions but reporting 2 received; review the source controls, related case, and linked transaction. | Store Day audit remains waiting for complete controls; the source-control row shows 2 received of 3 expected and the declared $30.00; operational close remains open; the reviewer can navigate from the Error List to the incomplete-feed case and its transaction. | Readiness showed incomplete source controls, audit waiting for complete controls, operational close open, and one case needing review. Import / Export showed the POS manifest as 3 declared, 2 received, Partial feed, USD 30. Reviewing audit cases opened the Error List; the Incomplete feed exception linked to the exact transaction ID and its source details. | Passed — desktop Playwright flow at 1440×1000; HTTP 200, 0 browser errors, 0 horizontal overflow. All API responses were synthetic; no business record changed. |

Screenshots: [Store Day readiness](../exports/ui-audit/incomplete-delivery-store-day-2026-12-12/screens/store-day-incomplete-delivery-readiness_desktop.png) · [POS manifest detail](../exports/ui-audit/incomplete-delivery-store-day-2026-12-12/screens/store-day-incomplete-delivery-source-controls_desktop.png) · [case-to-transaction drilldown](../exports/ui-audit/incomplete-delivery-store-day-2026-12-12/screens/store-day-exception-drilldown_desktop.png) · [route audit](../exports/ui-audit/incomplete-delivery-store-day-2026-12-12/route-audit.json).

### 12 December: AG-012 partial capture fallback stays with payment review

Reused the existing `amount-mismatch-processor-reports-partial-capture` scenario. When no model result is returned, the deterministic evidence fallback now retrieves only the case-linked POS source and processor records sharing its canonical payment reference. It supports “Processor reported a partial capture” only when the processor payload explicitly says `PARTIAL`, expected and captured amounts are valid, the POS amount exactly matches the processor expected amount, and the canonical records have the same nonempty payment-reference fingerprint and currency. Tips/surcharges and keying errors remain inconclusive. Truncated, mismatched, or incomplete source evidence produces no supported cause. The AMOUNT_MISMATCH disposition now routes unresolved cases to Manual Review by the payment settlement owner; it does not propose changing the valid POS sale or creating a governed adjustment from a partial capture alone. The `Tender/payment evidence` requirement now maps to linked Processor settlement evidence, so a POS journal with no tender lines cannot falsely satisfy it. Scenario expectations now explicitly require Manual Review, and an idempotent demo-seed refresh updates stale unacted-on synthetic proposals while preserving recommendations already acted on by a reviewer.

Verification: expanded fallback, evidence-mapping, agent-tool, demo-seed, and evaluation fixture run passed **258 tests**; the partial-capture recommendation action is asserted by the shared evaluation fixtures. Ruff, JSON validation, the 50-scenario ledger checker, Alembic head validation, and `git diff --check` passed. Docker could not be reached, and ports 3001/8001 are stopped, so demo activity could not be regenerated from the live stack or replayed in a browser. Existing scenario only; no business scenario ID added.

### 12 December: Missing-tender guidance waits for synchronized source records

The Missing Tender error-definition page could still display its legacy recommendation to “Request the source tender detail.” Added migration `0191` to replace only that unchanged legacy copy with instructions to wait for synchronized POS tender detail or linked payment records, keep the case open, and add a tender only from verified source evidence with authorized approval. Any separately customized error-definition wording is preserved. This extends existing FT-018; no new scenario ID.

Verification: SQLite migration test covers upgrade, downgrade, and preservation of custom wording; Audit Error page interaction suite passed **27 tests** and confirms Missing Tender guidance shows source synchronization rather than an evidence request. Current rendered UI could not be replayed because `localhost:3001` is not running. Alembic reports `0191` as the sole head.

## FT-066: One transaction raises multiple independent audit findings

This covers the business SA-028 interaction without repeating the existing Product-not-found or tender-mismatch cases individually.

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-066 | Load one $50.00 sale with an unknown Product code and only $45.00 tender, while the tender reference and other day controls are valid. Run the audit. | Both Product-not-found and Transaction Out of Balance findings are created for the transaction. A valid tender type must not hide either finding; the control total matches the sale so no unrelated variance is raised. | The in-process reconciliation test created exactly one `SKU_NOT_FOUND` and one `TRAN_OUT_BAL`, with no false `TENDER_NOT_FOUND`. E2E-90 defines the corresponding RTLOG upload with a $50.00 POS control and $45.00 till declaration, then asserts both findings and no Missing Tender or Balancing Variance case. On 12 Dec the E2E-04 and E2E-90 running-app attempts stopped at preflight before reference-data changes or file uploads: the app had no approved Sales Audit rule release and one failed audit job. | Functional and fixture tests passed; the live E2E result is **Blocked**, not passed. The blocker is the current approved-rule release and failed-job state, not the scenario assertion. |

## FT-067: Audit retry waits for approved rules

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-067 | Open the failed-audits queue when a Store Day audit failed with `AuditRulesUnavailable` and no approved Sales Audit rule release is loaded. | The failed job remains visible with its cause. The UI must not offer a futile Retry action; the API must reject a retry until approved rules are restored. Other job kinds that do not depend on audit rules remain retryable. | The failed-job API returned a row blocker, the retry endpoint returned HTTP 409 and left the job failed, and the non-audit retry test remained green. In desktop Chrome at 1440×1000, the row showed “Waiting for approved rules,” the recovery reason, and a link to System Health; no Retry button was shown. | Passed — 11 backend failed-job tests, 31 Store Day page tests, TypeScript, Ruff, Docker rebuild, and live desktop UI verification. |

### 12 December: Finance retries a transient failed audit job

Extended the existing Store Day failed-job interaction coverage with a synthetic desktop replay. Finance opened **Failed audits**, reviewed the Store, business date, job kind, attempt count, and failure reason, then retried once. The job disappeared from the failed list and the empty state confirmed there were no remaining failed audits. The action returned one retry request; no dismiss or skip action was offered. This adds user-flow evidence to the retry behavior, not a new business scenario ID.

Verification: the desktop replay returned HTTP 200 with 0 browser errors, bad responses, or overflow. It used synthetic responses; it did not restart or alter a live audit job. [Failed job](../exports/ui-audit/failed-audit-queue-finance-current-2026-12-12/screens/failed-audit-queue_desktop.png) · [After retry](../exports/ui-audit/failed-audit-queue-finance-current-2026-12-12/screens/failed-audit-queue-recovered_desktop.png) · [route audit](../exports/ui-audit/failed-audit-queue-finance-current-2026-12-12/route-audit.json).

## FT-068: Cases show missing source data without offering an evidence request

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-068 | Open a case whose specialist cannot verify its cause because source data is missing. | The case identifies the missing source data and waits for ERP/source synchronization; it offers no evidence request action or request workflow. | The Product-not-found case showed “Awaiting source data.” Overview, Records & evidence, and Activity & notes contained no request actions or fields, and no evidence-follow-up writes were sent. | Passed — case-detail interaction suite and synthetic desktop replay. No new business scenario ID. |

Verification: synthetic Finance replay on the existing Product-not-found case returned HTTP 200 with 0 browser errors, bad responses, or overflow. The replay checked the three case tabs and confirmed that opening/reviewing the case sent no evidence-follow-up writes. [Case detail](../exports/ui-audit/ft068-no-evidence-request-2026-12-12/case-detail_desktop.png) · [route audit](../exports/ui-audit/ft068-no-evidence-request-2026-12-12/route-audit.json).

### 12 December: Concise Finance recheck guidance

The corrected-detail review card now states its prerequisite in one short line and uses a two-line rationale field. The agent failure banner is also concise: “Agent review unavailable. Automated checks found no cause.” This removes repeated explanation while keeping the Finance rationale and backend readiness gates. The Product-not-found desktop replay returned HTTP 200 with 0 browser errors, bad responses, or overflow; case and recheck interaction tests passed.

### 12 December: Core audit route replay and transaction missing-data fidelity

Replayed nine existing core screens as Finance: Case detail, Store Day list and detail, Transaction list and detail, Audit Trail, Audit Errors list and detail, and Foundation Data. Each route returned HTTP 200 with 0 browser errors, bad responses, or horizontal overflow. This is route-level UI evidence, not a claim that every action on each screen was replayed. The transaction used an existing Shopify order with no item rows; the synthetic API fixture now preserves missing Quantity as unavailable rather than summing an empty list to zero. The rendered page lists Quantity among unavailable fields and shows no zero quantity. Existing transaction detail test passed (68 tests); no new business scenario ID was added. [Route audit](../exports/ui-audit/core-sales-audit-routes-2026-12-12/route-audit.json) · [Store Day detail](../exports/ui-audit/core-sales-audit-routes-2026-12-12/store-days_DEMO-03FDA03599DE54E8_2026-10-01_desktop.png) · [Transaction detail](../exports/ui-audit/core-sales-audit-routes-2026-12-12/transactions_e71bdd99-161e-47c6-9a37-bdc8bbcaf533_desktop.png).

### 12 December: Exception amounts stay consistent across Audit Errors and Cases

The first screenshot replay showed $80.00 in the Audit Errors aggregate for the same case whose exception amount was $20.00. This came from the synthetic route fixture using transaction amount instead of exception amount. The fixture and `UI_AUDIT_VERIFY_AUDIT_ERROR_AMOUNTS` assertion now use the exception amount/exposure; a fresh desktop replay showed $20.00 on the Case, Audit Errors list, and Product-not-found detail, with no $80.00 mismatch. All three routes returned HTTP 200 with 0 browser errors and 0 overflow. This corrects test data, not production behavior, and adds no business scenario. [Case](../exports/ui-audit/audit-error-amount-consistency-2026-12-12/cases_ffbffc55-46ac-458c-a830-1b2c8656b8b5_desktop.png) · [Audit Errors list](../exports/ui-audit/audit-error-amount-consistency-2026-12-12/audit-errors_desktop.png) · [Error detail](../exports/ui-audit/audit-error-amount-consistency-2026-12-12/audit-errors_SKU_NOT_FOUND_desktop.png) · [route audit](../exports/ui-audit/audit-error-amount-consistency-2026-12-12/route-audit.json).

### 12 December: Transaction list and detail workflow regression

Rechecked the existing transaction workflow after the case UI change. Transaction detail uses the transaction ID as the page heading, keeps amount in the supporting facts row, shows the source transaction number separately, and provides a copy-ID action. No new business scenario ID was added.

Verification: transaction list and detail interaction suites **90 passed**; case detail suite **287 passed**; full frontend suite **1,353 passed across 107 files**; TypeScript passed. Live Chrome replay was unavailable because the local frontend and backend were stopped.

## FT-069: Unmatched transaction guidance agrees with reconciliation status

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-069 | Open a transaction whose source-reconciliation status is Unmatched. | The detail page must not imply that the transaction already matches a source counterpart; internal amount checks must be described separately. | Live Chrome showed a contradictory note below the Unmatched badge. Updated it to state that internal amount checks are separate and the transaction has not been matched to a source counterpart. | Passed — transaction detail suite: 68 tests; full frontend suite: 1,353 tests across 107 files; TypeScript and production frontend build passed; rebuilt local frontend and Chrome verified the updated status/note with 0 browser errors. No business data changed. |

Desktop evidence: [transaction detail screenshot](../exports/ui-audit/transaction-unmatched-status-2026-12-12/screens/unmatched_transaction_detail_desktop.png) · [route audit](../exports/ui-audit/transaction-unmatched-status-2026-12-12/route-audit.json).

## FT-070: Automatic investigation limits provider retries after a rate limit

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-070 | During an automatic investigation batch, a specialist receives a provider HTTP 429. | Stop the remaining specialist and lead-model calls for that case; keep deterministic, read-only review active; pause AI for the rest of that batch; record that AI review was deferred on later cases. Do not retry model narration while the batch is paused. | Live Observability showed 429 provider rate-limit failures among the recent investigation runs. Specialist routing now defers remaining specialist reviews after the first 429, the lead call is skipped, and automatic batch state prevents additional model calls for later cases. The batch pause skips optional narration and records an `AI_REVIEW_DEFERRED` event while deterministic case rules remain active. | Passed — all agent tests: 518 passed, 1 skipped; final affected modules: 142 passed; Ruff passed. Backend rebuilt and reported healthy. The 14-day dashboard was inspected read-only; no provider call or business-data mutation was made. |

Observed runtime evidence: [Agents Observability screenshot](../exports/ui-audit/agent-rate-limit-observability-2026-12-12/screens/agents_observability_live_desktop.png) · [route audit](../exports/ui-audit/agent-rate-limit-observability-2026-12-12/route-audit.json). It reported 562 runs, 429 failed, including 268 provider rate limits; this historical dashboard is not a replay of the new batch guard.

## FT-071: Closed Store Day reconciliation respects audit failure state

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-071 | Open a closed Store Day whose latest audit job failed, including when audit rules are unavailable. | The user can see the failure in Rule checks; sales and source reconciliation cannot be launched until the audit failure is addressed, and the disabled action explains why. | The detail page disables “Run sales & source reconciliation” when the current readiness status is “Audit Failed”; the nearby explanation directs the user to Rule checks and provides an Open System Health link. | Passed — Store Day detail interaction suite: 76 tests; TypeScript and `git diff --check` passed. The test attempts to activate the disabled action and confirms no reconciliation POST is sent; it also verifies the System Health link targets `/diagnostics/health`. No business data changed. |

## FT-072: Rate-limited automatic batch explains deferred AI review

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-072 | Open a case affected after an automatic investigation batch hits a provider rate limit. | Activity explains that AI investigation was deferred for this case, deterministic checks remained active, and the user can retry after provider recovery. | `AI_REVIEW_DEFERRED` now has an explicit timeline title and explanation with the rate-limit cause, deterministic-check status, and recovery step. | Passed — case-detail interaction suite: 288 tests; targeted backend rate-limit suite: 11 passed; TypeScript passed. Current desktop Playwright replay as Sales Auditor returned HTTP 200 with 0 browser errors, 0 bad responses, and 0 horizontal overflow. The fixture and all API responses were synthetic; no provider call or business-data mutation occurred. Screenshot: [deferred AI review activity](../exports/ui-audit/agent-rate-limit-case-activity-2026-12-12/screens/cases_163b19fa-cc5f-4834-9371-897f465ec3b6_desktop.png) · [route audit](../exports/ui-audit/agent-rate-limit-case-activity-2026-12-12/route-audit.json). |

## FT-073: Agent approval proposals explain unavailable audit configuration

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-073 | Open the Action Center as Finance while the agent-proposal endpoint returns HTTP 503 because current Sales Audit configuration cannot be verified. | Do not show an empty proposal list as if no work exists. Explain that configuration readiness blocks proposal loading, link to System Health, and retain a retry action. | The Action Center showed the configuration-specific explanation, a **Review System Health** link to `/diagnostics/health`, and **Retry proposals**. The case queue remained available; the link opened System Health, where the missing approved rule release was visible. | Passed — Action Center suite: 32 tests; TypeScript and production frontend build passed. Live desktop replay on port 3001 returned HTTP 200 with 0 browser errors. The proposal endpoint returned the expected 503; no writes were sent. [Action Center](../exports/ui-audit/action-center-live-review-2026-12-12/actions_configuration-block_desktop.png) · [System Health blockers](../exports/ui-audit/action-center-live-review-2026-12-12/action-center-health-blockers_desktop.png). |

## FT-074: Stale-batch recovery respects role permissions

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-074 | Open the Action Center freshness warning as a Sales Auditor, Finance user, and Administrator. | Do not direct a Sales Auditor or Finance user to the IT-only Imports screen. Sales Auditors get an escalation instruction, Finance links to System Health, and Administrators can open Imports. | Sales Auditor saw “Ask Finance or IT to review this batch” with no restricted link; Finance saw **Open System Health**; Administrator saw **Open Imports**. | Passed — Action Center suite: 32 tests, full frontend suite: 1,358 tests across 107 files, TypeScript and production build passed. Live browser replay on port 3001 returned HTTP 200 for all three roles with 0 browser errors and 0 writes. [Sales Auditor](../exports/ui-audit/action-center-live-review-2026-12-12/batch-recovery-sales-auditor_desktop.png) · [Finance](../exports/ui-audit/action-center-live-review-2026-12-12/batch-recovery-finance_desktop.png). |

## FT-075: Needs decision metric opens decision-ready cases

| ID | Scenario | Expected result | Actual result | Result |
| --- | --- | --- | --- | --- |
| FT-075 | As Finance, select **Needs decision** from the Action Center while agent batch proposals are unavailable. | The metric navigates to the decision stage, the count matches the filtered cases, and only cases ready for a human decision appear. | URL and server filter changed to `stage=decision`; the summary and queue both showed 161 cases. The first 50 returned cases were all **In Review** and **Ready for Decision**. The proposal-availability warning remained visible without hiding the manual case queue. Opening the first case preserved its inconclusive finding and source-reference next step; no case decision or mutation was submitted. | Passed — live desktop replay on port 3001 returned HTTP 200 with no browser errors or writes; read-only API response had 161 total items across 4 pages and every first-page row was decision-ready. [Filtered queue](../exports/ui-audit/action-center-live-review-2026-12-12/needs-decision-filter-finance_desktop.png) · [Decision-ready case](../exports/ui-audit/action-center-live-review-2026-12-12/decision-ready-case-finance_desktop.png). |

### 12 December: Core audit queue interaction check

Rechecked the Audit views, Store Day queue, and transaction queue as mounted user flows. The Audit tabs preserve the selected view and filters; the Store Day queue keeps server-side filtering/paging, readiness counts, role-gated actions, and failed-audit retry gating; the transaction queue preserves identifiers, separates reconciliation status from audit cases, and keeps search/sort/paging and retry behavior clear. This extends existing coverage and adds no business scenario ID.

Verification: `vitest run 'app/audit/page.test.tsx' 'app/store-days/page.test.tsx' 'app/transactions/page.test.tsx'` passed **57 tests across 3 files**. This was mounted UI interaction coverage; no live browser session or business data was used.

### 12 December: Agent activity trace uses auditor-readable labels

The rendered agent run drawer exposed internal tool identifiers such as `lookup_item_catalog`, which did not explain the action to a Sales Auditor. The trace and Observability summary now use plain audit actions (for example, “Check Product records”), label missing lookup context as “Source data gaps,” and say “Trigger not recorded” when the run source is absent. Complete/partial/failed lookup outcomes, scope, citations, and inconclusive findings remain visible. This improves existing AG-003 trace coverage; it adds no business scenario.

Verification: `AgentsHub.test.tsx` passed **39 tests**. The desktop Playwright AG-003 replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using intercepted synthetic API data. Screenshot and route audit: [agent trace](../exports/ui-audit/agent-human-readable-trace-2026-12-12/screens/agent-evidence-trace_desktop.png) · [route audit](../exports/ui-audit/agent-human-readable-trace-2026-12-12/route-audit.json).

### 12 December: Turn-limit recovery replay refreshed

Replayed the existing AG-004 failure flow as a Sales Auditor. The run drawer reported the turn-limit stop, did not fabricate turn or token usage, preserved the two completed read-only checks, and linked back to the case. The agent summary and Observability row both showed the failed run.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using synthetic API data. This refreshes existing agent recovery evidence and adds no scenario. [Run detail](../exports/ui-audit/agent-turn-limit-recovery-current-2026-12-12/screens/agent-turn-limit-recovery_desktop.png) · [case recovery](../exports/ui-audit/agent-turn-limit-recovery-current-2026-12-12/screens/agent-turn-limit-case-recovery_desktop.png) · [route audit](../exports/ui-audit/agent-turn-limit-recovery-current-2026-12-12/route-audit.json).

### 12 December: Prompt change and restore approval replay refreshed

Replayed the existing AG-006 governance flow on the current Agents screen. IT Admin, Finance, and Sales Auditor could inspect prompt guidance but had no proposal control. An Administrator's prompt edit stayed pending until a second Administrator approved it; restoring an earlier version also stayed pending until approval and created a new active history version. The first replay stopped on an outdated harness assertion for the prompt guidance sentence; updated the assertion to the current copy and reran successfully.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. API responses were synthetic; no model provider or prompt configuration was changed. This refreshes AG-006 evidence; no scenario was added. [Governance history](../exports/ui-audit/agent-prompt-governance-current-2026-12-12/screens/agent-prompts-two-person-governance_desktop.png) · [route audit](../exports/ui-audit/agent-prompt-governance-current-2026-12-12/route-audit.json).

### 12 December: Agent evaluation evidence refreshed

Replayed AG-005 as Sales Auditor. The selected 90-day period was visible, the notice distinguished historical AI-assisted runs from current provider availability, and all under-five sample sizes were labeled small. The by-issue-type table showed ten Tender mismatch decisions and the 40% acceptance rate that drives the review prompt.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using synthetic evaluation data. This refreshes existing evaluation coverage and adds no scenario. [Evaluation screen](../exports/ui-audit/ag005-current-2026-12-12/screens/agent-evaluation-sample-sizes_desktop.png) · [route audit](../exports/ui-audit/ag005-current-2026-12-12/route-audit.json).

### 12 December: Finance cannot approve an incomplete agent review

Replayed AG-008 as Finance. With transaction detail and Product lookup still missing, the case stayed **Awaiting source data**; the approval action remained disabled and Escalate remained available. The top of the page explains that a fresh transaction audit and Store Day re-total are required before Finance can close. The first replay stopped on a stale harness phrase (“source evidence is complete”); updated it to the UI's current source-data wording and reran successfully.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using synthetic API data. No approval, case change, or source sync was performed. This refreshes AG-008 evidence; no scenario was added. [Finance gate](../exports/ui-audit/ag008-current-2026-12-12/screens/agent-incomplete-evidence-decision-gate_desktop.png) · [route audit](../exports/ui-audit/ag008-current-2026-12-12/route-audit.json).

### 12 December: Conflicting specialist findings require auditor resolution

Replayed AG-009 as Sales Auditor. The conflict kept approval disabled and Finance-only override separate. The Sales Auditor had to enter a rationale and select a cited finding before the case moved to Ready for Decision. Payment authorization and settlement gaps remained visible as unavailable; the case did not claim they were checked.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using synthetic API data. No Finance approval or live source lookup occurred. This refreshes AG-009 evidence; no scenario was added. [Conflict gate](../exports/ui-audit/ag009-current-2026-12-12/screens/ag-009-conflict-blocks-decision_desktop.png) · [resolution](../exports/ui-audit/ag009-current-2026-12-12/screens/ag-009-cited-conflict-resolution_desktop.png) · [citations](../exports/ui-audit/ag009-current-2026-12-12/screens/ag-009-specialist-citations_desktop.png) · [route audit](../exports/ui-audit/ag009-current-2026-12-12/route-audit.json).

### 12 December: Store Day Agent leaves an incomplete close open

Replayed AG-010 on the current Store Day screen. The activity table showed totals version 1, the Net Sales value of $100.00 and the $1.00 rule threshold, followed by the exact missing source boundary: POS Day Close from register R2. Operational close remained not ready and closure requests remained at zero.

Verification: desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** using synthetic totals and source-control data. This refreshes existing Store Day Agent coverage; no scenario was added. [Closure activity](../exports/ui-audit/ag010-current-2026-12-12/screens/store-day-agent-missing-boundary_desktop.png) · [route audit](../exports/ui-audit/ag010-current-2026-12-12/route-audit.json).

### 12 December: Full frontend and core desktop route regression

The full frontend interaction suite passed **1,354 tests across 107 files**. A desktop Playwright sweep then covered **40 current non-report routes** with synthetic API responses: 40 HTTP 200, 0 browser errors, and 0 horizontal overflow. Because the default sweep fixture had no transaction detail, opened the existing balanced split-tender transaction separately: its ID is the page title, the $20.00 item total balances, and $12.00 Card plus $8.00 Cash matches the paid amount; the linked $12.00 Processor capture is matched to Card only.

Verification: the separate Transaction Detail route returned HTTP 200 with 0 browser errors and no overflow. No source data or business records were changed. The 40-route sweep excludes Reports and does not claim live provider, POS, or ERP integration. Evidence: [40-route audit](../exports/ui-audit/core-desktop-route-sweep-2026-12-12/route-audit.json) · [split-tender transaction](../exports/ui-audit/transaction-detail-split-tender-current-2026-12-12/screens/transactions_DEMO-TX-SPLIT-001_desktop.png) · [transaction route audit](../exports/ui-audit/transaction-detail-split-tender-current-2026-12-12/route-audit.json).

### 12 December: Sales Auditor core route and transaction-detail pass

Replayed 20 core routes allowed to Sales Auditor with the Sales Auditor profile active. Cases, audit-error guidance, Store Day, correction, transaction, and Agent screens all loaded under that role. The split-tender transaction detail also rendered as Sales Auditor with the same balanced amounts, linked Processor capture, and close-gated audit refresh.

Verification: the 20-route role sweep returned HTTP 200 throughout, with 0 browser errors, 0 bad responses, and 0 overflow. The separate transaction detail returned HTTP 200 with 0 errors and no overflow. APIs were synthetic; no corrections, approvals, or source records were changed. Evidence: [Sales Auditor route audit](../exports/ui-audit/sales-auditor-core-desktop-sweep-2026-12-12/route-audit.json) · [Sales Auditor transaction](../exports/ui-audit/sales-auditor-transaction-detail-2026-12-12/screens/transactions_DEMO-TX-SPLIT-001_desktop.png) · [transaction audit](../exports/ui-audit/sales-auditor-transaction-detail-2026-12-12/route-audit.json).

### 12 December: Case assistant does not assume an unverified cause

The AG-007 desktop replay showed a mismatch: an inconclusive Product case's assistant greeting said it could explain “why it happened” and offered “Why did this happen?” as a suggested prompt. Changed the greeting to summarize available evidence, identify what remains unverified, and outline next steps. Case-specific suggested questions now ask what the evidence shows, what remains unverified, and what to do next. The general greeting was shortened and states that the assistant cannot approve or change records.

Verification: `Chat.test.tsx` passed **2 tests** and TypeScript passed. Replayed the case-scoped assistant flow on desktop with synthetic responses; case context remained locked, the citation linked to the selected case, and transient failure/retry kept the same case context. HTTP 200, 0 browser errors, 0 bad responses, and 0 horizontal overflow. This is an AG-007 UI improvement, not a new scenario. [Case assistant](../exports/ui-audit/ag007-assistant-current-2026-12-12/screens/ag-007-case-answer-and-citation_desktop.png) · [retry flow](../exports/ui-audit/ag007-assistant-current-2026-12-12/screens/ag-007-retry-recovery_desktop.png) · [route audit](../exports/ui-audit/ag007-assistant-current-2026-12-12/route-audit.json).

### 12 December: SA-039 case reassignment and owner visibility

Replayed the existing Case reassignment flow as Sales Auditor: selected a case owned by Alice, searched for another verified auditor, recovered from a failed assignee lookup without retaining stale results, reassigned it to Marcus, and confirmed the queue refreshed with the new owner. The desktop screenshot exposed the owner email being ellipsized in the table. Widened the Owner column while preserving the Evidence and Exposure headings, and let long owner identifiers wrap so the full assignee is visible without hover. The case Activity timeline now explains the existing `CASE_UPDATED` event with the previous and new owner instead of the generic “Assign case …” text; the audit record remains the source of both values.

Verification: Action Center interaction suite **30/30 passed**; Case Detail suite **289/289 passed**; the full frontend suite **1,355/1,355 passed across 107 files**; backend case timeline suite **11/11 passed**; Ruff and TypeScript passed. The final desktop replay returned HTTP 200, 0 browser errors, 0 bad responses, and 0 horizontal overflow, and showed the owner change in the active Activity timeline. All API responses were synthetic; no live case data changed. This extends SA-039 and adds no scenario ID. [Reassignment queue screenshot](../exports/ui-audit/sa039-case-reassignment-2026-12-12/screens/sa-039-case-reassignment_desktop.png) · [assignment Activity screenshot](../exports/ui-audit/sa039-case-reassignment-2026-12-12/screens/sa-039-case-assignment-activity_desktop.png) · [route audit](../exports/ui-audit/sa039-case-reassignment-2026-12-12/route-audit.json).

### 13 December: AG-003 partial lookup and source-read failure desktop replay

Replayed the existing incomplete-evidence trace on the current Agents screen as Sales Auditor. The run drawer distinguishes a completed agent run from its evidence outcomes: the finding is described as an **Unverified possibility**, the Product lookup is labeled **Partial result**, and the source-record read is **Failed** with an explicit note that no evidence was used. It identifies the missing complete POS receipt payload and preserves the transaction/source citations. This refreshes the rendered evidence for the already-tested AG-003 behavior; no new scenario was added.

Verification: `AgentsHub.test.tsx` has **39 interaction tests**; the full frontend suite passed **1,387 tests across 108 files** with TypeScript. The 1440×1000 Sales Auditor desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. API data were synthetic; no agent provider or POS source was called. [Current partial evidence trace](../exports/ui-audit/ag003-current-trace-review-2026-12-13/screens/agent-evidence-trace_desktop.png) · [route audit](../exports/ui-audit/ag003-current-trace-review-2026-12-13/route-audit.json).

### 12 December: Finance records a Store Day variance explanation

Replayed the existing $105 calculated / $100 declared total scenario as Finance. The user had to enter a reason before saving; the total row then retained its $5 variance and showed the explanation inline, while Store Day remained out of balance with one unresolved total. The Total audit trail drill-through preserved Store, date, total, and level filters. Screenshot review showed that the separate bank-settlement panel preceded Store Day readiness, pushing the audit status lower on the page. Moved the Finance-only panel below the Status card and added an order assertion, while keeping the panel visible and its action unchanged. This extends the existing Store Day variance UI scenario and adds no business scenario ID.

Verification: the Store Day detail interaction suite passed **76 tests** with TypeScript, and the full frontend suite passed **1,355 tests across 107 files**. Desktop Playwright returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow** at 1440×1000. Synthetic API data only; no live variance was changed. [Saved explanation](../exports/ui-audit/store-day-variance-flow-finance-current-2026-12-12/screens/variance-explanation-saved_desktop.png) · [route audit](../exports/ui-audit/store-day-variance-flow-finance-current-2026-12-12/route-audit.json).

### 12 December: Store Day queue filters work in the desktop flow

Replayed the existing Store Day queue as Finance at 1440×1000. Expanded More filters, confirmed the four independent filter controls were visible, selected **Central review pending** (the display label for `HQ Errors Pending`), and verified that the queue sent the audit-status filter to the server. Clear filters removed the selected status. The screenshot review showed all readiness columns and the filter controls without horizontal overflow. This extends existing Store Day queue coverage and adds no business scenario ID.

Verification: the current full frontend suite passed **1,356 tests across 107 files**, including TypeScript. The synthetic desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. No live Store Day or audit data changed. [Expanded filters](../exports/ui-audit/store-day-queue-filters-current-2026-12-12/screens/store-day-queue-filters_desktop.png) · [route audit](../exports/ui-audit/store-day-queue-filters-current-2026-12-12/route-audit.json).

### 12 December: Transaction queue currency placeholder is unambiguous

Reviewed the populated transaction queue with a CAD transaction. The empty Currency filter showed `USD`, which could be mistaken for an active USD filter even though the queue row was CAD and net sales correctly required an explicit currency selection. Changed the placeholder to `ISO code` and added an assertion that the field stays empty in the mixed-currency queue. This is a UX correction to existing transaction filtering, not a new scenario.

Verification: transaction queue suite passed **22 tests**, TypeScript passed, and the synthetic Finance desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. The replay selected CAD, confirmed the net updated to **CA$80.00** and one row matched, then cleared the filter and restored the “Select currency to show net” prompt. Screenshot review confirms the selected CAD amount and `ISO code` filter are visible together. No transaction data changed. [Populated CAD queue](../exports/ui-audit/transaction-queue-populated-cad-desktop-current-2026-12-12/screens/transactions_desktop.png) · [CAD filter in use](../exports/ui-audit/transaction-queue-populated-cad-desktop-current-2026-12-12/screens/transaction-queue-currency-filter_desktop.png) · [route audit](../exports/ui-audit/transaction-queue-populated-cad-desktop-current-2026-12-12/route-audit.json).

### 12 December: Sales Audit role model does not add an Internal Auditor role

Compared the app's role registry and assignment rules with Oracle Retail Sales Audit Security Guide, 24.0.101.0. Nimbus assigns Finance, IT Admin, and Sales Auditor as business roles; Ontology Studio administrators remain separately authoritative, and Viewer is the default when no business role is assigned. The app has no `Internal Auditor` role. Oracle's documented defaults are Sales Audit Application Administrator, Sales Audit Analyst, Sales Audit Manager, and Financial Manager; it documents no Internal Auditor role. Sales Auditor aligns with the Analyst responsibilities, Finance with Financial Manager, and IT Admin/platform Administrator with application administration. The app does not create a separate Manager role; supervisor-only workload management or rule governance would need explicit permissions if that becomes a product requirement.

Verification: the role-registry regression assertion and backend access/assignment suites passed **32 tests**. A follow-up review found that the access-page negative assertion matched “Internal Audit” but not “Internal Auditor”; it now checks the exact unsupported label. The access-page UI test passed. No user assignments or access settings were changed. Oracle reference: [Roles Provided at Initial Setup](https://docs.oracle.com/en/industries/retail/retail-merchandising-foundation-cloud/24.0.101.0/roisg/roles1.htm).

### 12 December: Finance decision recovers from unavailable Sales Audit configuration

Extended the existing Finance manual-review decision flow. When the decision API rejects approval because Sales Audit configuration cannot be verified, the case now states that the decision was not recorded, provides a direct System Health link, and retains the auditor's rationale. The user can retry after configuration is restored. This improves the existing approval recovery path; it adds no business scenario ID.

Verification: the case-detail interaction suite passed **289 tests**. The approval test simulated a configuration HTTP 503, confirmed no success state was shown, checked that the rationale remained, and retried successfully. TypeScript passed. The desktop Playwright replay on the duplicate-order fixture returned HTTP 200 with **0 browser errors and 0 overflow**; it showed the inline failure, System Health link, preserved rationale, then completed the successful retry. The expected simulated 503 is excluded from console-error counting and asserted by the harness. [Failure recovery](../exports/ui-audit/finance-config-failure-duplicate-recovery-current-2026-12-12/screens/decision-config-unavailable_desktop.png) · [route audit](../exports/ui-audit/finance-config-failure-duplicate-recovery-current-2026-12-12/route-audit.json). All API data were synthetic; no live case decision or other business data was submitted.

### 12 December: Tender reference finding shows its complete rationale

Replayed the existing tender-reference-timing case as a Sales Auditor. The finding reported that the Tender is active in the current reference data, while clearly stating that missing reference history and effective dates mean its validity at sale time is unverified. The overview had previously truncated that rationale at 280 characters, cutting off the key uncertainty. It now displays the complete rationale inline; no disclosure or extra click is needed. This extends existing Tender-not-found agent coverage and adds no business scenario ID.

Verification: the full frontend suite passed **1,358 tests across 107 files**, including assertions that long historical Product rationales remain complete while the finding stays marked unverified. The synthetic desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The rendered finding screenshot shows the full sale-date caveat: [Tender timing finding](../exports/ui-audit/tender-reference-agent-case-current-2026-12-12/screens/tender-reference-timing-finding.png) · [route audit](../exports/ui-audit/tender-reference-agent-case-current-2026-12-12/route-audit.json). No source data, case, or reference record changed.

### 12 December: GL variance is excluded from Sales Audit demo foundation data

Removed the demo Store reference “General ledger variance.” It implied Sales Audit owns Finance reconciliation, while the product boundary is to export audited totals to Finance and leave ledger posting and variance review there. A regression assertion now prevents that GL variance row from returning to the demo ERP-synced foundation dataset. The foundation seed lifecycle test passed (**1 passed**); no live foundation data were changed.

### 12 December: Store Day source-boundary shortcut reaches its records

Extended the existing AG-010 missing POS Day Close review. Corrected the synthetic readiness response to match backend rules: clean audit plus complete transaction controls means **Sales Audit Complete**, while the missing register close still leaves operational close open. As Finance, verified those two states separately, opened Closure, and confirmed the Agent activity identifies register R2 and the exact missing close event. The Store Day readiness table’s existing **Review source controls** action opened Import / Export and showed both the Source control totals and Import log tables. The boundary row now links to Register Events filtered to this Store Day, register R2 and Day Close. The zero-result view keeps the Store and Day Close filters visibly selected even though its facets contain no matching event; the Store field was widened so its full ID is readable. No source data or closure state was changed.

Verification: Store Day and Register Events interaction suites **89/89 passed**; full `npm test` passed TypeScript and **1,359 tests across 107 files**. Prettier, `node --check scripts/ui_audit_playwright.cjs`, and `git diff --check` passed. Synthetic desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The replay validated the missing-close blocker, source tables, scoped event request, and visibly retained filters in the zero-result state. [Closure blocker](../exports/ui-audit/store-day-agent-source-controls-current-2026-12-12/screens/store-day-agent-missing-boundary_desktop.png) · [Source controls and import log](../exports/ui-audit/store-day-agent-source-controls-current-2026-12-12/screens/store-day-agent-source-controls_desktop.png) · [Filtered Register Events](../exports/ui-audit/store-day-agent-source-controls-current-2026-12-12/screens/store-day-agent-register-events_desktop.png) · [route audit](../exports/ui-audit/store-day-agent-source-controls-current-2026-12-12/route-audit.json).

### 12 December: Current-worktree audit continuation

Re-ran the existing UI and agent checks against the current worktree; no duplicate business scenario was added. The full frontend suite passed **1,359 tests across 107 files**, the agent suite passed **518 tests with 1 skipped**, and the E2E harness unit checks passed **19 tests**. TypeScript, the production build, and the design-system check passed. Current desktop screenshots were reviewed for the Product-not-found case and transaction detail; missing transaction/Product source inputs and the transaction's exception amount remain visible, and the detail page uses the transaction ID as its title. The app could not be rendered afresh: ports 3001, 3100, and 8001 refused connections, and the production frontend server could not bind locally (`EPERM`). Therefore this checkpoint does not claim a live browser pass or a new visual change; the running-app user journey remains unverified until the local services are available.

Follow-up on the corrected-detail Finance action: targeted server tests verified that incomplete lineage, unsettled detail findings, or missing/stale current totals block closure; the case UI retains the entered rationale and surfaces a rejected recheck reason. The focused pass was **12 backend tests** and **293 case-detail/component tests**. The UI hint describes prerequisites, but the button itself gates on rationale; server validation remains authoritative. No change to the review flow was made in this check.

### 12 December: Admin page visibility workflow receives interaction coverage

The route inventory showed that `/settings/admin` had no page-level interaction suite. Added user-facing coverage for the protected Admin screen staying always on, toggling a module and showing the pending unsaved state, requiring a reason before saving the selected hidden pages, applying the saved result, and handling an IT Admin API denial without exposing a save action. This closes a UI test gap and adds no Sales Audit business scenario.

Verification: `components/settings/AdminConfig.test.tsx` passed **3 tests**; the full `npm test` passed TypeScript and **1,362 tests across 108 files**. The production build passed. A 1440×1000 Chromium replay of `/settings/admin` passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. It exercised the protected screen, unsaved module toggle, reason-required save, and saved state using synthetic API responses; no application configuration or business data was changed. Screenshots: [unsaved change](../exports/ui-audit/admin-visibility-flow-current-2026-12-12/screens/admin-visibility-unsaved_desktop.png) · [saved state](../exports/ui-audit/admin-visibility-flow-current-2026-12-12/screens/admin-visibility-saved_desktop.png) · [route audit](../exports/ui-audit/admin-visibility-flow-current-2026-12-12/route-audit.json). Prettier and `git diff --check` passed.

### 12 December: Shopify EOD case title uses standard acronym casing

The desktop case screen rendered “Shopify eod total mismatch” in its heading and table, although this code is presented elsewhere as EOD. The shared humanizer now preserves EOD capitalization, with regressions for the helper and case-header formatter. Rebuilt and restarted only the local frontend container, then replayed the same Finance case route. The visible title and exception row both read **Shopify EOD total mismatch**. The page separately shows that the agent was unavailable and recommends Manual Review escalation; “Ready for decision” here gates a human decision on that escalation, not a claim that the cause was established.

Verification: humanizer tests **16 passed**, case-header regression **1 passed**, access-page role regression **1 passed**, and the full `npm test` passed TypeScript plus **1,364 tests across 108 files**. The rebuilt production frontend passed its Next.js build. Desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshot: [corrected case title](../exports/ui-audit/eod-title-normalization-current-2026-12-12/screens/cases_ffbffc55-46ac-458c-a830-1b2c8656b8b5_desktop.png) · [route audit](../exports/ui-audit/eod-title-normalization-current-2026-12-12/route-audit.json). API responses were synthetic; no business decision or source data changed.

### 12 December: Duplicate case review keeps uncertain sales and source gaps visible

Refreshed the stale duplicate-case desktop artifact, which still showed the retired “Request missing evidence” action and outdated guidance. The current Finance view lists both candidate transactions with their source IDs, amounts, payment references, and available tender details; it keeps the case in **Awaiting source data**, identifies missing Payment authorization and Settlement status, and blocks approval. The review focus is to confirm which sale belongs in the Store Day total. No evidence-request action appears. Updated the desktop harness to assert the current agent-unavailable message and review focus instead of the retired wording; the existing duplicate evidence and Sales Audit boundary assertions remain in place. This refreshes existing duplicate coverage and adds no scenario ID.

Verification: the synthetic 1440×1000 Chromium replay passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. It verified both transaction/source ID links, candidate amounts/payment references, both authorization references, the 33% evidence completeness, the two missing evidence categories, and absence of the request-evidence button. Screenshots: [candidate evidence](../exports/ui-audit/duplicate-case-agent-review-desktop-current/screens/duplicate-candidate-evidence_desktop.png) · [blocked overview](../exports/ui-audit/duplicate-case-agent-review-desktop-current/screens/duplicate-evidence-gap-overview_desktop.png) · [route audit](../exports/ui-audit/duplicate-case-agent-review-desktop-current/route-audit.json). No live case or source data changed.

### 12 December: Controls directs users to actionable System Health status

When the approved Sales Audit rules endpoint is unavailable, the Controls page now explains the impact in user language and links directly to System Health, without showing the backend exception class. Followed that link in the running desktop app and confirmed the health page settled with its diagnostic data loaded. The health view surfaced the current release, feed, audit-job, backlog, and Store Day total conditions. This was a read-only check: no refresh, retry, configuration, source data, or integration changes were made.

Verification: Controls interaction suite **5 passed**; full `npm test` passed TypeScript and **1,365 tests across 108 files**; production build passed. Live browser check: Controls route HTTP 200, rules request HTTP 503 as expected, **0 page errors**; health route and data requests HTTP 200, **0 page errors**. Screenshots: [Controls unavailable state](../exports/ui-audit/controls-live-readiness-2026-12-12.png) · [settled System Health page](../exports/ui-audit/controls-live-readiness-system-health-2026-12-12.png). No business records or system configuration changed.

### 12 December: Cross-surface regression checkpoint

Re-ran the current frontend user-interaction and component suites after the UI and agent workflow changes. TypeScript and all **1,365 tests across 108 files** passed. The E2E harness unit suite also passed **28 tests**, covering readiness preflight, Store Day candidate selection, return/Product lineage, evidence requirements, role defaults, and distinct blocked/failed outcomes. The business scenario ledger check confirmed **50 unique scenario IDs** and 166 local references, with shared test references reported for review rather than counted as new scenarios. No business scenario or live data was added.

A live browser replay was unavailable at this checkpoint: ports 3001, 3100, and 8001 refused connections. This records automated coverage only; it is not a live UI or running-app E2E pass.

### 12 December: Agent evidence and decision regression checkpoint

Ran the full agent service test package plus the Store Day agent and case specialist timeline tests. **556 passed, 1 skipped**. The skipped case is the PostgreSQL-only tender evidence test; `ZETSA_TEST_POSTGRES_URL` is not configured. These tests exercise agent tool evidence, investigation narratives and failures, specialist outputs, policy/approval boundaries, batch handling, observability, Store Day decisions, and the case activity timeline. No model provider, live data, or external service was used.

Re-ran the same focused suite against the current worktree: **556 passed, 1 skipped** in 102.51 seconds. The PostgreSQL-only tender evidence test remains skipped because `ZETSA_TEST_POSTGRES_URL` is not set; SQLite date-adapter deprecation warnings remain.

### 12 December: Agent hypotheses lead with their evidence status

Desktop review of the Agent Runs drawer found that a hypothesis cause was shown before its `inconclusive` verdict, making an unverified possibility read like a finding. The Agent Runs and Agent Activity views now lead with a plain status label (for example, **“Unverified possibility: Product absence from applied snapshot”**) before the cause and reasoning. This keeps the proposed cause, explanation, source gaps, citations, and lookup outcomes visible while making the degree of support clear at first glance.

Verification: regression checks were first observed failing on the old wording, then the focused Agent Runs and Agent Activity suites passed **53/53**; TypeScript passed; the full frontend suite passed **1,365 tests across 108 files**. The synthetic Chromium audit covered **50 routes**, including the detailed Agent run trace, with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshot: [status-first agent finding and evidence trace](../exports/ui-audit/agent-hypothesis-status-2026-12-12/screens/agent-evidence-trace_desktop.png) · [route audit](../exports/ui-audit/agent-hypothesis-status-2026-12-12/route-audit.json). No business data or external service was changed.

### 12 December: Valid split-tender transaction carries into Store Day totals

Extended the existing SA-001 desktop flow from the transaction row through the linked Store Day. Finance saw the transaction ID, matched $12.00 card capture and $8.00 cash tender, balanced $20.00 transaction amount, and no audit case. On the linked Store Day, the Net Sales row showed calculated and declared **$20.00** with **Balanced** variance, while line data quality remained **Provisional**. The status card separately explained that Sales Audit is still in progress because no source control total arrived, and the close boundary is waiting for the source close event. This prevents a balanced transaction or total from being mistaken for a complete, closable Store Day. It extends SA-001 and adds no scenario ID.

Verification: synthetic 1440×1000 Chromium walkthrough passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. It asserted the linked Store Day, matching calculated/declared values, provisional state, missing-control status, and close boundary. Screenshots: [transaction review](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/screens/sa-001-valid-split-sale_desktop.png) · [Store Day status](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/screens/sa-001-valid-sale-store-day_desktop.png) · [Store Day totals](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/screens/sa-001-valid-sale-store-day-totals_desktop.png) · [route audit](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/route-audit.json). All API responses were synthetic; no live transaction or Store Day changed.

### 12 December: Independent transaction findings retain separate close impact

Extended FT-066's desktop coverage with two findings on one transaction: the Product finding is resolved and has no audit hold, while the independent Tender-not-found finding remains open and holds audit completion. The transaction still shows an exception state, keeps the $8.00 exposure and tender source row visible, and does not imply that resolving one case clears its sibling. Updated the synthetic browser harness to fail when this requested detail-page check is skipped; route-list navigation alone no longer counts as a pass. This extends FT-066 and adds no scenario ID.

Verification: direct 1440×1000 Finance Chromium replay on transaction detail passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The harness asserted both cases, their independent hold states, transaction exception status, source tender references, and the visible Product guidance. Screenshot: [independent finding states](../exports/ui-audit/ft066-independent-findings-2026-12-12/screens/independent-transaction-findings.png) · [route audit](../exports/ui-audit/ft066-independent-findings-2026-12-12/route-audit.json). API data was synthetic; no live case or transaction changed. The separately documented live audit attempt remains blocked before writes by the missing approved rule release and failed audit job.

### 12 December: Store Day Totals summary avoids duplicate counts

On the existing SA-001 balanced split-tender Store Day, the Totals tab repeated its total count in the tab, a metric card, the all-totals filter, and each selected group heading. Removed the duplicate total-count card, kept the out-of-balance count in the metric summary, renamed the filters **All totals** and **Out of balance only**, and replaced the empty largest-variance value **None** with **No variance**. The full Net Sales row, calculated and declared amounts, Balanced variance, and Provisional line-data status remain visible. This is a Totals-tab UX refinement to SA-001, not a new business scenario.

Verification: the new component interaction regression failed against the old repeated labels, then the Store Day detail suite passed **77/77**. The full frontend suite passed **1,366 tests across 108 files**; TypeScript passed. The refreshed existing 1440×1000 Chromium replay followed the transaction link to its Store Day Totals tab, returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**, and showed the named filters and intact $20.00 Balanced / Provisional row. A deliberate route-only replay that skipped the linked Store Day was rejected by the new fail-closed guard. Screenshot: [Store Day Totals](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/screens/sa-001-valid-sale-store-day-totals_desktop.png) · [route audit](../exports/ui-audit/sa001-clean-sale-store-day-2026-12-12/route-audit.json). Synthetic API data only; no live Store Day was changed.

### 12 December: Finance proposal review follows citations into case records

Extended the existing agent-proposal approval flow to follow **Review evidence** into the linked case before Finance decides. The synthetic browser fixture now returns the cited POS and Processor source rows, including their source record IDs, amounts, shared payment reference, and the Processor next-cycle settlement date. The browser harness asserts both citations are present in the Records view, then returns to Action Center for the existing approval step. This corrects test-fixture completeness and extends existing approval coverage; it adds no business scenario ID.

Verification: the current frontend suite passed **1,366 tests across 108 files**, including TypeScript; E2E harness unit checks passed **19/19**; script syntax, formatting, and `git diff --check` passed. A 1440×1000 Finance Chromium replay on port 3001 passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The harness opened the case from the proposal, asserted both cited source records, matching amounts and payment reference, followed the Processor record to its transaction and original payload, and verified the displayed **Settled next cycle** status, cutoff time, and 2 October settlement time. It then returned to Action Center and verified the one-case approval result and submitted case ID. Screenshots: [proposal evidence](../exports/ui-audit/finance-agent-proposal-evidence-2026-12-12/screens/finance-agent-proposal-evidence_desktop.png) · [linked case records](../exports/ui-audit/finance-agent-proposal-evidence-2026-12-12/screens/finance-agent-proposal-case-evidence_desktop.png) · [original Processor payload](../exports/ui-audit/finance-agent-proposal-evidence-2026-12-12/screens/finance-agent-proposal-original-source-payload_desktop.png) · [approval result](../exports/ui-audit/finance-agent-proposal-evidence-2026-12-12/screens/finance-agent-proposal-approved-open_desktop.png) · [route audit](../exports/ui-audit/finance-agent-proposal-evidence-2026-12-12/route-audit.json). API responses were synthetic; no live case or business data changed.

As a Sales Auditor, the Action Center did not call the Finance-only proposal endpoint or show proposal approval controls. The route returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. This exercises the role boundary on the same workflow and adds no business scenario. [Sales Auditor view](../exports/ui-audit/agent-proposal-sales-auditor-gate-2026-12-12/screens/actions_desktop.png) · [route audit](../exports/ui-audit/agent-proposal-sales-auditor-gate-2026-12-12/route-audit.json).

### 12 December: Current core desktop route and transaction-to-Store-Day regression pass

Replayed the selected desktop routes for Command Center, Action Center, case queue/detail, Store Day queue, transaction queue, imports, register events, corrections, totals, Foundation data, Agents, Diagnostics, audit errors, access, and control settings. All **22 selected routes** returned HTTP 200 with **0 browser errors and 0 horizontal overflow**; reports were excluded. The default no-source case fixture does not generate a transaction-detail route, so the existing SA-001 split-tender flow was replayed separately: the transaction ID was the detail-page title, its $20.00 total balanced across $12.00 card and $8.00 cash, it opened the matching Store Day, and Net Sales showed $20.00 calculated and declared while remaining provisional because the control total and close event were absent. This is a regression replay of SA-001, not a new scenario.

Verification artifacts: [22-route audit](../exports/ui-audit/core-routes-current-2026-12-12/route-audit.json) · [SA-001 transaction](../exports/ui-audit/sa001-valid-sale-current-2026-12-12/screens/sa-001-valid-split-sale_desktop.png) · [linked Store Day totals](../exports/ui-audit/sa001-valid-sale-current-2026-12-12/screens/sa-001-valid-sale-store-day-totals_desktop.png) · [transaction-to-Store-Day route audit](../exports/ui-audit/sa001-valid-sale-current-2026-12-12/route-audit.json). All API data were synthetic; no live transaction or Store Day was changed.

### 12 December: IT import upload exposes every section on desktop

The IT Imports page had ten sections, but its one-line horizontal tab strip clipped **Promotions** and **Demo tools** without a visible scroll cue. Changed the section tabs to wrap into multiple rows and added a regression that checks all IT-only sections are present. Replayed the existing two-store CSV flow: IT selected a file, reviewed the parsed preview, confirmed ingestion, and saw 2 source records archived, 2 transactions audited across stores S1 and S2, and 1 case requiring review. The result directs IT to Sales Audit or Finance instead of linking to a case page IT cannot access. This extends multi-store audit processing coverage and adds no business scenario ID.

Verification: the full frontend suite passed **1,366 tests across 108 files**, including TypeScript; the import route test suite passed within that run, and the design-system check passed. A 1440×1000 IT Admin Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; a browser assertion checked every tab stayed inside the desktop tablist. Screenshot: [all Import sections visible with audit results](../exports/ui-audit/imports-multi-store-tabs-wrapped-2026-12-12/screens/imports-multi-store-audit_desktop.png) · [route audit](../exports/ui-audit/imports-multi-store-tabs-wrapped-2026-12-12/route-audit.json). API calls were synthetic and intercepted; no records were ingested into the live application.

### 12 December: Paid-out correction explains role ownership

Extended existing FT-014 paid-out missing-reason coverage. The Sales Auditor can review the register event but cannot propose a source-event correction; the panel now says that Finance or IT Admin must propose it and a different Finance reviewer must approve it. Added a regression assertion for that role-specific guidance and for the absence of proposal controls for Sales Auditors. Finance maker flow and separate Finance reviewer approval remain covered by the desktop walkthrough. No new business scenario ID.

Verification: EventContext suite **13 passed**, design-system check passed. Two synthetic 1440×1000 Finance Chromium flows on port 3001 passed: proposal and independent approval, each HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshots and route audits: [Finance proposal](../exports/ui-audit/paidout-correction-proposal-finance-2026-12-12/) · [independent review](../exports/ui-audit/paidout-correction-review-finance-2026-12-12/). No live register event was changed.

### 12 December: Store Day Agent close is supported by current controls and totals

Extended the existing E2E-01 clean-day scenario's desktop evidence. Finance now sees the Store Day Agent close only in a fixture with a processed POS control total, a current calculated/declared $20.00 Net Sales total, complete audit status, and a received POS Day Close event. The Closure tab shows the request as approved by the Store Day Agent and states the evidence basis. The first replay revealed that the old synthetic fixture could display a successful close with no controls or calculated totals, and that the browser harness silently skipped the close assertions for a path-overridden detail route. The fixture now includes its missing evidence, and the harness fails if the detail-page assertions do not run. This strengthens E2E-01 coverage without creating a scenario ID or changing app data.

Verification: the 1440×1000 Finance Chromium replay passed on port 3001 with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. It asserted the $20.00 calculated/declared total, complete controls, **Sales audit complete**, approved automatic close request, Store Day Agent actor, and current totals version. Screenshots: [Store Day status](../exports/ui-audit/store-day-agent-success-close-2026-12-12/screens/store-day-agent-close-evidence_desktop.png) · [approval evidence card](../exports/ui-audit/store-day-agent-success-close-2026-12-12/screens/store-day-agent-approved-close-request_desktop.png) · [route audit](../exports/ui-audit/store-day-agent-success-close-2026-12-12/route-audit.json). All API data were synthetic; no live Store Day was changed.

### 12 December: Missing POS source keeps Store Day open

Extended the existing FT-001 / E2E-89 missing-POS-source scenario with a Finance desktop walkthrough. With no POS transactions or control totals, the Store Day remains open; the source-close boundary is waiting, the source-control table is empty, and the selected date appears as **Unaudited** in Store Status History. The Rule checks row now says **Provisional** and links to source controls instead of implying a clean audit before the feed arrives. Finance can review close readiness, which identifies the missing POS close event and exposes neither a close request nor an evidence-basis form. This updates existing scenario coverage and adds no scenario ID.

Verification: Store Day detail suite **78 passed**; full frontend `npm test` passed TypeScript and **1,368 tests across 108 files**; design-system check passed. The synthetic 1440×1000 Chromium walkthrough returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; it followed the source-controls link, verified there were no imported transactions or controls, checked the selected day’s **Unaudited** history row, and opened the blocked close-readiness panel. Screenshots: [Store Day readiness](../exports/ui-audit/store-day-missing-pos-source-ui-2026-12-12/screens/store-day-source-intake-readiness_desktop.png) · [empty source-control table](../exports/ui-audit/store-day-missing-pos-source-ui-2026-12-12/screens/store-day-source-controls_desktop.png) · [blocked close gate](../exports/ui-audit/store-day-missing-pos-source-ui-2026-12-12/screens/store-day-source-intake-close-gate_desktop.png) · [route audit](../exports/ui-audit/store-day-missing-pos-source-ui-2026-12-12/route-audit.json). All API calls were synthetic; no live Store Day data changed. The separate E2E-89 upload/audit replay remains blocked before writes by the missing approved rule release and failed audit job.

### 12 December: Cash Office actions and role boundaries work in the desktop UI

Replayed Finance's cash declaration, over/short calculation, and banked-deposit flow. The Cash Office page now uses a concise Finance description; Sales Auditors see a review-only description that matches their permissions. The Finance flow confirmed declared cash plus paid-outs and safe drops, a balanced $75.00 bank deposit, and separate USD/EUR summaries with mixed-currency totals marked **Not comparable**. The first synthetic screenshot exposed an incomplete position API mock that rendered `NaN`; the mock now returns zeroes before a declaration and calculated values after each action, with an assertion that no NaN reaches the screen. This expands the existing cash-control and role-boundary coverage without adding a business scenario ID.

Verification: the Finance 1440×1000 Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; the Sales Auditor replay had the same result and confirmed the cash declaration/deposit panels and endpoints were unavailable. Cash Office tests passed within the full frontend suite (**1,368 tests across 108 files**); design-system check passed. Screenshots: [declaration entry](../exports/ui-audit/cash-office-finance-flow-2026-12-12/screens/cash-office-declaration-entry_desktop.png) · [declaration result](../exports/ui-audit/cash-office-finance-flow-2026-12-12/screens/cash-office-declaration-result_desktop.png) · [balanced deposit](../exports/ui-audit/cash-office-finance-flow-2026-12-12/screens/cash-office-deposit-result_desktop.png) · [currency-separated review](../exports/ui-audit/cash-office-finance-flow-2026-12-12/screens/cash-office_desktop.png) · [Sales Auditor read-only view](../exports/ui-audit/cash-office-sales-auditor-read-only-2026-12-12/screens/cash-office_desktop.png). API responses were synthetic; no live cash declarations or deposits were recorded.

### 12 December: IT Admin owns agent configuration and prompt governance

The app already assigns business roles as IT Admin, Finance, and Sales Auditor, but agent settings and prompt changes were available only to the separate platform Administrator. Agent configuration and prompt governance now allow IT Admin, while Finance and Sales Auditor remain read-only. Prompt edits still require a reason and approval by a different IT Admin; active wording stays in place until approval. Model assignment, investigation limits, and duplicate-handling settings follow the same IT Admin boundary. No new business scenario ID was added.

Verification: the focused Agent Hub interaction suite passed **41 tests**, and the full frontend suite passed TypeScript plus **1,370 tests across 108 files**. The focused backend suite passed **9 tests**; all Agent service tests passed **519 tests with 1 PostgreSQL-only test skipped** because `ZETSA_TEST_POSTGRES_URL` is not configured. The synthetic 1440×1000 desktop flow passed for IT Admin settings save and two-person prompt change, with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Finance and Sales Auditor could read prompts but were not offered change controls. The agent evidence trace showed a partial Product lookup and a failed receipt-payload lookup without presenting the unverified cause as fact. The 50-route desktop replay also passed with **0 errors, 0 bad responses, and 0 overflow**. Artifacts: [IT Admin prompt workflow](../exports/ui-audit/agent-prompts-it-admin-2026-12-12/) · [IT Admin settings workflow](../exports/ui-audit/agent-settings-it-admin-2026-12-12/) · [agent evidence trace](../exports/ui-audit/continuation-agent-trace-2026-12-12/) · [50-route desktop audit](../exports/ui-audit/continuation-core-desktop-2026-12-12/route-audit.json). Browser API calls were synthetic and intercepted; no live agent settings, prompts, or audit data were changed.

The local backend image was rebuilt and restarted so the IT Admin authorization is active in the running app. Read-only `GET /api/agent/config` confirms the provider is configured, investigation is enabled, and automatic investigation is on. No live agent configuration was changed.

**Open live reliability finding (not a test pass):** read-only local observability reports 562 agent runs in the 14-day window, with 429 marked failed (76%). Failure causes are 268 provider rate limits, 87 timeouts, 45 provider errors, 17 turn limits, and 12 investigation runtime errors. The runs cluster on 9 December (541 runs, 421 failed); 15 runs occurred on 10 December (8 failed), with none later in the returned window. Only 12 runs record `automatic_batch` as their source; the other 550 have no trigger source recorded. The current local config reports the provider configured and automatic investigation enabled. The local health endpoint reports **degraded** with the database healthy but does not identify the degraded dependency. No run was retried and no provider or agent setting was changed. The observability page already recommends that IT Admin check quota, rate limits, and service health; investigate this history and missing provenance before using it to claim current agent reliability.

**Reliability follow-up:** paged all 562 run records and read two run details. All 12 `automatic_batch` runs ended as `investigation_runtime_error` before provider/model selection, with zero tool calls; their stored records contained no underlying exception type. The remaining runs with trigger `not_recorded` were mainly provider failures, so they cannot be attributed to an automatic batch. No runs occurred after 10 December in the 14-day window; this is a historical reliability failure, not proof of a current-day outage. The detailed System Health endpoint clarifies the API's degraded state: no approved audit-rule release is loaded, the daily batch has never succeeded, one audit job failed, Processor and Bank feeds are not recent, 681 older transactions are unmatched, 12 Store Days need re-totaling, and 143 cases are overdue. These are current local-worktree readiness blockers, so do not run a live batch or retry agent calls as part of this review.

Added safe diagnostics for future automatic investigation failures: the persisted audit event records only an approved phase (`initial_investigation` or `evidence_resumption`) and Python exception class name; the IT Admin run detail displays those fields and never exposes raw exception/provider text. No stored historical event was rewritten. Verification: backend observability tests **20 passed** in the existing Python 3.12 container; Agent Hub interaction tests **41 passed**; frontend TypeScript passed. The host Python 3.9 cannot execute this project, so backend tests ran in-container. No agent run was retried, and no rules, feeds, jobs, or source records were changed.

**Agent reliability surfaced in System Health:** the diagnostics page now includes an Agent investigations check for its 14-day run outcomes. Five or more runs with at least half failing show Critical; smaller failure sets or missing trigger provenance show Warning. When eligible cases are pending with no recent run, it reports that queue gap. The recovery link opens `/agents#observability`, and the Agents page reads that fragment to select the run history tab. Finance and IT can review it without changing agent configuration. Verification: backend diagnostics plus agent observability tests **31 passed**; System Health plus Agents Hub interaction tests **54 passed**; TypeScript and formatting passed. The rebuilt local backend returns the critical current finding (429 of 562 run events failed). The 50-route synthetic 1440×1000 replay passed with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. A follow-up corrected the run-detail fixture: the overall automatic-investigation `IntegrityError` is now separate from the provider-attempt turn-limit result. The refreshed drawer shows both with distinct labels and explanations. Screenshot: [separated run and provider failures](../exports/ui-audit/agent-failure-reason-separated-2026-12-12/screens/agent-turn-limit-recovery_desktop.png) · [route audit](../exports/ui-audit/agent-failure-reason-separated-2026-12-12/route-audit.json). The fixture is synthetic; no agent was retried, and agent/system health reads were read-only.

**Current failed audit job traced to the approved-rule gate:** read-only `/api/audit-jobs/failed` identifies `SHOPIFY-MAIN`, business date 2026-12-09, one attempt, and `AuditRulesUnavailable`; retry is blocked because no approved Sales Audit rule release is loaded. The live Failed Audits desktop screen shows that reason, the blocker, and a System Health link, with no Retry button. The store ID wrapped at desktop width, so its table cell now stays on one line. Verification: Store Days page suite **31 passed**; existing blocker test asserts retry is absent and policy status is linked. Live 1440×1000 walkthrough confirmed the store ID cell is `nowrap`, no Retry action appears, and there are no page errors. Screenshot: [failed audit blocker](../exports/ui-audit/agent-failure-context-2026-12-12/live-failed-audit-blocker_desktop.png). No retry was submitted and no rule release was changed.

### 12 December: Full regression pass for agent health and case-work updates

Ran the full frontend suite: **1,372 passed across 108 files**. The E2E harness unit suite passed **19/19**. The full backend Agent and Diagnostics suites returned **528 passed, 2 skipped** and three environment-only failures: the backend image does not include the optional `/ontology/extend_sales_audit.py` source used by three contract tests. Reran those exact tests in a disposable container with the repository `ontology/` folder mounted read-only; **3 passed**. Across the combined run and corrected rerun, all 531 executed tests passed; the two skips remain environment-dependent. The Store Days page suite passed **31**, and formatting, TypeScript, script syntax, and `git diff --check` passed. No audit batch, agent investigation, retry, rule change, source sync, or business-data write occurred.

### 12 December: Expanded totals and Store Day checkpoint

Re-ran the totals domain suite together with the RTLOG matrix, total-history provenance, and currency scenarios. **573 tests passed**; the only failure was the workbook-file visibility assertion because the disposable container did not mount the ignored source workbook. The exact assertion then passed in the local backend environment (**1 passed**), for **574 passing checks** across the combined run. The suite covers the 192 source totals, source-selection match and near-match cases, combined formulas, restrictions, effective dates, balancing dimensions, currencies, Store Day recalculation, and total history. No test scenario IDs were added or repeated.

The live Totals Review screenshot for the current session showed the intended no-filter prompt and full-width filter row at 1440×1000. The local app was not running on port 3001, so a fresh live populated-table replay was unavailable; the prior synthetic populated Tax-filter walkthrough remains the evidence for that interaction. The focused Miscellaneous Totals, Total audit trail, Totals Review, and Store Day detail UI suites then passed **99 tests across 4 files**. The workbook source snapshot check passed against the local ignored workbook. Docker rerun was unavailable because the Docker socket denied access; this did not affect the passing local source check.

### 12 December: Scenario ledger and specialist route regression

Rechecked the scenario ledger and agent specialist routing after the totals run. It reports **50 unique SA scenario IDs**, **166 valid local test references**, and 14 shared test references for reviewer awareness; these are cross-links to the same scenarios, not extra executions or new cases. The mapped specialist, tool-allowlist, and evaluation-fixture suites passed **216 tests**. Existing Python 3.12 SQLite adapter deprecation warnings remain; no failures. No scenario IDs were added or duplicated.

### 12 December: Business role inventory remains limited to three roles

Verified the assignable-role UI and backend allowlist: **Finance, IT Admin, and Sales Auditor** are the only business roles, and `internal_auditor` is not assignable. The focused role page test and backend security tests assert that boundary. Compared with Oracle's current Sales Audit Security Guide, whose default business roles are Application Administrator, Analyst, Manager, and Financial Manager, and its earlier guide's Sales Auditor, Sales Auditor Manager, Finance Manager, and Administrator, the product's roles are intentionally generic. Oracle's listed defaults do not include “Internal Auditor.” IT Admin covers system administration, Finance covers financial review and approval, and Sales Auditor covers operational exception review and resolution. The comparison is reference only; we do not adopt Oracle names or add a fourth role. Verification on the current worktree: backend access and role-assignment suites **32 passed**; role assignment page interaction **1 passed**. Artifact note: [`store-day-auditor-signoff-current/route-audit.json`](../exports/ui-audit/store-day-auditor-signoff-current/route-audit.json) predates the role update and still contains a historical Internal Auditor registry; do not use it as current role evidence. Its screenshot is a visual capture, not an authorization source.

### 12 December: Miscellaneous totals open the matching audit trail

The populated Miscellaneous Totals view showed each total's category, amount, Store Day, variance, and definition revision, but its total name did not open revision history. The total name now links directly to the Total audit trail with Store, business date, total name, level, and dimension prefilled. This adds a direct audit path without another table column or action button.

Verification: Miscellaneous Totals interaction tests **5 passed**; the full frontend typecheck and suite passed **1,372 tests across 108 files**; E2E harness unit tests passed **19/19**; `node --check` and `git diff --check` passed. On the running desktop app, Finance filtered a populated synthetic Miscellaneous Totals table to Tax, opened **Demo tax collected**, and reached its current-version audit record with the Store Day and total filters preserved. Chromium returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshots: [filtered total](../exports/ui-audit/totals-misc-live-current-2026-12-12/screens/misc-total-audit-link_desktop.png) · [filtered audit trail](../exports/ui-audit/totals-misc-live-current-2026-12-12/screens/misc-total-audit-trail_desktop.png) · [route audit](../exports/ui-audit/totals-misc-live-current-2026-12-12/route-audit.json). The UI fixture was synthetic; no persisted totals or audit records were changed.

### 12 December: POS-sent but Product-not-found case no longer shows conflicting remedies

Replayed the existing `sku_not_found-pos-code-absent-from-applied-catalog` fixture (the POS sends `SKU-NEW`, while the normalized transaction line contains `D335774F58F-SKU-NEW`). Records & evidence shows both codes, the exact POS source record and line IDs, the applied Product snapshot lookup, and the unavailable sale-date history. The Overview previously also rendered an “Applied Product snapshot” row suggesting setup or correction, alongside the correct warning not to choose either remedy until the codes are reconciled. That contradictory row is now suppressed whenever POS identity, status, or transaction detail is unresolved. The case continues to direct the user to reconcile the source code and approved mapping; setup/correction links remain unavailable until then. This reuses the existing missing-Product scenario and adds no scenario ID.

Verification: the regression was observed failing before the fix; the Product resolution-path suite passed **27 tests**, including snapshot evidence combined with POS-code mismatch, suppressed code, incomplete detail, and unverified source cases. Full frontend typecheck and suite passed **1,372 tests across 108 files**. The Finance browser replay of the case and its transaction detail returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. The transaction title is its transaction ID. A further 12-route Finance desktop audit passed with the same zero-error result. Browser responses were synthetic; no case or source records were changed. Screenshots and route audits: [case evidence](../exports/ui-audit/missing-product-pos-sent-current-2026-12-12/) · [transaction detail](../exports/ui-audit/core-transaction-detail-current-2026-12-12/) · [Finance route audit](../exports/ui-audit/core-finance-desktop-current-2026-12-12/route-audit.json).

### 12 December: Case, agent, and Store Day interaction regression check

Re-ran focused interaction suites for Case detail, Agent Activity, Agent Hub/observability, and Store Day queue/detail while continuing the core audit UI review. Existing checks still enforce that **Request Evidence** is absent and source gaps are shown as **Awaiting source data**; agent failures retain safe run diagnostics; Store Day status and close gates remain covered. This is regression verification of existing behaviors, not new scenario coverage.

Verification: **165 tests passed across 4 files**; `git diff --check` passed. A fresh rendered browser replay was unavailable in this session: the browser host was unavailable, and sandboxed shell requests to localhost were denied. No live-app visual pass is claimed for this check.

### 12 December: Store Day close-control guidance shortened

Reduced the two explanatory paragraphs on the close-control screen while retaining the conditions that delay operational close, the distinction between operational close and Finance approval, what happens when automatic close is off, and the scope of date ordering. No control behavior or policy changed.

Verification: CloseControls interaction suite **14 passed** and TypeScript typecheck passed. A rendered screenshot check remains unavailable in this session because browser access is down.

Follow-up: added a Sales Auditor role check for both automatic operational close and Store Day date-order configuration. Both controls remain read-only and issue no update request. The updated CloseControls suite passed **15 tests** and TypeScript typecheck passed; this is permission coverage for existing close behavior, not a new business scenario.

Full regression after the close-control UX and role-coverage updates: frontend `npm test` passed **1,373 tests across 108 files**. E2E harness unit tests passed **19/19**; the Sales Audit scenario ledger still reports **50 unique scenario IDs**, **166 local references**, and 14 cross-linked shared assertions. `git diff --check` passed. Live desktop replay remains unverified while browser access is unavailable; the E2E-89 application run remains blocked by the previously recorded missing approved rule release and failed job.

### 12 December: Agent run detail separates runtime and provider failures

Reviewing the Agent Runs desktop screenshot exposed an incoherent fixture: the overall automatic run had an `IntegrityError`, but the drawer presented a provider turn-limit message as the overall failure. Corrected the API fixture and assertions so the main run summary says the automatic investigation stopped with its runtime context, while the provider-attempt table separately reports the SDK turn limit. The run row no longer claims the provider’s terminal reason as the overall run status.

Verification: Agent Hub suite **42 passed**; the 1440×1000 Playwright desktop replay passed **50 routes**, with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The refreshed screenshot shows the two failure levels separately: [Agent run detail](../exports/ui-audit/agent-failure-reason-separated-2026-12-12/screens/agent-turn-limit-recovery_desktop.png) · [route audit](../exports/ui-audit/agent-failure-reason-separated-2026-12-12/route-audit.json). All browser API responses were synthetic; no agent was run and no case data changed.

### 12 December: Imports source controls fit on desktop and respect IT Admin access

Rechecked the Imports > Sources workflow using a populated POS fixture. The source table shows its status, intake switches, Day Close requirement, expected deliveries, delivery cadence, last receipt, and quarantine count together at 1440px, with no horizontal-scroll hint or CSV download action. IT Admin can open the POS Day Close cutoff form; Sales Auditor remains read-only. The source table preserves separate Save actions for expected-delivery count and polling interval. Added user-level batch action coverage: starting the nightly batch and receiving a Partial outcome clearly reports that source records loaded but at least one Store Day audit failed, with an error-styled result rather than success. This is UI and permission coverage, not a new business scenario.

Verification: Imports and POS cutoff interaction tests **33 passed**; TypeScript typecheck passed. The fresh 1440×1000 synthetic Playwright replay passed **50 routes**, with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; assertions verified every source heading/control and the IT Admin Add store action. Screenshot: [Imports source controls](../exports/ui-audit/imports-source-controls-final-2026-12-12/screens/imports_desktop.png) · [route audit](../exports/ui-audit/imports-source-controls-final-2026-12-12/route-audit.json). All API responses were intercepted fixtures; no live source configuration was changed.

### 12 December: No-result agent case stays inconclusive and blocks approval

Replayed the existing `sku_not_found-no-evidence-no-claim` case as Finance. When no structured agent finding is returned, the case says **Agent review unavailable. Automated checks found no cause**, keeps the recommendation at **Awaiting source data**, blocks approval while transaction detail and Product lookup evidence are missing, and opens the recorded no-conclusion explanation from **Review agent run**. No new scenario ID was added. The replay exposed two harness defects: it expected copy that the page does not use, and applied a case assertion to every route. Corrected the expected user-facing copy and scoped the check to case-detail routes.

Verification: the targeted Finance case replay passed (**1 route, 0 browser errors, 0 bad responses, 0 horizontal overflow**); the full 1440×1000 Finance desktop replay with this assertion passed **50 routes** with the same zero-error/overflow results. Screenshot: [no-result case with source gaps](../exports/ui-audit/agent-no-result-case-50-route-2026-12-12/screens/no-agent-evidence-gap-overview_desktop.png) · [route audit](../exports/ui-audit/agent-no-result-case-50-route-2026-12-12/route-audit.json). All API responses were intercepted fixtures; no agent run, case decision, or source data was changed.

### 12 December: Agent activity explains lookup scope and skipped checks

The no-result fallback trace showed completed checks and counts, but did not explain why transaction detail and Product lookup were skipped or show their shared Store/date scope. The case activity table now reports the skip reason only on skipped rows, shows a common lookup scope once, and labels the internal ontology lookup as **Check audit rule definitions**, with its Product-not-found term. This keeps completed checks compact while making the no-result agent work reviewable. No scenario ID was added.

Verification: the complete Case detail interaction suite passed **290 tests**; TypeScript, Playwright script syntax, and `git diff --check` passed. The targeted Finance case replay passed (**1 route**) and the full 1440×1000 desktop replay passed **50 routes** with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshot: [agent evidence checks with scope and skip reason](../exports/ui-audit/agent-no-result-trace-final-2026-12-12/screens/no-agent-evidence-checks_activity_desktop.png) · [route audit](../exports/ui-audit/agent-no-result-trace-final-2026-12-12/route-audit.json). API data was synthetic; no agent was run and no case or source data changed.

### 12 December: Agent roles and safety boundaries fit a comparison table

Replaced the seven stacked agent profile cards with a semantic table so roles can be compared row by row. Agent type and role, current model/automation and recent activity, responsibilities, guardrails, run limits, and enabled tools remain visible without expanding a row. Kept the existing filter and activity link. No agent configuration or behavior changed.

Verification: Agents Hub interaction suite **42 passed**; TypeScript typecheck and design-system check passed; full frontend suite **1,376 passed across 108 files**. `git diff --check` passed. No fresh browser screenshot was produced for this layout change.

### 12 December: Store Day queue dates name the business-date scope

Renamed the queue date filters from **From/To** to **Business date from/Business date to** so users can distinguish the audit-day range from transaction, settlement, or processing dates. Filtering behavior is unchanged.

Verification: Store Days page interaction suite **31 passed** and TypeScript typecheck passed. No new business scenario was added; the existing database-filter interaction test now verifies both labels.

### 12 December: Store Day audit status waits for source data

The Finance Store Day desktop view showed **Sales audit in progress** when the day had no transactions and source controls were still incomplete. That implied audit work had started even though the source boundary prevented it. The readiness table now says **Awaiting source data** for this state; the separate Source controls and operational close rows continue to show the underlying blockers. Extended the existing missing-source Store Day interaction test; no scenario ID was added.

Verification: Store Day detail interaction suite passed **79 tests**, TypeScript typecheck passed, and design-system check passed. Full frontend verification passed **1,376 tests across 108 files**. Visual desktop replay was unavailable in this turn; the change is covered by the rendered component interaction test. No Store Day data or audit was changed.

Follow-up regression: added a zero-sales guard proving a complete source feed with no transactions may still receive **Sales audit complete** when the audit is clean. A fresh visual replay was attempted, but local Playwright Chromium could not launch because macOS denied its bootstrap port; the connected browser host was also unavailable. The page-level wording is verified by interaction tests, but a new screenshot is still outstanding.

### 12 December: Source-wait recommendations remain blocked if the case status is stale

Reviewing the agent-to-case approval handoff found that the UI gated approval on `investigation_status` but did not also check the proposed recommendation. A stale case marked **Ready for Decision** could therefore show an enabled approval action for a legacy **Awaiting Source Data** recommendation, even though the backend policy correctly rejects it. The case now treats any proposed source-sync wait as a blocker, shows **Awaiting source data** in the investigation badge, explains that data and a fresh recheck are required, and directs the user to Records & evidence without adding a second review button. The regression fixture deliberately combines the stale ready status with missing source data.

Verification: Case Detail suite **290 passed**; full frontend suite **1,376 passed across 108 files**; design-system check passed; backend decision actor, approval policy, and return-evidence lifecycle suites **43 passed**. Typecheck and formatting passed. Browser replay is unavailable in this session; no decision, agent run, or source data was changed.

Follow-up regression: the scenario ledger still checks **50 unique SA IDs** with **166 valid test references**; its 14 cross-linked references remain explicit for reviewers and do not inflate the scenario count. E2E harness unit coverage passed **19/19**, including separate Ready/Blocked/Failed outcomes and rejection of unknown or repeated scenario IDs. The complete Agent and Diagnostics backend suites passed **532 tests with 1 skip**. No duplicate business scenario was added and no data-changing E2E run was attempted.

### 12 December: GL posting stays outside the Sales Audit workflow

Checked the prior GL-scope decision against the current route registry and case UI. The legacy GL cross-reference/journal-preview module is not mounted at `/api/gl`; Finance posting-reference cases provide a link to audited totals and state that posting and reconciliation are managed in Finance. Sales Audit case investigation, validation, and GL account actions are absent. This is a read-only boundary check, not a new scenario.

Verification: backend route-registry tests **3 passed**; Case Detail and Finance handoff-guidance suites **370 passed**. No GL mapping or posting action was attempted.

### 12 December: Register Event and sequence-gap recovery regression

Rechecked the POS register-event user path from queue filters and event context through maker-checker correction, then the Store Day missing-number status, late-arrival refresh, and Finance dismissal/reopen path. The existing UI tests cover the visible event identity and local context; source sequences stay indeterminate when records are too sparse, and a late transaction still requires review and revalidation. No duplicate SA scenario or live POS event was added.

Verification: Register Events queue, event context, and case sequence-status UI suites **32 passed**; sequence-gap ingestion backend tests **11 passed**. This was interaction-suite verification; no fresh browser screenshot was produced.

### 12 December: Transaction detail keeps amounts, evidence, and gaps distinct

Reviewed the current Transaction detail interaction coverage and the existing synthetic desktop capture. The page titles the record with its **Transaction ID**, shows the transaction amount separately, keeps source-match status separate from within-transaction amount checks, presents split tenders as rows, and lists unavailable source fields without filling them as zero. The page exposes **View original payload** only when a payload exists; there is no transaction download action. This was a review of the existing transaction and split-tender scenarios, with no duplicate SA case.

Verification: Transaction list and detail UI suites **90 passed**. The desktop artifact is a synthetic 1440×1000 replay at [split-tender transaction detail](../exports/ui-audit/transaction-detail-split-tender-current-2026-12-12/screens/transactions_DEMO-TX-SPLIT-001_desktop.png); it is existing evidence, not a fresh replay in this turn. No transaction or source record was changed.

### 12 December: Core route coverage inventory

Compared the current 51 `frontend/app/**/page.tsx` routes with adjacent page tests and their rendered component suites. Twenty-two routes have no same-directory `page.test.tsx`; this count includes eight Reports routes (out of scope), three compatibility redirects, and tested composition pages such as Agents, Foundation Data, Command Center, correction/settings controls, and exports. The inventory did not reveal a core audit workflow whose only coverage is a route smoke test: core behaviors are covered by page or component interaction suites. This is a coverage inventory, not a claim that every route was freshly browser-replayed.

Evidence: current route/component/test inventory; current full frontend suite **1,376 tests across 108 files** passed on this worktree. No business scenario was repeated or added.

### 12 December: ERP compatibility keys stay out of Foundation UI labels

Scanned rendered frontend copy for Oracle, ReSA, RMS, and Item Master terms. Remaining matches are internal route/dataset keys, API fields, compatibility mappings, or humanization helpers; the Tender Types table already labels the mapped value **External code** and routes updates through the reviewed ERP batch. Added a regression assertion that the Tender Types UI does not expose those brand-specific labels. No connector field or integration contract changed.

Verification: Tender Types interaction suite **3 passed** and TypeScript typecheck passed. No Foundation records changed.

### 12 December: Continued core desktop UI and scenario-ledger check

Rechecked the current Cases queue and Store Day/Agent workflows against their rendered desktop artifacts and interaction components. The Cases empty state directs users to Store Days, while the populated queue covers date, currency, priority, assignment, SLA, and Store Day links. The Product-not-found recovery remains covered by FT-049; no new or repeated business scenario was added. The browser bridge returned **Browser access host unavailable**, so this pass did not produce a fresh screenshot.

Verification: case queue **11 passed**; Store Days queue **31 passed** after the business-date filter label update; Agents Hub **42 passed**; frontend TypeScript, Prettier, design-system, and `git diff --check` passed. The full frontend suite passed **1,376 tests across 108 files** before the latest Store Day label-only change; the affected Store Days suite and typecheck passed afterward. The E2E harness passed **19/19**, and the scenario ledger reports **50 unique IDs** and **166 checked references**.

### 12 December: Finance agent proposals distinguish exception amount from exposure

The Action Center's agent proposal list displayed the exception amount but omitted total exposure, even though cases are ranked for approval by exposure. The proposal response now includes both values, shown together in one **Financial impact** cell with separate labels and currency context. Missing exposure is shown as **Unavailable**, never as zero. Grouping them in one cell keeps the wide proposal table more readable while preserving both decision figures. Existing approval and refresh flows remain unchanged.

Verification: Action Center interaction suite **32 passed**; full Agent and Diagnostics backend suites **532 passed, 1 skipped**; full frontend suite **1,376 passed across 108 files** after the final table layout; TypeScript, Prettier, Ruff, design-system, and `git diff --check` passed. Vitest emitted the existing jsdom navigation notices; they did not fail the suite. No new business scenario ID was added. Browser replay remains unavailable, so the table layout has interaction and design-system verification but no fresh screenshot.

### 12 December: Totals date filters identify the business-date range

Changed the **From/To** labels in Miscellaneous Totals and Total audit trail to **Business date from/Business date to**, matching the Store Day queue and clarifying which date is being filtered. Existing range constraints and query parameters are unchanged.

Verification: Miscellaneous Totals and Total History interaction suites **20 passed**; full frontend suite **1,376 passed across 108 files**; TypeScript, Prettier, and `git diff --check` passed. No new business scenario was added. No fresh visual replay was available.

### 12 December: Case review does not request evidence

Confirmed the Case Detail workflow has no **Request evidence**, **Provide evidence**, or **Mark unavailable** action, including for legacy evidence-request records. A source gap is represented as **Awaiting source data** and waits for the governed source/ERP sync and a fresh recheck. Also shortened the fallback timeline event copy so it does not repeat the embedded agent result. Legacy request/override records remain for historical/backend compatibility; mutation routes have since been disabled.

Verification: Case Detail interaction suite **290 passed**, including assertions that request and override actions are absent. No new business scenario ID was added; the existing missing-source-data case applies.

Follow-up verification: the complete frontend suite passed **1,376 tests across 108 files**. The full backend suite completed with **3,573 passed, 59 skipped, 1 xfailed**; its 12 failures were limited to aiohttp tests denied loopback socket binding by the sandbox. Re-running the three affected mock-server test files with loopback access allowed passed **41 tests**, covering all 12 affected cases. No backend behavior failure remains from this run.

### 12 December: Live desktop review exposes backend status overriding source readiness

Rebuilt the stale frontend container from the current worktree and replayed Health → Agent Observability → failed-run detail, Transactions → transaction detail, and Store Days → Store Day detail at 1440×1000. The agent run drawer showed a timeout, four completed scoped evidence lookups with record counts, no finding, and the prompt versions in force. The transaction page title was its transaction ID, showed no download action, and kept the $30.00 amount in the summary. The Store Day readiness table exposed a mismatch: the backend supplied **Sales audit in progress** despite zero transactions and incomplete source controls. The UI now gives **Awaiting source data** precedence in that condition. The same live Store Day then rendered the corrected state with no browser errors. Screenshots: [System Health](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/system-health_desktop.png), [Agent Observability](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/agent-observability_desktop.png), [failed run detail](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/agent-run-detail_desktop.png), [transaction detail](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/transaction-detail_desktop.png), [Store Day readiness](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/store-day-readiness_desktop.png).

Verification: Store Day detail suite **79 passed**; TypeScript, Prettier, and `git diff --check` passed; the frontend production build completed. A fresh business-data E2E could not run because the live health gate reports no approved audit-rule release and one failed audit job; this preflight correctly blocks data changes. These were existing records/screens, not new scenarios, and the review made no case or transaction changes.

### 12 December: Product lookup gaps do not contaminate other case narratives

The read-only live Case Detail replay found a Register-not-found finding whose top-level rationale began with a Product absence explanation, even though its cited hypotheses and specialist checks concerned the Register. Root cause: the Product validator replaced the overall summary whenever a Product lookup was incomplete, including cases with no Product/Item hypothesis. Product-specific validation is now scoped to investigations that actually contain a Product, Item, SKU, or catalog hypothesis. A regression test preserves a Register summary and hypothesis list when a linked POS record has incomplete Product-code data. The current persisted example remains historical and was not rewritten or rerun.

The case page also confirmed that linked transaction detail, source records, lookup outcomes, citations, and the absence of a request-evidence action are visible in the case review. The live rationale renderer now preserves line breaks between the summary, each hypothesis, and missing-data notes; this keeps longer findings readable without collapsing them into a paragraph. Screenshots: [case overview](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/case-overview_desktop.png) · [rationale with preserved lines](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/case-overview-rationale-lines_desktop.png) · [Records & evidence](../exports/ui-audit/live-desktop-replay-2026-12-12/screens/case-records-evidence_desktop.png).

Verification: investigator backend suite **68 passed** and evaluation fixtures plus specialists **198 passed**; Case Detail suite **291 passed** with a regression assertion for preserved rationale lines; full frontend suite **1,377 passed across 108 files**. TypeScript, Prettier, and `git diff --check` passed. No new business scenario ID was added. No agent was rerun against provider services and no persisted case was modified.

### 12 December: Current-worktree agent and E2E harness checkpoint

Re-ran the investigator, evaluation-fixture, and specialist suites together on the current worktree: **266 passed** (281 existing Python 3.12 SQLite adapter deprecation warnings). The E2E harness unit tests passed **19/19**, and the business scenario ledger passed with **50 unique IDs and 166 checked references**; 14 references are intentional cross-links, not repeated scenario executions. No business scenario was run or data changed.

Restarted the local stack and ran the read-only synthetic desktop route replay against the rendered app at 1440×1000. **50 routes** returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; API calls were fixture-intercepted, so no case, rule, transaction, or Store Day data changed. Screenshots and the route audit are saved under [desktop route replay](../exports/ui-audit/desktop-route-replay-2026-12-12/), including [Agents](../exports/ui-audit/desktop-route-replay-2026-12-12/screens/agents_desktop.png), [case with source gap](../exports/ui-audit/desktop-route-replay-2026-12-12/screens/cases_163b19fa-cc5f-4834-9371-897f465ec3b6_desktop.png), and [Store Day readiness](../exports/ui-audit/desktop-route-replay-2026-12-12/screens/store-days_DEMO-010A574886ABB579_2026-10-01_desktop.png).

The Agent screen visual review found repeated **No additional run limits** copy in rule rows and a long empty-tools explanation. Removed the repeated empty limit message and now label the empty tools cell **Runs directly** for rule agents and **None** for model agents. The targeted Agents Hub suite passed **42 tests**; TypeScript and Prettier passed; the production frontend build completed; a fresh Agent desktop replay returned HTTP 200 with no browser errors or overflow. Screenshot: [Agent table with concise empty states](../exports/ui-audit/agent-copy-trim-2026-12-12/screens/agents_desktop.png).

Verification: after this UI change, the full frontend suite passed **1,377 tests across 108 files**. The first concurrent run had one unrelated New Correction test timeout while the frontend image was building; that test passed alone, and the clean full-suite rerun passed. `git diff --check` passed.

Also ran the E2E-89 missing-POS-file scenario against the running app. It was **Blocked before any upload** because no approved Sales Audit rule release is loaded and one failed audit job needs review. The report correctly records **0 passed, 0 failed, 1 blocked**; no business data was changed. This is a real current readiness blocker to the business E2E flow, not a scenario assertion failure.

Role-specific desktop passes then covered the Sales Auditor across **9 core routes** and Finance across **10 core routes**, including Action Center, cases, Store Days, transactions, totals, Register Events, Imports, Agent activity, and Finance Cash Office. Both passes returned HTTP 200 with no browser errors, bad responses, or overflow. The dedicated Sales Auditor case check verified the exception and source-data state are visible while Finance-only approval and validation-waiver actions are unavailable. That check first exposed an outdated harness expectation that required an investigation finding even when the system correctly reported no cause. Updated the assertion to accept either a visible finding or the explicit no-finding state plus the Review agent run action. The corrected interaction replay passed with no browser errors or overflow. All route API responses were fixtures; no source, case, rule, or approval data was changed. Screenshots and route audits: [Sales Auditor core routes](../exports/ui-audit/sales-auditor-core-2026-12-12/), [Finance core routes](../exports/ui-audit/finance-core-2026-12-12/), and [Sales Auditor case authorization](../exports/ui-audit/sales-auditor-case-authorization-2026-12-12/).

Read the live Health and Agent Observability screens without changing records. Health reports **3 critical and 5 warning checks**, including no approved rule release, one failed audit job, 429 of 562 failed agent runs, and 550 runs without recorded trigger provenance. The failed audit job identifies `AuditRulesUnavailable` and correctly says an approved release must be restored before retry; it was not retried. The Agent page already recommended provider-quota recovery but did not mention trigger provenance. It now adds a short recommendation to verify source logging for new investigations, including when no runs failed. Regression coverage checks both the combined provider/provenance guidance and provenance-only state. After the change, Agents Hub passed **43 tests**, TypeScript and Prettier passed, and the full frontend suite passed **1,378 tests across 108 files**. Rebuilt the frontend and verified the live page against current records: it displays 268 rate-limited runs, the 550 missing trigger records, and the recovery recommendation with **0 browser errors, bad responses, or failed requests**. Opening an actual timed-out run shows **No finding returned**, **Trigger not recorded**, its provider attempt and timeout, and all four completed evidence steps with returned record counts; the failed run was not retried. Screenshots: [live Health](../exports/ui-audit/live-health-agents-2026-12-12/screens/system-health.png), [live Agent Observability](../exports/ui-audit/live-health-agents-2026-12-12/screens/agent-observability.png), and [failed run trace](../exports/ui-audit/live-health-agents-2026-12-12/screens/failed-run-detail.png). No agent was triggered and no audit job or case was changed.

### 12 December: Product source-code validation recognizes nested POS line payloads

The existing Product-not-found scenario (FT-010 / FT-049) now covers source payloads that place item codes under common `transaction.line_items` and related line containers, including codes after the first 20 lines in a multi-item payload. A single-code payload can verify the source-to-transaction code directly. If several Product codes appear in one transaction payload, the agent now says that the normalized code is present but cannot be tied to the affected canonical line; it keeps Product setup or line correction unverified until line-level mapping is confirmed. This avoids both a false “code absent” claim and a false line match. Separate Product snapshot and sale-date checks remain in force. No duplicate business scenario or business-data change was added.

Verification: investigator validation and investigation narrative suites **111 passed**; Ruff passed. Live runtime replay was unavailable because Docker access is denied in this environment, so this change is covered by code-level regression tests rather than a fresh rendered case replay.

### 12 December: Store Day re-total waits for approved audit rules

The Store Day page could allow Finance to re-total after reopening a day even when the approved audit rule release was unavailable. The backend refused that request, but the stale-totals notice still directed Finance to re-total. Store Day readiness now exposes the rule-release blocker; the page disables re-total, displays the reason and recovery link, and gives the correct sequence for stale totals. A generic recoverable audit-job failure does not disable manual re-total when rules remain ready. This is a control-path regression for the existing Store Day scenarios; no business scenario ID or data change was added.

Verification: Store Day detail interaction suite **81 passed**; all Store Day backend suites plus failed-audit tests **375 passed, 2 skipped, 1 xfailed**; TypeScript, Prettier, Ruff, design-system check, and `git diff --check` passed. Live replay was unavailable because ports 3001 and 8001 are not listening in this environment.

### 12 December: Finance corrected-detail recheck describes its actual checks

The corrected-detail card implied Finance must first confirm linked transactions passed audit, although clicking the action itself performs the transaction recheck. The instruction now says Finance rechecks every linked transaction and confirms current Store Day totals before closing. This clarifies the existing closure flow without adding a business scenario.

Verification: `CorrectedDetailReview.test.tsx` passed **4 tests**. A fresh browser replay was unavailable because the local frontend and backend services are not listening; no case or transaction data changed.

### 12 December: Failed agent lookups keep raw error details out of the UI

The Agent Activity table already displays a failed lookup as **Failed · No result returned**, while the API removes raw tool errors. Removed the component's fallback raw-error tooltip so an error field cannot expose internal exception text if it reaches the UI through a future data path. The visible outcome and evidence trace remain unchanged.

Verification: Agent Activity interaction suite **14 passed**, including a failed transaction-detail lookup with a raw error fixture and an assertion that no error tooltip is exposed. Prettier passed; no business scenario ID was added.

Full frontend regression then caught an out-of-date Case Detail assertion for the prior Finance recheck instruction. Updated that existing assertion and reran `npm test`: TypeScript plus **1,380 tests across 108 files passed**. The scenario ledger still reports **50 unique IDs** and **166 local references**; `git diff --check` passed. Vitest emitted the existing jsdom navigation notices, which did not fail the suite.

### 12 December: Totals Review preserves register-level filters across tabs

Extended the existing Totals Review interaction to begin with a Store, business-date range, Register level, and register dimension. The test now confirms that Miscellaneous Totals queries use all five filters and that switching to the Total audit trail preserves them in both the URL and request. No route behavior changed; this closes a user-flow assertion gap without adding a totals scenario.

Verification: `app/totals/page.test.tsx` passed; Prettier passed. The full frontend suite passed immediately before this test-only addition.

### 12 December: Store Day failed-audit status avoids duplicate wording

The Store Day Rule checks detail prefixed the recorded audit-job failure with another “An audit job failed” sentence, and could expose the internal `AuditRulesUnavailable` exception name. Readiness now shows the plain-language approved-rule blocker when rules are missing, otherwise the latest failed-job detail only. Prior audit details are not repeated because they may be stale, and open cases remain in their own readiness row. Existing failed-audit and missing-rule states remain blocked from unsafe retry/re-total actions.

Verification: failed-audit backend suite **12 passed**; Store Day detail UI suite **81 passed after the final message change**; the full frontend regression passed **1,380 tests across 108 files** before the final Store Day detail fixture was simplified, and that affected suite was rerun afterward. Ruff, Prettier, and `git diff --check` passed. The scenario ledger remains **50 unique IDs**, with 166 local references. No audit job was retried and no Store Day data changed.

Follow-up: when the failure is caused by missing approved rules, the Rule checks row now uses the same plain-language blocker as the disabled re-total action and does not show the internal exception class. The failure API suite (**12 tests**) and Store Day detail suite (**81 tests**) passed with this mapping; formatting, Ruff, and whitespace checks passed.

Agent trigger provenance follow-up: the persisted-run regression covers the case-level manual default and explicitly tagged bulk-action and automatic-batch runs. It verifies that each source is saved on the agent run, while the recommendation and completion event retain the exact audit-run linkage. Focused investigator test: **3 passed**. Existing automatic-batch caller tests also assert that the batch supplies its source and records it on failed runs. This is traceability coverage for existing investigation paths; no scenario ID or business record was added.

Current-worktree regression after the trigger-provenance assertion: frontend TypeScript and **1,380 tests across 108 files passed**; E2E harness unit tests passed **19/19**; the scenario ledger passed with **50 unique IDs and 166 checked references** (14 intentional shared references). The app process appeared in the local listener inventory but both frontend and API HTTP probes failed, and the browser host was unavailable, so a rendered live replay could not be performed. No business scenario or application data was changed.

Agent and diagnostics backend regression on the same worktree: **537 passed, 1 skipped**. The skipped test requires `ZETSA_TEST_POSTGRES_URL`, which is not configured; 281 SQLite date-adapter deprecation warnings were non-failing. This verifies the current agent and health-check paths, including run provenance and failure behavior, without invoking a live provider or changing audit data.

### 12 December: Evidence requests cannot be opened or used to bypass source sync

Removed the remaining Finance API paths that could mutate a legacy evidence request or close a case by overriding a missing source record. No create, fulfill, reject, override, or override-approval route is registered, and the override request schema/handlers are removed. Existing request and approval records remain stored and read-only for historical case and Store Day review. The route contract, root application registry, return/evidence lifecycle, agent evidence, currency policy, and Store Day history suites passed **53 tests**; the Store Day detail suite passed **82 tests**; full frontend TypeScript and **1,381 tests across 108 files passed**. Ruff, Prettier, design-system, and `git diff --check` passed. A source scan of core audit routes found no collapsed investigation findings; transaction advanced filters and prompt/version controls remain separately tested. No case, source record, or Store Day was changed.

Fresh current desktop replay: the built app at the existing local port rendered **50 routes** at 1440×1000 with **0 HTTP errors, 0 browser errors, and 0 horizontal overflow**. The Playwright harness intercepted all API calls with synthetic fixtures, so the replay changed no cases, rules, transactions, Store Days, or source data. Reviewed Case detail, Store Day readiness, Agent profiles, and the Transactions empty state. Route audit and all screenshots: [desktop replay](../exports/ui-audit/current-worktree-desktop-2026-12-12/). This closes the previously pending rendered desktop check for the current route set; data-changing live business E2E remains blocked by the missing approved rule release and failed audit job.

Finance recheck readiness follow-up: Case Detail previously showed the corrected-detail close form based on role and exception status, although the API also requires complete, linked transaction lineage. The form now stays unavailable for context-only, empty, or partially loaded lineage and explains the blocker; the server action and current-total validation remain unchanged. Added a UI regression assertion for the blocked state and gave the successful flow an explicitly linked transaction fixture. The full frontend typecheck and test suite passed: **1,382 tests across 108 files**. The first run exposed two ambiguous `role="status"` selectors in the new assertions; both now target the exact blocker copy. Prettier, `git diff --check`, and the scenario ledger also passed. No business data or scenario ledger entries changed.

Agent source-gap copy follow-up: A desktop replay showed the agent-unavailable notice saying “Automated checks found no cause” while the same case listed missing Transaction detail and Product lookup. The notice now says the cause remains unconfirmed while required source data is missing. Replayed Case Detail as Sales Auditor and Finance at 1440×1000: both routes returned HTTP 200 with 0 browser errors and 0 overflow; Finance saw the lineage blocker and no rationale field or close action. API calls were intercepted, so this replay wrote no data. Captures: [Sales Auditor case](../exports/ui-audit/agent-source-wait-followup-2026-12-12/case-sales-auditor_desktop.png), [Finance case](../exports/ui-audit/agent-source-wait-followup-2026-12-12/case-finance_desktop.png), [route audits](../exports/ui-audit/agent-source-wait-followup-2026-12-12/). Frontend typecheck and all **1,382 tests across 108 files passed**, including the Case no-result copy and lineage-readiness assertions. No new business scenario was added.

Agent and case policy regression on the same current worktree: `backend/apps/agents/tests` plus `backend/apps/cases/tests` passed **680 tests**, with **10 skipped** for unavailable optional infrastructure. The 281 SQLite date-adapter deprecation warnings were non-failing. This covers the backend decision and lifecycle behavior alongside the frontend and rendered role checks above; it does not replace live data-changing E2E, which still requires the rule-release and audit-job prerequisites recorded earlier.

Store Day close-boundary user replay: re-ran the existing AG-010 pending-source-close flow as Finance and Sales Auditor. The first replay found that the browser harness still expected the old sentence “Waiting for the configured source boundary and current totals.” The app now displays **Operational close is not ready** and **Source boundary: Awaiting source close event**; I updated the assertion to match those labels and confirm neither role receives a close request or Finance approval before the boundary arrives. Both reruns passed at 1440×1000 with HTTP 200, 0 browser errors, and 0 overflow. API calls were intercepted and no closure request or audit data was changed. [Finance closure tab](../exports/ui-audit/store-day-close-boundary-followup-2026-12-12/finance-closure-tab_desktop.png) · [Sales Auditor closure tab](../exports/ui-audit/store-day-close-boundary-followup-2026-12-12/sales-auditor-closure-tab_desktop.png) · [route audits](../exports/ui-audit/store-day-close-boundary-followup-2026-12-12/). This extends AG-010; no scenario ID was added.

Totals drill-through user replay: from the Store Day's **Miscellaneous** totals table, opened the **Demo tax collected** audit trail. Confirmed the screen shows the total under Miscellaneous, keeps **Demo store sales** under Sales, opens the Total audit trail tab, and carries Store, business-date range, total name, and Store level into the URL and API request. The Finance replay passed at 1440×1000 with HTTP 200, 0 browser errors, and 0 overflow. API calls were intercepted; no totals were recalculated or changed. Screenshots: [Store Day totals](../exports/ui-audit/misc-total-history-flow-2026-12-12/store-day-miscellaneous-totals_desktop.png) · [filtered Total audit trail](../exports/ui-audit/misc-total-history-flow-2026-12-12/total-audit-trail_desktop.png) · [route audit](../exports/ui-audit/misc-total-history-flow-2026-12-12/route-audit.json). This extends the existing FT-058 totals history coverage; no scenario ID was added.

Initial-version audit-trail copy: the same Total audit trail screen showed **Initial calculation** plus the redundant placeholder **Reason: not applicable to initial version**. Removed only that placeholder; actual re-total reasons and missing-reason warnings remain visible. The targeted Total History suite passed **15 tests**, followed by the full frontend typecheck and test suite: **1,382 tests across 108 files passed**. A Finance desktop replay passed with HTTP 200, 0 browser errors, and 0 overflow. The row still shows its initial-calculation timestamp, current version, and definition revision. [Initial total version](../exports/ui-audit/total-history-initial-version-copy-2026-12-12/initial-total-version_desktop.png) · [route audit](../exports/ui-audit/total-history-initial-version-copy-2026-12-12/route-audit.json). No total values or business data changed.

Transaction queue-to-detail user replay: as a Sales Auditor, filtered the existing register fixture to **Matched**, narrowed it by Product code, and opened the matching transaction. Confirmed both filters were sent to the API and retained in navigation, the transaction ID is the page title, the $20.00 amount check is balanced, the source transaction number remains explicitly **Not provided**, the $20.00 Cash tender is visible, and the linked Store Day is present. The replay passed at 1440×1000 with HTTP 200, 0 browser errors, and 0 overflow. API calls were intercepted; no transaction or audit data changed. [Transaction detail](../exports/ui-audit/transaction-register-filter-flow-2026-12-12/transaction-detail_desktop.png) · [route audit](../exports/ui-audit/transaction-register-filter-flow-2026-12-12/route-audit.json). This extends existing transaction queue/detail interaction coverage; no scenario ID was added.

### 12 December: Empty Store Day waits for source data before re-total

The no-sales-file Store Day replay showed the day waiting for source controls while the Re-total action remained enabled, despite the page telling the user to wait until data arrives. Re-total is now disabled while the day has no transactions and no completed zero-sales control, with an inline reason. A fully received zero-sales day remains eligible for re-total and completed audit status. This tightens the existing E2E-89 source-intake flow; no new scenario or data change was added.

Verification: Store Day detail interaction suite **82 passed**, including both the waiting-data disabled action and fully received zero-sales eligible action. The synthetic desktop E2E-89 source-intake replay passed with HTTP 200, no browser errors or overflow; all API responses were fixtures and no business data changed.

### 12 December: Finance recheck stays hidden during source-data wait

A saved Finance case view showed an empty corrected-detail recheck form while the Product-not-found investigation was still awaiting source data. The form is now withheld until the source-wait state is cleared, avoiding an early close attempt; the post-sync investigation and Finance recheck path remain available. This updates the existing missing-Product / awaiting-source-data flow and adds no scenario ID.

Verification: Case Detail and corrected-detail interaction suites **296 passed**, including the existing post-correction recheck flow and a regression asserting the form is absent during source wait. The full frontend suite then passed **1,382 tests across 108 files** with TypeScript.

### 12 December: Automatic agent failures retain safe run context

The automatic-investigation and source-data-resumption regression now verifies that each failed run records its phase, a safe exception class, a stable failure code, and a reviewer-safe summary while omitting raw exception text. This preserves enough context for Agent Observability recovery without exposing database/provider details. It strengthens existing AG-004 / AG-011 failure handling; no new scenario was added.

Verification: the targeted automatic batch, evidence-resumption, and observability tests passed (**4**). Existing Agent Hub UI coverage and the rendered automatic-failure trace show the failure summary, phase/type, completed evidence checks, and case recovery link. Full `backend/apps/agents/tests` passed **522 tests, 1 PostgreSQL-only skip** (281 non-failing SQLite adapter deprecation warnings).

### 12 December: Agent run diagnostics match the reviewer's role

The saved failed-run drawer exposed the internal exception class `IntegrityError` to Finance. Agent Observability now shows the failure phase and recovery summary to business reviewers; only IT Admin and platform Administrator see the technical exception class. Completed evidence checks and provider-attempt details remain available to support review. This refines the existing AG-004/AG-011 failure trace; it adds no agent action or scenario.

Verification: Agent Hub role-specific run trace suite **44 passed**; the full frontend suite then passed **1,383 tests across 108 files** with TypeScript.

### 12 December: Generic naming remains on Foundation and export screens

Rechecked the visible audit UI for Oracle/ReSA/RMS branding. Tender mapping and export dataset names remain generic (**External code**, **Merchandising sales and returns**, **POS transaction file**); the underlying ERP/export identifiers remain unchanged in the integration contract. Foundation tender data stays read-only and links authorized users to the reviewed ERP batch upload flow.

Verification: Tender Types, Export Destinations, and Exports page suites passed **24 tests** with TypeScript. The Tender Types test also rejects visible Oracle/ReSA/RMS/Item Master labels. No application data changed.

### 13 December: SA-007 Register-not-found agent fallback desktop replay

Replayed the existing Register-not-found case as a Sales Auditor. The Activity timeline showed the specialist's unavailable status and the read-only evidence fallback separately; the fallback supported only the source-observed unknown Register ID, kept the POS mapping cause inconclusive, and showed the lookup result, source lineage and citations. The linked Store/ Register setup route remains an ERP sync review; no reference data was edited. The first run exposed an outdated Playwright assertion for retired copy; updated it to match the current rendered message and reran successfully. This adds desktop evidence to SA-007 without adding another scenario.

Verification: 1440×1000 Chromium returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Screenshot and route trace: [SA-007 Register case replay](../exports/ui-audit/sa007-register-case-agent-fallback-2026-12-13/). API responses were synthetic; no business data or agent provider was changed.

### 13 December: SA-007 no-source-data agent fallback branch

Replayed the existing Register-not-found variant with no transaction rows or reference evidence. The agent activity showed zero matching transactions, skipped transaction-scoped checks as **Not applicable**, and left the cause unconfirmed; the reference check did not imply the register mapping was wrong. The Overview directs the reviewer to obtain an approved ERP sync or POS mapping correction, then rerun transaction audit and Store Day totals; approval remains blocked while source data are missing. The first Activity attempt exposed a brittle test locator, which was updated to target the result row. The 1440×1000 Activity and Overview replays passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. This covers a branch of SA-007 and adds no scenario ID. [Screens and route traces](../exports/ui-audit/sa007-register-case-agent-fallback-2026-12-13/).

### 13 December: Source-data wait blocks exception override closure

Reviewing the Register-not-found Overview exposed an override path beside a pending **Awaiting Source Data** recommendation. Finance could approve that override and close the case without the required source recheck. Exception override requests and approvals now return HTTP 409 while an active source-sync recommendation is pending; the Case Detail UI preserves override history, hides request and approval controls, and explains the blocker. Finance can still reject a pending override request, which keeps the exception open. Follow-up review found the individual and bulk recommendation approval APIs trusted case status and evidence completeness, so a stale **Ready for Decision** state could bypass the same source-wait UI gate. Both API paths now check the proposed recommendation itself and refuse approval while it awaits source data. The affected backend suites passed **34 tests across 3 files**; Case Detail passed **293 tests**; TypeScript and Ruff passed. A synthetic 1440×1000 replay showed the override blocker with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. [Screenshot and route trace](../exports/ui-audit/source-data-override-gate-2026-12-13/). No decision or override was submitted.

### 13 December: Core audit regression and workflow coverage review

Re-ran the complete Case and Agent backend suites and the full frontend suite on the current worktree. The Case suite passed **159 tests, 9 skipped**; the Agent suite passed **523 tests, 1 skipped**; frontend TypeScript and **1,385 tests across 108 files** passed. The 50-scenario ledger verified **166 local references**. A core-route interaction-test inventory found the case, transaction, Store Day, Foundation, Agent Hub, and settings surfaces are exercised by mounted component/page suites; remaining route files without their own page test are redirects, wrappers with tested components, or report/utility screens outside the current review focus. A structural scan found no disclosure/collapsible sections in Case, Store Day, or Transaction detail; Transaction queue advanced filters remain the only disclosure in those core screens. The no-Request-evidence state is covered in Case Detail tests and source-wait agent policy tests.

Live-user browser validation remains pending: the connected browser host is unavailable and the local app/API listener is not reachable in this session. Existing synthetic UI replays remain fixture-backed and do not prove live seeded-data behavior. No scenario ID or business data was added or changed.

### 13 December: SA-010 duplicate transaction identity and return-link review

The existing RTLOG duplicate-sale test was marked as an expected failure because two sales that reused the same Store/date/Register/transaction number collapsed when their payment references differed. RTLOG now retains the legacy base identity for the first row and derives a stable opaque suffix for each additional distinct payment-reference variant in that collision group. The existing duplicate finding and Store Day Agent resolution now run on both canonical sales, and replaying the complete delivery creates no additional canonical rows. Return lookup recognizes qualified and split exchange Sale IDs, links only a unique match for an RTLOG base transaction reference, and leaves ambiguous duplicates unlinked for human review. This extends SA-010 and return-reference flows; no new scenario ID was added.

Verification: focused RTLOG and return-link matrix **139 passed**; complete Audit, Store Day, Transaction, and Ingest backend suites **1,528 passed, 7 skipped**; Ruff and `git diff --check` passed. The full frontend suite remains green at **1,385 tests across 108 files** from the current worktree. The live browser host and local app remain unavailable; no live POS records or audit data were changed.

### 13 December: Existing missing-Product replacement lifecycle replay

Replayed the existing SA-005 replacement remedy with an independently verified source code and receipt line. The auditor selected an active synced Product; the impact preview showed the before/after Product codes, unchanged transaction amount, and affected Store Day. The correction was submitted for separate Finance approval, the case stayed blocked before corrected-detail review, then the approved replacement passed Product validation, Store Day totals were re-totaled, and Finance closed the case with rationale. An initial fixture with conflicting source and normalized Product codes correctly withheld the correction action; the replay used explicit verified-source evidence rather than bypassing that gate. Synthetic 1440×1000 Chromium returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. This is another execution of the existing SA-005 flow, not a new scenario; API calls were intercepted and no ERP or business records changed. [Screens and route audit](../exports/ui-audit/full-product-lifecycle-desktop-2026-12-13/).

The completed lifecycle exposed stale “After Product data sync, recheck” text on an unavailable Product-history row even though the corrected-detail recheck had passed and Finance had closed the case. The historical row and **Unavailable** status remain visible, but its next step now states that the Product issue was resolved by the approved correction and audit recheck. The existing resolved-Product case test now covers this state; Case Detail passed **293 tests**, TypeScript passed, and the full synthetic desktop replay passed again with no browser errors, bad responses, or overflow. No scenario was added.

### 13 December: Store Day variance explanation preserves close gates

Replayed the existing $105 calculated / $100 declared total as Finance. Saving a reason changed the review label to **Explained** and retained the reason inline, while the $5 variance and **Out of balance: 1** remained unchanged. The Closure tab stated that operational close was not ready because the source close event was missing; it offered neither a close request nor an evidence-entry form. The first replays exposed two stale harness assertions (a former newline-based metric locator and retired close-gate copy); the checks now target the metric tile label/value and the current source-boundary message. The final synthetic 1440×1000 Chromium replay passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. This reruns the existing variance-explanation scenario; no new ID or live Store Day change.

### 13 December: Sales Auditor can record and restore a false sequence gap

Replayed the missing-transaction table as a Sales Auditor. The **Mark not a transaction** action stayed disabled until a reason was entered; after dismissal, the UI displayed the reason and actor, and **Restore to review** returned transaction 51 to the unresolved list. Both confirmations appeared inline, not as overlay toasts. The reason field was at least 300 px wide at desktop size. Synthetic 1440×1000 Chromium returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. The POST actions were intercepted by the UI harness; no Store Day record changed. This extends the existing missing-transaction review flow and adds no new scenario ID. [Screens and route audit](../exports/ui-audit/sequence-gap-decision-desktop-2026-12-13/).

### 13 December: Store Day Agent trace rendered for a missing close event

As a Sales Auditor, opened the Store Day Closure tab with a synthetic missing POS Day Close event for Register R2. The readiness panel held operational close and named the missing event; the Store Day Agent activity table showed totals recalculation, the Net Sales rule outcome and the source-boundary hold with recorded basis and timestamps. The scoped **Review register events** action opened Register Events filtered to Day Close, Store R2 and the same Store/date. The synthetic 1440×1000 Chromium replay ended on that filtered route with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. This adds rendered evidence to existing Store Day Agent behavior; no new scenario or live close action.

### 13 December: Agent Activity distinguishes skipped checks from executed calls

Replayed the existing Product-not-found / no-source-data case through the desktop Case Activity view. A transaction-detail check correctly showed **Not applicable** because no transaction was returned, but its Calls column misleadingly displayed `1`. The UI now reports **0 calls** for that skipped check; completed checks continue to show their recorded invocation count. The case still says **Awaiting source data**, keeps the cause unconfirmed and approval blocked, lists the missing source categories, and exposes no Request Evidence action. Case Detail passed **293 tests** and TypeScript passed. The synthetic 1440×1000 Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses and 0 horizontal overflow**. This refines the existing missing-Product scenario; no scenario ID or business data was added.

Replayed that same source-wait case as a **Sales Auditor** on Activity & notes. The timeline distinguished the saved recommendation from the later evidence fallback, stated that no cause was found, and showed its scoped check table with result, record count, and call count, including a skipped transaction-detail check as **Not applicable / 0 calls**. The notes pane remained available for reviewer context. The 1440×1000 page returned HTTP 200 with **0 browser errors and 0 overflow**. This is additional rendered evidence for the existing source-wait flow; no new scenario or data mutation. [Activity screenshot and route trace](../exports/ui-audit/product-case-agent-activity-tab-sales-auditor-desktop-2026-12-13/) · [Overview screenshot and route trace](../exports/ui-audit/product-case-agent-activity-sales-auditor-desktop-2026-12-13/).

The Overview replay exposed misleading fallback copy: **“Agent review unavailable”** conflated an unavailable AI specialist with the rule-based source checks that had run. The source-wait message now names the unavailable AI specialist, states that missing source data leaves the cause unconfirmed, and directs the reviewer to Activity & notes for completed checks. The related case test passed within the **293-test** Case Detail suite; TypeScript passed. The Sales Auditor Overview replay and role-specific permission assertion returned HTTP 200 with **0 browser errors and 0 overflow**; Finance-only approval remained unavailable to the Sales Auditor. The desktop audit harness now recognizes the updated wording; no scenario ID or case state was changed. [Role-check route trace](../exports/ui-audit/product-case-agent-overview-role-check-desktop-2026-12-13/).

### 13 December: Imports source guidance is concise and actionable

The desktop Imports page had long descriptions beside its source table and POS Day Close cutoff list. Shortened the freshness warning, pipeline captions, source configuration guidance, and cutoff explanation while retaining the key controls: accepted feeds and schedules, the Day Close gate, and when missing data at cutoff creates a case. Imports and POS cutoff suites passed **33 tests**, TypeScript and Prettier passed, and the 1440×1000 desktop replay returned HTTP 200 with **0 browser errors and 0 overflow**. Existing source-intake behavior only; no integration or business data was changed. [Screenshot and route trace](../exports/ui-audit/imports-copy-desktop-2026-12-13/).

Full frontend regression after the case agent/source-wait and Imports copy updates: TypeScript and **1,385 tests across 108 files** passed; the design-system check passed. No scenario IDs or business records were added or changed.

### 13 December: Register Events queue removes duplicate count

Desktop review found the empty Register Events queue showed **All events 0** and repeated **0 total** below the filters. Removed the toolbar count; populated results keep their exact total in the table pager, and a zero-result filtered view still directs the user to clear filters. The page suite passed **13 tests**, TypeScript and Prettier passed, and the desktop empty-state replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Existing register-event behavior only; no business scenario or event data was changed. [Screenshot and route trace](../exports/ui-audit/register-events-count-cleanup-desktop-2026-12-13/).

### 13 December: Transaction source detail and payload access

Replayed the existing split-tender transaction directly to **Details and source**. The screen showed the transaction’s date, Store, type, quantity, payment reference, source, lineage, transaction ID, unavailable detail fields, and the source-record ID/status/timestamps/payload hash; the related processor capture remained visible beside it. The original-payload drawer remains an explicit action and is covered by the existing transaction-detail test. The 1440×1000 Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**; the Transaction detail suite passed **68 tests** and TypeScript passed. Supplemental evidence for SA-001 only; no scenario, source record, or business data was added. [Screenshot and route trace](../exports/ui-audit/transaction-source-details-desktop-2026-12-13/).

### 13 December: Transaction queue removes repeated result count

Desktop queue review found the same transaction total repeated in the summary tile, filter toolbar, and table pager. Removed the filter-toolbar count; the summary tile and pager retain the overall and current-result context. The interaction suite now asserts the duplicate is absent. Transactions page suite passed **22 tests** and TypeScript passed. The refreshed split-tender queue screenshot confirms the count is not repeated beside filters. Existing queue behavior only; no scenario or business data was changed.

### 13 December: Desktop core-route review and totals table readability

Replayed all **50 registered application routes** at 1440×1000. Every route returned HTTP 200, with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Replayed the transaction queue with the existing balanced split-tender fixture; the row presents transaction ID, date, store/register, tender types, amount/currency, reconciliation status, case count, and item count. A focused Total Audit Trail replay also passed; visual review found the Version/provenance column and Store Day ID were wrapping too much, so their table widths were increased and the numeric columns rebalanced without hiding audit details. Total Audit Trail tests passed **15**, TypeScript and Prettier passed, and the updated 1440×1000 replay returned HTTP 200 with **0 browser errors and 0 overflow**. Screens and traces: [core route review](../exports/ui-audit/core-route-review-current-2026-12-13/), [split-tender transaction queue](../exports/ui-audit/transaction-queue-split-tender-desktop-2026-12-13/), [Total Audit Trail](../exports/ui-audit/total-audit-trail-desktop-2026-12-13/). API responses were synthetic fixtures; no business or ERP data changed.

### 13 December: Agent proposal evidence is readable in Action Center

The Finance proposal table showed full source record UUIDs, which were hard to scan and repeated details already available in the linked case evidence. It now shows a **Cited records** count, keeps the exact citation IDs in the element’s accessible name and hover title, and labels the drill-through **Open case evidence**. A regression assertion checks the count, retained IDs, and destination; the Action Center suite passed **32 tests**, TypeScript and Prettier passed, and a 1440×1000 synthetic Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. The replay also followed the case link and verified the cited source rows and payload details. Existing agent proposal flow only; no scenario ID or business data was added.

Screenshot and route audit: [Action Center agent proposal](../exports/ui-audit/action-center-agent-citation-desktop-2026-12-13/).

Follow-up regression: the full frontend suite passed **1,385 tests across 108 files**, the design-system check passed, and the scenario ledger still reports **50 unique IDs / 166 local references** with intentional shared references listed for review.

### 13 December: Approved rule ownership is explicit in Controls

The Controls page displayed the current approved rule and provided a read-only preview, but its UI suite did not guard the ownership boundary. Added a Finance user regression confirming the rule lifecycle belongs in Ontology Studio, the approved release remains viewable, there are no local create/edit/submit/approve/disable actions, and no rule-write request is sent. This strengthens SA-047 without asserting that release changes are initiated in Sales Audit or adding a duplicate scenario.

Verification: Controls page suite passed **6 tests**, TypeScript and Prettier passed. The scenario ledger links the ownership assertion under SA-047.

Follow-up verification: full frontend TypeScript and **1,386 tests across 108 files** passed, the design-system check passed, and the scenario ledger remained at **50 unique IDs / 167 local references**. The synthetic Finance desktop replay of `/settings/controls` returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**; its approval notice and release table remain visible without rule mutation controls. [Screenshot and route audit](../exports/ui-audit/audit-rule-ownership-finance-desktop-2026-12-13/).

### 13 December: Bulk case actions cannot close or resolve cases

Scenario-overlap review of SA-040 confirmed the product has bulk investigation, assignment, escalation, and governed per-case approval, but no bulk closure or financial correction. The Sales Auditor bulk-investigation test now asserts the selected-case toolbar exposes **Investigate** and offers no **Approve**, **Resolve**, or **Close** action; each skipped case still gets a reason and a direct evidence link. This guards the documented conditional boundary and adds no scenario or repeated fixture.

Verification: Action Center suite passed **32 tests**; TypeScript, Prettier, and `git diff --check` passed. Existing SA-040 desktop replay and scenario ledger references remain unchanged.

### 13 December: SA-026 Gift Card and SA-027 loyalty transaction review

Replayed the existing conditional Gift Card and loyalty scenarios as a Sales Auditor. The Gift Card transaction shows its tender reference, authorization reference, $100.00 amount, and balanced $100.00 sale; the UI does not claim the external card balance was authorized. The loyalty transaction shows 250 redeemed points, $5.00 applied value, the $95.00 recorded Card tender, and a balanced sale; it does not claim loyalty-balance authorization. The separate loyalty and Gift Card fixtures were run independently, so no scenario was duplicated or combined.

Verification: transaction-detail suite passed **68 tests**. Both 1440×1000 synthetic Chromium replays returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. All API responses were intercepted; external authorization systems and business data were untouched. The SA-026/SA-027 scenario rows now link to the screenshots.

### 13 December: SA-018B supplied Return reference with no Sale match

The first transaction-only replay showed “No sale found” but created no case, so the agent flow could not be reviewed. Corrected the desktop fixture to raise the distinct `RETURN_LINK_UNRESOLVED` case and render the Returns specialist trace. The agent cites the exact supplied reference and POS source record, shows that the exact Sale lookup returned zero rows, leaves feed completeness and Sale existence inconclusive, and waits for source synchronization with approval blocked. The case summary and **Records & evidence** source row preserve `SALE-MISSING` exactly; payment, original Sale, and settlement references are labeled separately. No guessed Sale link or evidence-request action appears.

Verification: the case-source lineage API regression passed; the Case Detail suite passed **294 tests**; full frontend typecheck and **1,387 tests across 108 files** passed; the design-system check passed. The 1440×1000 synthetic Chromium journeys ran as Sales Auditor and Finance, followed the Return’s case link, and captured the case overview, Records & evidence, and Agent Activity. Both roles passed the blocked-approval assertion; both replays returned HTTP 200 with **0 browser errors, 0 bad responses, 0 horizontal overflow**. Synthetic API responses only; no POS delivery or business data changed. [Sales Auditor screenshots and route audit](../exports/ui-audit/sa018b-return-unmatched-agent-desktop-2026-12-13/) · [Finance screenshots and route audit](../exports/ui-audit/sa018b-return-unmatched-finance-desktop-2026-12-13/).

The adjacent SA-018A missing-reference Return was also replayed with the current **Awaiting source data** behavior. The Sales Auditor sees the missing original-sale reference, blocked approval, and corrected-source validation condition; the agent makes no claim that no Sale exists and shows no evidence-request action. Synthetic 1440×1000 Chromium replay: HTTP 200, **0 browser errors, 0 bad responses, 0 horizontal overflow**. [SA-018A screenshots and route audit](../exports/ui-audit/sa018a-return-missing-reference-agent-desktop-2026-12-13/).

Follow-up UX refinement to the same SA-018B source-wait case: changed the case summary, case-queue progress label, accessible progress name, tooltip and timeline from **Required evidence collected** to **Evidence completeness**. The screen describes what the investigation has confirmed without implying that the auditor should request or collect records. Case Detail and Cases queue passed **305 focused tests**; the full frontend passed **1,387 tests across 108 files** with typecheck, and the design-system check passed. The missing-Sale user flow was replayed again as Sales Auditor and Finance; both routes returned HTTP 200 with **0 browser errors, 0 bad responses, 0 horizontal overflow**, and the Finance approval gate remained blocked. The case evidence-request action remained absent. Backend evidence-route lifecycle tests passed **11**. Ledger remains **50 unique scenarios / 169 references**; no scenario was added or repeated. [Sales Auditor screenshot and route audit](../exports/ui-audit/request-evidence-removal-current-2026-12-13/) · [Finance screenshot and route audit](../exports/ui-audit/request-evidence-removal-finance-current-2026-12-13/).

### 13 December: Transaction status names the combined audit and reconciliation outcome

The existing SA-023 negative-price replay showed **Source reconciliation · Exception**, although the exception came from an audit rule and the POS amounts were balanced. The Transaction queue and detail now use **Transaction status**; the Exception summary explains that either an audit finding or a source mismatch may need review, while the separate Audit cases column remains available. Transaction list and detail suites passed **90 tests**, TypeScript, Prettier, and the design-system check passed, and the browser harness assertions were updated to the new accessible label. The full frontend suite passed **1,387 tests across 108 files**. The backend suite produced **3,585 passed and 59 skipped**; its 12 remaining Shopify mock API tests initially failed at ephemeral localhost socket binding under the sandbox, then passed when rerun with local socket permission. E2E scenario-runner unit checks passed **19 tests**, and the scenario ledger remains at **50 unique IDs / 169 references**. Fresh synthetic 1440×1000 Chromium replays on port 3001 now cover the split-tender queue, matched split-tender detail, and SA-023 negative-price exception; all three returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 horizontal overflow**. Their screenshots and route traces are linked: [transaction queue](../exports/ui-audit/transaction-status-queue-current-2026-12-13/), [matched split-tender detail](../exports/ui-audit/transaction-status-detail-current-2026-12-13/), and [SA-023 negative-price detail](../exports/ui-audit/sa023-transaction-status-current-2026-12-13/). These are synthetic API responses; no POS or business data changed. Existing SA-023 only; no scenario was added.

### 13 December: GL posting remains a Finance handoff

Rechecked the Sales Audit boundary after the requirement that GL variance and posting stay in Finance. The backend GL API is not registered; the legacy Ledger page redirects to audited-total exports. A GL posting reference case is read-only and links to the reviewed audited totals, with no case investigation or validation workflow. The Exchange and close-control screens expose no GL account mapping or POS-to-GL variance setup. Verification: Case Detail, Exchange, and Close Controls suites passed **328 tests**; backend route-registry checks passed **4 tests**. The case is an external Finance reference only and does not indicate that Sales Audit owns GL reconciliation. No scenario or business data changed.

### 13 December: Store Day Agent source-control fixture consistency

The missing-close desktop fixture previously marked POS ingestion complete without supplying a matching source control total. Updated the fixture to include a processed five-transaction, $100.00 POS Day Total and tightened the browser harness to fail if that control row is absent or readiness reports no source total. The first replay caught a contract mismatch in the fixture (`declared_count`) and an assertion that expected the wrong currency formatting; both were corrected against the rendered table. The 1440×1000 desktop replay then passed with HTTP 200, **0 browser errors, 0 bad responses, and 0 horizontal overflow**. It showed **5 / USD 100 / Reconciled** in Source control totals; the Store Day Agent kept close waiting on missing POS Day Close for Register R2 and showed the totals recalculation, Net Sales rule result, and recorded boundary reason. Store Day detail suite passed **82 tests**; `node --check scripts/ui_audit_playwright.cjs`, the scenario ledger (**50 unique IDs / 169 references**), and `git diff --check` passed. Screenshots and route audit: [missing close boundary](../exports/ui-audit/store-day-agent-trace-current-2026-12-13/screens/store-day-agent-missing-boundary_desktop.png) · [source controls](../exports/ui-audit/store-day-agent-trace-current-2026-12-13/screens/store-day-agent-source-controls_desktop.png) · [route audit](../exports/ui-audit/store-day-agent-trace-current-2026-12-13/route-audit.json). No new scenario or business data was added.

### 13 December: Desktop route and Agent Activity follow-up

Replayed all **50 registered routes** at 1440×1000: every route returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. Visual review covered the Agent hub, Product-not-found case, and Store Day detail. The Product-not-found Activity & notes replay verified that an unavailable specialist is labeled accurately, deterministic evidence checks still run, missing records stay explicit, and no unsupported Product cause is claimed. The first run found a stale harness assertion expecting retired “no tool steps returned” copy; updated it to assert the current unavailable-specialist and fallback states. The replay then passed HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. A Sales Auditor Agent Observability replay also passed with **0 errors, 0 bad responses, and 0 overflow**; the run detail showed the completed transaction search, partial Product lookup, failed source payload read, cited evidence IDs, unverified finding, and exact missing source record. Replayed the existing unknown-tender reference-update flow as a Sales Auditor: the current active reference and exact evidence IDs were shown, while sale-date validity remained explicitly unverified because historical effective dates were unavailable. That Activity view passed with **0 errors, 0 bad responses, and 0 overflow**. Full frontend typecheck and **1,387 tests across 108 files** passed. Screenshots and traces: [50-route desktop sweep](../exports/ui-audit/core-route-review-current-2026-12-13-rerun/) · [Product-not-found Agent Activity](../exports/ui-audit/agent-activity-desktop-current-2026-12-13/) · [Agent Observability trace](../exports/ui-audit/agent-observability-trace-current-2026-12-13/) · [Tender reference Activity](../exports/ui-audit/tender-reference-trace-current-2026-12-13/). Backend agent/assistant/ontology suites were not runnable in this shell because the default Python is 3.9 and the installed Python 3.12/3.14 runtimes do not have pytest; earlier backend suite evidence remains in this document. No new business scenario was added.

### 13 December: Missing-tender closure preserves the source gap without implying it is unresolved

Replayed the existing SA-002 missing-tender lifecycle as Sales Auditor and Finance: the receipt and register journal supported a $10.00 Cash tender proposal, Finance approved it, transaction audit refreshed, Finance reopened and re-totaled the Store Day, and the case closed only after a fresh recheck. The first visual review found the closed case still said the unavailable tender evidence should arrive and the transaction be revalidated. The Case Overview now explains that remaining evidence gaps reflect source records on file at closure; the unavailable Tender/payment evidence row keeps its original status and reason but explains that the finding was resolved by the approved correction and audit recheck. Linked transactions stay visible in Records & evidence, but no new correction action appears against a closed case. This preserves the difference between missing original evidence and a valid, authorized correction. The synthetic desktop replay passed HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**; the Case Detail suite passed **295 tests**, and the full frontend typecheck and suite passed **1,388 tests across 108 files**; the design-system check passed. Screenshots and route audit: [initial agent findings](../exports/ui-audit/missing-tender-lifecycle-closure-clarity-2026-12-13/screens/missing-tender-agent-findings_desktop.png) · [correction balance preview](../exports/ui-audit/missing-tender-lifecycle-closure-clarity-2026-12-13/screens/missing-tender-balance-preview_desktop.png) · [closed case overview](../exports/ui-audit/missing-tender-lifecycle-closure-clarity-2026-12-13/screens/missing-tender-lifecycle_closed-case_desktop.png) · [closed case evidence](../exports/ui-audit/missing-tender-lifecycle-closure-clarity-2026-12-13/screens/missing-tender-lifecycle_closed-case-evidence_desktop.png) · [route audit](../exports/ui-audit/missing-tender-lifecycle-closure-clarity-2026-12-13/route-audit.json). All APIs were intercepted with synthetic data; no live transactions, Foundation data, corrections, or Store Days were changed. No new scenario ID was added.

### 13 December: Current backend agent and source-wait regression suites

Ran the current worktree backend code in a disposable Python 3.12 container, mounting both `backend/` and `ontology/`. Agent, assistant, and ontology suites reported **609 passed, 2 skipped**; the three ontology-draft contract tests initially could not read `/ontology/extend_sales_audit.py` because the first container run omitted that mount, then passed **3/3** when rerun with the correct read-only path. Current case decision-authorization and source-wait lifecycle tests passed **35/35**. These targeted runs validate the current source tree and complement the frontend/browser tests above; they do not change any live case or agent configuration.

### 13 December: Core audit route permissions for Sales Auditor and Finance

Replayed the same **17 core audit routes** as Sales Auditor and Finance at desktop size. Both role sweeps returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. Sales Auditor received explicit access-denied screens for ERP Foundation Data, Imports, and close controls; Finance could open Foundation Data and close controls but remained blocked from IT-only Imports. Foundation described ERP-owned references as read-only and exposed only the governed batch upload entry point; no reference edits or upload were submitted. [Sales Auditor route trace](../exports/ui-audit/core-sales-auditor-routes-current-2026-12-13/route-audit.json) · [Finance route trace](../exports/ui-audit/core-finance-routes-current-2026-12-13/route-audit.json). No business data or Foundation records changed.

### 13 December: ERP-owned Product sync through audit and Finance recheck

Replayed the existing Product-not-found case as a Sales Auditor, then used the governed Foundation batch flow to preview and apply one synthetic ERP Product row. The workflow preserved the Product code and case context, recorded a successful batch and run detail, refreshed the affected transaction audit, reopened and re-totaled the Store Day, and returned to Finance for the final linked-transaction recheck. Finance could not close the case before setup and re-total; the flow completed only after the Product was synchronized and the audit/totals were refreshed. The Foundation screenshot shows the batch history in a readable table without horizontal scrolling.

Verification: the 1440×1000 Chromium replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. The Foundation Data and Case Detail interaction suites passed **313 tests**. Artifacts: [applied ERP batch](../exports/ui-audit/product-setup-lifecycle-desktop-current-2026-12-13/screens/product-erp-batch-applied_desktop.png) · [batch process detail](../exports/ui-audit/product-setup-lifecycle-desktop-current-2026-12-13/screens/product-erp-batch-process-detail_desktop.png) · [route audit](../exports/ui-audit/product-setup-lifecycle-desktop-current-2026-12-13/route-audit.json). All API responses were synthetic/intercepted; no live ERP or business data was changed. Existing Product-not-found scenario only; no new or repeated scenario ID.

Follow-up verification on the current worktree: frontend TypeScript and **1,388 tests across 108 files** passed; the design-system check passed; `git diff --check` passed. The scenario ledger remains **50 unique IDs / 169 local references**; shared references are reported for reviewer awareness.

### 13 December: Agent provider failure remains visible in Needs attention

Replayed a saved investigation run with an HTTP 503 provider failure as Finance. The run remains in the Audit Trail, appears under **Needs attention**, and expands to show the failure summary plus the one Product lookup that completed with zero matches. The screen does not present a cause finding, and the linked case remains available for follow-up. The first browser assertion incorrectly assumed there could be only one failure; the loaded activity window can include more than one. Updated the harness to validate the displayed nonzero failure count, the active failure-only filter, and visibility of the exact provider-failure row without assuming a fixed total.

Verification: synthetic 1440×1000 Chromium replay of `/audit` returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. The screenshot captures the failure and completed lookup inline: [agent provider failure](../exports/ui-audit/agent-provider-failure-desktop-current-2026-12-13/screens/agent-provider-failure-trace-desktop.png). `node --check scripts/ui_audit_playwright.cjs` passed. Existing provider-failure behavior only; no business scenario ID or live agent setting was changed.

### 13 December: Agent Hub explains the current Finance-visible operating mode

Reviewed the Agent Hub as Finance. The status banner says AI-assisted investigations are unavailable because the provider is not configured, while rule-based evidence checks remain active. The overview agrees with that state: **0 AI-assisted runs**, **7 rules-only agents**, and no automatic duplicate resolution. Agent responsibilities and guardrails are visible in the table; Finance has read-only configuration and prompt controls covered by the Agent Hub interaction tests. No agent run or configuration was changed.

Verification: the synthetic 1440×1000 Chromium route returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. Screenshot and route audit: [Finance Agent Hub](../exports/ui-audit/agent-hub-finance-desktop-current-2026-12-13/screens/agents_desktop.png) · [route audit](../exports/ui-audit/agent-hub-finance-desktop-current-2026-12-13/route-audit.json). Existing Agent Hub role and mode behavior; no new business scenario or repeated test ID.

### 13 December: Agent Hub removes repeated empty tool sections

The desktop Agent Hub repeated **Tools · Runs directly** for every rule-only agent, although the same rows already identify the agent as rule-based and list its configured audit checks. Rule-only rows with no tools now omit that empty section, reducing repeated copy and row height. Configured tool lists remain visible, and AI-assisted agents with no configured tools still show **Tools · None** so their permissions stay explicit.

Verification: Agent Hub interaction suite passed **44 tests**; the full frontend TypeScript and **1,388 tests across 108 files** passed; Prettier and the design-system check passed. The Finance desktop replay returned HTTP 200 with **0 browser errors, 0 bad responses, and 0 overflow**. [Updated Agent Hub](../exports/ui-audit/agent-hub-compact-rule-tools-2026-12-13/screens/agents_desktop.png) · [route audit](../exports/ui-audit/agent-hub-compact-rule-tools-2026-12-13/route-audit.json). No agent setting, run, or business scenario changed.
