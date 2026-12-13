export interface CaseReviewFocusContent {
  title: string;
  detail: string;
  checks: string[];
  notice?: string;
}

export function caseReviewFocus(
  caseType: string,
  exceptionTypes: string[]
): CaseReviewFocusContent {
  const type = `${caseType} ${exceptionTypes.join(' ')}`.toLowerCase();
  if (/future_dated_transaction|future dated transaction/.test(type))
    return {
      title: 'Check the source business date',
      detail:
        'Compare the POS or OMS business date with the Store-local date at intake, using the recorded processing timestamp and ERP-synced Store timezone. Ask the source owner to correct an incorrect date; Sales Audit does not change it automatically.',
      checks: [
        'Transaction ID and source business date',
        'Processing timestamp and Store timezone from the synced Store reference',
        'Corrected source record, fresh audit, and Store Day re-total',
      ],
    };
  if (/store_not_found/.test(type))
    return {
      title: 'Verify the POS store identifier',
      detail:
        'Compare the store code in the POS transaction with the maintained Store references and source mapping. A missing or inactive reference confirms a setup mismatch, but current setup alone does not prove it was valid on the sale date. Ask the setup owner to correct or sync approved store data, then rerun audit and re-total the Store Day.',
      checks: [
        'POS transaction and source-record store code',
        'Store reference status and effective dates',
        'Source mapping or setup timing for the business date',
        'Fresh audit and Store Day totals after the approved update',
      ],
    };
  if (/register_not_found|cashier_not_found/.test(type))
    return {
      title: 'Verify the POS register or cashier identifier',
      detail:
        'Compare the identifier in the POS transaction with the active Register or Cashier references and the source mapping for this Store Day. A missing or inactive reference confirms a setup mismatch, but does not prove the cashier or register was invalid at the time of sale. Correct approved reference data or the source mapping, then rerun audit.',
      checks: [
        'POS transaction and source-record register/cashier IDs',
        'Active Register and Cashier references',
        'Source mapping or setup timing for the Store Day',
        'Fresh re-audit after an approved correction',
      ],
    };
  if (
    /high[-_ ]?value|excessive[-_ ]voids?|excessive[-_ ]refunds?|excessive[-_ ]discounts?/.test(
      type
    )
  )
    return {
      title: 'Review the configured risk-pattern finding',
      detail:
        'A high-value or repeated-activity threshold is a review signal, not proof of fraud or intent. Compare the affected source transactions with the recorded rule identity, scope, count or amount, threshold, and currency. The current approved rule does not prove which historical revision was applied; keep that limitation visible when the applied revision is unavailable. Route the evidence for authorized human review.',
      notice: 'Review signal only; it does not establish fraud or intent.',
      checks: [
        'Affected transactions and source records in scope',
        'Applied rule identity and available revision evidence',
        'Observed count or amount compared with threshold, scope, and currency',
        'Recorded reasons and other corroborating evidence',
        'Authorized human review and documented disposition',
      ],
    };
  if (/shopify_order_revision_review|shopify order financial revision/.test(type))
    return {
      title: 'Review the changed Shopify order state',
      detail:
        'Compare the original canonical order with each quarantined source revision. Separate merchandise value, cancellation state, and completed payment movement. Route any required change through an approved correction, then re-audit and reconcile the closed Store Day.',
      checks: [
        'Original and revised order amounts and financial statuses',
        'Changed line, discount, tax, and tender detail',
        'Cancellation and successful processor refund evidence',
        'Approved correction and fresh post-correction audit',
      ],
    };
  if (/invld_sadt|invalid discount type/.test(type))
    return {
      title: 'Verify the discount type against the receipt',
      detail:
        'Confirm the source discount code maps to an active discount type for this business date. Check whether the discount was a promotion or a manual adjustment.',
      checks: [
        'Source discount code and amount',
        'Active discount type and effective date',
        'Promotion or manual adjustment evidence',
      ],
    };
  if (
    /discount_exceeds_transaction|discount exceeds transaction amount|coupon exceeds transaction amount/.test(
      type
    )
  )
    return {
      title: 'Compare total discounts with the transaction amount',
      detail:
        'Add all recorded transaction discounts and compare them with the Sale amount. A strict excess is a review finding; equality passes. Confirm the POS journal and coupon detail, then wait for corrected source data to synchronize before rerunning audit and recalculating the Store Day. Do not change discount values or infer intent automatically.',
      checks: [
        'Sale amount and transaction-level discount rows',
        'Sum of all discounts and strict greater-than result',
        'POS journal and linked transaction detail',
        'Fresh audit and Store Day re-total after source correction',
      ],
    };
  if (/negative_selling_price|negative selling price/.test(type))
    return {
      title: 'Verify the negative Sale price against the POS source',
      detail:
        'Check the exact Sale line, Product code, unit price, and gross amount against its POS source record and the approved rule. Negative Return prices are not this finding. Keep the transaction unchanged until source data or its approved mapping is corrected. Re-audit and re-total after the correction.',
      checks: [
        'Transaction ID, line number, Product code, unit price, and gross amount',
        'POS source record and applicable approved rule',
        'Sale versus Return record type',
        'Corrected source, fresh audit, and Store Day re-total',
      ],
    };
  if (/tender_missing|missing tender/.test(type))
    return {
      title: 'Find the missing tender record',
      detail:
        'Confirm the source receipt or linked payment record contains the tender amount and type. If the source sent no tender row, wait for corrected source data to sync and rerun audit; never infer payment from the transaction total. Add a tender only through approved review, then re-audit.',
      checks: [
        'Tender rows in the POS receipt and linked payment evidence',
        'Tender amount and type against the transaction total',
        'Approved tender addition and fresh audit result',
      ],
    };
  if (/tender_not_found|unknown tender/.test(type))
    return {
      title: 'Verify the tender is configured for this source',
      detail:
        'Compare the receipt code with the approved tender mapping for this source. If the reference changed after case detection, confirm when the setup became effective and rerun the audit; do not treat a current mapping as proof it applied to the earlier sale or guess a replacement tender.',
      checks: [
        'Receipt tender code and amount',
        'Reference status, update time, and effective date for the sale',
        'Corrected tender detail',
      ],
    };
  if (/ttend_tti_stin|invalid tender type/.test(type))
    return {
      title: 'Match the tender type to its tender group',
      detail:
        'Check that the source tender type exists and belongs to the configured tender group before changing the receipt.',
      checks: [
        'Source tender type code',
        'Tender group membership and active state',
        'Corrected receipt tender',
      ],
    };
  if (/tender_ref_req|tender reference required/.test(type))
    return {
      title: 'Find the required tender reference',
      detail:
        'Check the source payment record for the reference required by this tender type. A source row that contains the reference contradicts the claim that the cashier skipped it; rerun the audit against that row and avoid copying the sensitive reference value into review notes. A missing reference alone does not establish why it is absent.',
      checks: [
        'Tender type and reference requirement',
        'Whether the source recorded a required reference',
        'Fresh audit result and receipt/processor match',
      ],
    };
  if (/tender_over_limit|tender over limit/.test(type))
    return {
      title: 'Check the tender amount against its configured limit',
      detail:
        'Verify the tender amount, configured limit, and any split tenders on the receipt before proposing a correction.',
      checks: [
        'Tender amount and currency',
        'Configured tender limit',
        'Other tenders on the receipt',
      ],
    };
  if (/nosale_excess|excessive no-sales/.test(type))
    return {
      title: 'Review the register drawer openings without a sale',
      detail:
        'Exceeding the configured count is a review signal, not proof of motive. A recorded reason code is a source claim, not proof of intent. Compare the cashier, register, and event times for the same store day; route repeated unexplained openings for human review.',
      checks: [
        'Count and limit for each register',
        'Cashier, register, and event times',
        'Recorded reason codes and corroborating evidence',
      ],
    };
  if (/pvoid_after_export|post void after export/.test(type))
    return {
      title: 'Reverse the exported sale downstream',
      detail:
        'The sale was sent in an export before its post void arrived. Sales Audit no longer counts it but does not send a reversal. Find the batch that carried the sale, reverse it in the receiving system, and record that reference before Finance closes the case.',
      checks: [
        'Post void and original transaction numbers',
        'Export batch and destination that carried the sale',
        'Reversal reference from the receiving system',
      ],
    };
  if (/void_no_orig|void without original/.test(type))
    return {
      title: 'Find the original transaction for this void',
      detail:
        'Match the void to an earlier sale using the original transaction number, original register, and business date. If the sale arrives in a later feed, rerun the exact match and validate the void link; a same-number sale from another register is only a candidate. Keep the case unresolved while the lookup is truncated or has no exact match.',
      checks: [
        'Void and original transaction numbers',
        'Original register and business date',
        'Unique earlier sale match or documented source correction',
      ],
    };
  if (/paidout_reason_req|missing paid-in\/?out reason/.test(type))
    return {
      title: 'Confirm why cash moved in or out of the register',
      detail:
        'Review the paid-in or paid-out event and add the source reason code. Attribute a skipped prompt only when the source explicitly records that it was skipped; a missing reason alone leaves the cause unknown. A cash declaration or deposit does not supply the missing event reason.',
      checks: [
        'Paid-in/out type and amount',
        'Source reason code',
        'Explicit prompt-skipped status, when recorded',
        'Cashier and register event detail',
      ],
    };
  if (/incomplete_feed/.test(type))
    return {
      title: 'Confirm source delivery counts and rejected records',
      detail:
        'Compare expected, received, and stored record counts separately. A complete received count with an explicitly rejected record supports ingestion rejection, while a short received count supports truncation; neither alone proves a register was offline. For Shopify, check the page/window and delivery manifest before concluding the sync is complete.',
      checks: [
        'Expected, received, and stored record counts',
        'Rejected or quarantined source rows and reasons',
        'Register poll or Shopify page/window evidence',
        'Delivery manifest and fresh replay result',
      ],
    };
  if (/missing_tran_big_gap|connector_timeout/.test(type))
    return {
      title: 'Confirm the source feed is complete',
      detail:
        'Check the source control, expected transaction range, and delivery history. Attribute timeout or credential expiry only from a scoped connector log. When the log explicitly reports expired credentials, route credential refresh to an authorized owner, then confirm a successful retry and delivery manifest before marking the feed complete.',
      checks: [
        'Source control totals and record count',
        'Expected date and transaction range',
        'Scoped connector failure and recovery status',
        'Successful retry and delivery manifest',
      ],
    };
  if (/missing_tran|sequence gap|register sequence/.test(type))
    return {
      title: 'Resolve the register transaction-number gap',
      detail:
        'Review the current observed sequence for the same store, business date, and register, including intervening void/no-sale events and source receipt times. If a late POS row now fills the gap, rerun the sequence audit and validate its exact register and transaction number. If a gap remains, ask the store to re-poll or obtain an authorized decision for a genuinely unused number. Do not close on a plausible explanation or unrelated later sale. Show every prior dismissal or restoration with its reason and actor; a dismissal does not establish feed completeness or clear this case by itself, while a restoration makes the gap active again.',
      checks: [
        'Register and exact missing number between observed boundaries',
        'POS transactions, void/no-sale events, and source receipt times',
        'Prior gap dismissal or restoration, including actor and reason',
        'Fresh sequence scan after re-poll or documented gap decision',
      ],
    };
  if (/amount_mismatch|card.?tender.?variance/.test(type))
    return {
      title: 'Compare the POS tender with its processor capture',
      detail:
        'Match the same payment reference, currency, and settlement cycle. Attribute a tip or surcharge outside POS only when the processor explicitly records it and the captured amount reconciles to the base amount plus that tip/surcharge. Keep partial capture and keying error separate, and review split tenders and configured tolerance before proposing a correction.',
      checks: [
        'POS tender amount and reference',
        'Processor base, tip/surcharge, capture amount, and currency',
        'Applied tolerance and settlement date',
      ],
    };
  if (/unmatched_sale|sale without payment/.test(type))
    return {
      title: 'Find the payment for the unmatched sale',
      detail:
        'Search processor records using the sale reference, amount, currency, and event time. An unrelated capture does not resolve this sale.',
      checks: [
        'POS sale reference and tender',
        'Matching processor capture',
        'Settlement date and currency',
      ],
    };
  if (/orphan_payment|payment without sale/.test(type))
    return {
      title: 'Identify the sale for the unmatched payment',
      detail:
        'Trace the processor payment to a POS transaction using its unique reference, amount, currency, and event time. If a matching POS row arrived after case detection, cite both records and rerun reconciliation against the current source set; keep the case open for any missing customer or merchant evidence and when more than one sale could match.',
      checks: [
        'Processor reference and amount',
        'Unique POS tender reference, amount, currency, and event time',
        'Source receipt time and fresh reconciliation result',
        'Required customer/merchant evidence',
      ],
    };
  if (/bank_variance/.test(type))
    return {
      title: 'Match the bank movement to the declared deposit',
      detail:
        'Reconcile processor gross settlement, explicit fees/chargebacks, and net bank deposit using the exact settlement reference and currency. An explicit processor fee explains the arithmetic only provisionally; verify it against the governed fee schedule before recommending an adjustment. Do not create a balancing entry.',
      checks: [
        'Processor gross settlement, fees, chargebacks, and net amount',
        'Exact bank settlement reference, amount, and currency',
        'Governed fee schedule and settlement disposition',
      ],
    };
  if (/missing_deposit|bank deposit/.test(type))
    return {
      title: 'Match the bank movement to the declared deposit',
      detail:
        'Trace the bank movement to its processor settlement and deposit schedule. A later bank posting supports a delay only when the settlement reference, amount, and currency match; rerun bank reconciliation and keep the schedule/account question open while that evidence is missing. Do not create a balancing entry.',
      checks: [
        'Exact settlement reference, posting amount, and currency',
        'Processor and bank event/receipt times',
        'Deposit schedule and expected account',
      ],
    };
  if (/display group|export usage|total export configuration/.test(type))
    return {
      title: 'Separate total calculation from display and export setup',
      detail:
        'Display grouping and export usage control presentation or downstream selection; they do not establish that a total calculated or matched correctly. Resolve the value and audit-rule result first. Review export eligibility and receiver acknowledgement only when the symptom is in export/posting.',
      checks: [
        'Calculated total and matching result',
        'Display group and export usage configuration',
        'Export job eligibility and downstream acknowledgement, if relevant',
      ],
    };
  if (/no applicable rule|no active rule|rule coverage gap/.test(type))
    return {
      title: 'Confirm whether an active audit rule covers this transaction',
      detail:
        'No applicable rule was found for the source, transaction type, location, business date, or total. Treat this as a coverage or configuration gap; do not infer the expected value or describe it as a failed comparison. Ask the rule owner to confirm the intended scope before any approved setup change.',
      checks: [
        'Source, transaction type, store/area, and business date',
        'Active rule definitions and effective dates for that scope',
        'Rule owner confirmation of intended coverage',
      ],
    };
  if (/evaluation failed|evaluation incomplete|unable to evaluate|truncated evidence/.test(type))
    return {
      title: 'Resolve the incomplete rule evaluation before disposition',
      detail:
        'The rule did not produce a complete comparison because a required input is unavailable, stale, or truncated. Show the missing dependency and retrieval boundary; do not treat the failure as a pass, a value mismatch, or a zero.',
      checks: [
        'Rule, source, and data revisions used for the attempt',
        'Missing, stale, or truncated inputs and affected scope',
        'Fresh complete evidence and a successful rerun of the active rule',
      ],
    };
  if (/raw total definition|definition restrictions|source row predicate|total joins/.test(type))
    return {
      title: 'Inspect how the total definition selects source rows',
      detail:
        'Trace the active definition revision through its source, joins, parameters, and row restrictions. Show which rows qualified or were excluded and why. If a required field or join is unavailable, mark the result unable to evaluate rather than guessing the predicate.',
      checks: [
        'Active total definition revision, source, and joins',
        'Included and excluded source row IDs with predicate outcomes',
        'Required parameters and fields present in the source evidence',
      ],
    };
  if (/combined total|total formula|combined arithmetic/.test(type))
    return {
      title: 'Trace the combined total formula and operands',
      detail:
        'Expand the configured formula in its defined order, showing each operand, sign, value, revision, and balancing level. Identify the first missing, stale, or incompatible operand. Never propose a plug to force the combined value to match.',
      checks: [
        'Ordered formula terms and plus/minus signs',
        'Operand values, revisions, and compatible balancing levels',
        'Recalculated combined result and first unavailable operand',
      ],
    };
  if (/required over.?short total|missing ovrsht|system.required total/.test(type))
    return {
      title: 'Check required over/short definitions',
      detail:
        'Treat a missing required definition as a setup blocker, not a store variance. Verify the active balancing option: store-level balancing requires OVRSHT_S, while register or cashier balancing requires OVRSHT_B. Route the setup change through its approved owner, then recalculate.',
      checks: [
        'Active global balancing level and the option that requires the total',
        'OVRSHT_S or OVRSHT_B definition, scope, and active revision',
        'Approved setup correction and a fresh total calculation',
      ],
    };
  if (/missing_gl_posting|missing gl posting/.test(type))
    return {
      title: 'Provide audited totals to Finance',
      detail:
        'Sales Audit provides audited Store Day totals and the export reference. Finance owns posting, acknowledgment, and accounting-period reconciliation; review and resolve the issue in the financial system.',
      checks: [
        'Store Day is closed and its totals are current',
        'Audited totals export status and reference',
        'Finance has the export reference and source totals for follow-up',
      ],
    };
  if (/gl_variance|general ledger|gl posting/.test(type))
    return {
      title: 'Provide audited totals to Finance',
      detail:
        'Sales Audit owns source checks and audited Store Day totals. Finance owns account mapping, posting status, and financial reconciliation; use the audited totals export as the source for Finance review.',
      checks: [
        'Store Day source totals and close status',
        'Audited totals export status and reference',
        'Finance has the affected store, date, currency, and source totals',
      ],
    };
  if (/stale total|total revision changed|superseded total|stale calculation/.test(type))
    return {
      title: 'Refresh the total comparison after a revision change',
      detail:
        'The prior comparison may use a superseded total definition, source snapshot, or calculation version. Identify what changed, mark earlier conclusions stale, and rerun the approved current definition before recommending resolution.',
      checks: [
        'Prior and current definition/source revisions',
        'Calculation timestamp and current total version',
        'Fresh comparison under the active approved rule',
      ],
    };
  if (/missing calculated total|calculated total missing|calculation produced no total/.test(type))
    return {
      title: 'Find why the calculated total is missing',
      detail:
        'Check whether the active definition applies to this store and business date, then verify its source, required joins, parameters, and calculation status. The POS declaration cannot stand in for a calculated value; treat the missing result as unknown and rerun only after required inputs are complete.',
      checks: [
        'Applicable total definition and active revision',
        'Required source rows, joins, parameters, and balancing level',
        'Calculation status and a fresh result from complete inputs',
      ],
    };
  if (/missing (pos )?declaration|declared total missing/.test(type))
    return {
      title: 'Find the missing POS declaration',
      detail:
        'Check the POS delivery boundary, control manifest, and declaration-to-total mapping. Do not derive or copy a declaration from the calculated total; the declared side stays unknown until its source is available.',
      checks: [
        'Missing POS-declared total identity and source mapping',
        'POS delivery boundary and control manifest',
        'Fresh declaration from the source or documented source-owner response',
      ],
    };
  if (/missing_source_side/.test(type))
    return {
      title: 'Find the missing side of the total comparison',
      detail:
        'Identify whether the POS declaration or calculated total is absent, then check its source delivery, mapping, and active definition. An absent side is unknown, not zero; wait for the missing evidence before comparing or adjusting values.',
      checks: [
        'Missing POS declaration or calculated total identity',
        'Source delivery boundary and control manifest',
        'Active total definition and source mapping',
      ],
    };
  if (/ambiguous (total )?(counterpart|mapping)|multiple total mappings|ambiguous_match/.test(type))
    return {
      title: 'Resolve the ambiguous total mapping before comparing values',
      detail:
        'Several definitions or declarations may match. Compare total IDs, source mapping, currency, business date, and balancing grain; do not choose the closest name or amount. Keep the case pending until the rule/configuration owner confirms the intended pair.',
      checks: [
        'Candidate total IDs and active revisions',
        'Source mapping, currency, date, and balancing grain',
        'Rule/configuration owner confirmation',
      ],
    };
  if (
    /offsetting (register|cashier) variances|store aggregate hides|balancing grain mismatch/.test(
      type
    )
  )
    return {
      title: 'Compare totals at the active register or cashier grain',
      detail:
        'A store-level net can hide overages and shortages that offset across registers or cashiers. Compare each declared/calculated pair by the configured balancing key and currency, then show the store roll-up separately; do not clear dimension-level exceptions from a matching aggregate.',
      checks: [
        'Configured balancing level and exact register/cashier keys',
        'Declared, calculated, and signed variance for each key',
        'Store roll-up shown separately from unresolved dimension variances',
      ],
    };
  if (
    /balancing_variance|declared total|pos declared/.test(type) &&
    !/accountable.?for|accounted.?for|ovrsht|over.?short/.test(type)
  )
    return {
      title: 'Compare declared and calculated totals at the same level',
      detail:
        'Match the same total, store, business date, currency, and configured balancing level. Show a missing declaration as missing evidence, never as zero, and keep the signed variance visible.',
      checks: [
        'POS-declared total and source control',
        'Calculated total and active definition',
        'Store, register/cashier, currency, and signed variance',
      ],
    };
  if (/overlapping location traits|location trait overlap|trait overlap/.test(type))
    return {
      title: 'Check overlapping location traits without treating them as duplicate sales',
      detail:
        'A store can match more than one configured trait and should still contribute once to a total definition. Compare the matching traits and contribution count; distinguish a duplicate total contribution from duplicate transaction records. Do not remove store traits without approved setup review.',
      checks: [
        'Store traits and definition trait set',
        'Contribution count for this store and total revision',
        'Transaction duplicate evidence checked separately',
      ],
    };
  if (/count vs sum|aggregation sign|zero.?value total|negative total inclusion/.test(type))
    return {
      title: 'Verify how this total counts or sums signed values',
      detail:
        'Read the active aggregation and row restrictions before comparing amounts. A count records qualifying rows; a sum adds their signed amounts. Check negative, zero, and positive cases against the exact predicate and source snapshot; do not infer inclusion from the displayed total alone.',
      checks: [
        'Active aggregation: count or sum',
        'Sign/zero predicate and qualifying row count',
        'Included source rows and signed amount basis',
      ],
    };
  if (/effective.?date mismatch|location trait|store area boundary|scope mismatch/.test(type))
    return {
      title: 'Check whether the total applies to this store and business date',
      detail:
        'Compare the store area and location traits with the definition scope, then check the business date against its inclusive start and end dates and active revision. Treat an out-of-scope total as not applicable, not as a zero-valued calculation; do not widen dates or store eligibility without approved setup intent.',
      checks: [
        'Store area and matching location traits',
        'Business date and inclusive definition start/end dates',
        'Active total revision and approved applicability',
      ],
    };
  if (/rule stopped|stop rule|later rules skipped/.test(type))
    return {
      title: 'Resolve the stop rule before reviewing skipped totals',
      detail:
        'An earlier configured rule stopped evaluation, so later totals may have no current result. Identify the stopping rule and the rules it skipped, address that finding first, then rerun the configured rule order. Do not treat skipped rules as passed or as zero.',
      checks: [
        'Stopping rule ID, order, and current result',
        'Later rules skipped by the stop condition',
        'Fresh ordered evaluation after the stop finding is resolved',
      ],
    };
  if (/configured_rule_variance|rule breach/.test(type))
    return {
      title: 'Review the configured audit rule and its source rows',
      detail:
        'Read the active rule definition, scope, and threshold, then compare the matched source rows with the calculated store-day value.',
      checks: [
        'Rule definition and effective dates',
        'Matched source rows and scope',
        'Calculated value, threshold, and variance',
      ],
    };
  if (/tran_out_bal|out.?of.?balance|transaction imbalance/.test(type))
    return {
      title: 'Find what makes the receipt out of balance',
      detail:
        'Compare the header, item, discount, tax, and each tender row with receipt or settlement evidence. Recommend Tender amount only when evidence identifies that row, header Amount only when it proves the header is wrong, and Add tender only for an evidenced missing row. If the cause is unverified, keep it inconclusive; never guess a balancing value. After approval, re-audit, re-total the Store Day, and require Finance recheck.',
      checks: [
        'Signed header, item, discount, and tax totals',
        'Exact tender row and its source or settlement evidence',
        'Correction target follows the evidence: tender row, header, or missing tender',
        'Re-audit, Store Day re-total, and Finance recheck after approval',
      ],
    };
  if (/discount_exceeds_item_price|discount exceeds item price/.test(type))
    return {
      title: 'Check the discount allocation against the item line',
      detail:
        'Compare discounts assigned to each item with that same line’s recorded gross amount. Confirm the receipt, promotion, and allocation before proposing a correction; an overage is a review finding, not proof of intent.',
      checks: [
        'Affected Product line and recorded gross amount',
        'Discounts allocated to that exact line',
        'Receipt or promotion evidence for the allocation',
        'Approved correction, fresh audit, and Store Day re-total',
      ],
    };
  if (/disc_reason_req|discount|manual discount/.test(type))
    return {
      title: 'Verify the manual discount',
      detail:
        'Confirm the discount was entered intentionally and has a reason. Check that a promotion or coupon was not recorded as a manual discount.',
      checks: ['Discount type and amount', 'Reason and operator', 'Promotion or coupon reference'],
    };
  if (/item_detail_missing|item detail missing/.test(type))
    return {
      title: 'Recover the missing item detail',
      detail:
        'Compare loaded item lines with a source-declared expected count when available. If the source count or completeness is unknown, keep it unverified until the full POS journal or receipt detail is synchronized; never invent Product lines. Re-audit and refresh Store Day totals before closure.',
      checks: [
        'Original POS record and receipt',
        'Source-declared and loaded line counts, when provided',
        'Complete source detail; otherwise mark partial completeness unverified',
        'Source status and field mapping',
        'Re-audit result and current Store Day totals',
      ],
    };
  if (/sku|upc_not_found|upc not found|item not found|unknown item/.test(type))
    return {
      title: 'Identify the missing or unknown product',
      detail:
        'If the code is wrong, correct it to a confirmed active Product. If the Product is missing, wait for approved setup, then re-audit. If POS sent no code, correct the source record and sync it before re-audit. Never guess a replacement.',
      checks: ['POS product code and receipt line', 'Product status and setup timing'],
    };
  if (/return.?over.?sold|return exceeds|return_over_sold/.test(type))
    return {
      title: 'Check returned quantity against the original sale',
      detail:
        'Compare cumulative linked return quantity with the sold quantity for each item. Only a strict excess is over-sold; equality is within the sold quantity. Keep a wrong-sale hypothesis open until the source linkage is verified, and review the specific return that crosses the limit.',
      checks: [
        'Original sale quantity by item',
        'Cumulative quantity across all linked returns',
        'Exact boundary or excess and the return that crosses it',
        'Verified original-sale linkage',
      ],
    };
  if (/return_link_unresolved|return sale link unresolved/.test(type))
    return {
      title: 'Resolve the original-sale link',
      detail:
        'The Return supplied an original-sale reference, but no unique approved Sale link is available yet. Check the exact reference and source system. If the Sale record is not available, keep the link unverified until corrected or synchronized source data arrives; review the cross-Store policy when relevant. Never attach a nearby candidate by guess.',
      checks: [
        'Supplied original-sale reference and Return source record',
        'Exact Sale candidates from the same source system',
        'Current cross-Store matching policy, if applicable',
        'Fresh link and audit result after source data is synchronized',
      ],
    };
  if (/return[_ ]ref[_ ]req|return reference required/.test(type))
    return {
      title: 'Recover the original-sale reference for this return',
      detail:
        'Check the receipt and original POS record for the exact sale identifier. A missing reference does not prove that no original sale exists, and a supplied reference with no matching sale is a separate issue. Keep the case open until corrected source detail is synchronized or an authorized correction is supported; never guess or attach a candidate sale. Re-audit the corrected return against the approved rule.',
      checks: [
        'Return transaction ID, register, and transaction number',
        'Original POS record and receipt reference',
        'Exact sale match in the same store and supported date scope',
        'Fresh approved-rule result after corrected return detail arrives',
      ],
    };
  if (/shopify_refund_manual_review/.test(type))
    return {
      title: 'Route the Shopify refund for human review',
      detail:
        'The refund evidence is ambiguous or incomplete. Check prior sales-audit decisions for this exact Shopify order and keep duplicate or conflicting outcomes visible. An authorized reviewer must confirm or supersede an earlier decision before relying on it. Compare the order and refund events with the original sale and linked processor state; keep the case open and do not initiate another refund.',
      checks: [
        'Shopify order ID and refund event history',
        'Prior decision for the exact Shopify order, including conflicts',
        'Original sale and linked processor refund state',
        'Human payment/merchant decision; no duplicate refund',
      ],
    };
  if (/shopify_overage_refund/.test(type))
    return {
      title: 'Investigate the refund amount above the supported return',
      detail:
        'Compare cumulative refunds with the original sale and prior refunds for the same order and item. Attribute excess to shipping, fees, or discounts only when the refund breakdown explicitly records them; keep a multiple-refund hypothesis open until the related refund history is complete. Do not issue, repeat, or net another refund until the excess and its payment status are confirmed.',
      checks: [
        'Original sold amount and item quantity',
        'All related Shopify and processor refund IDs',
        'Explicit shipping/fee/discount breakdown and cumulative amount',
        'Excess amount and payment state',
      ],
    };
  if (/shopify_partial_refund/.test(type))
    return {
      title: 'Reconcile the partial refund and remaining balance',
      detail:
        'Compare the Shopify requested refund with the processor-confirmed amount and cumulative refunded balance. Attribute a customer-requested partial return or item unavailability only from an explicit reason or corroborating line evidence; the partial amount alone does not establish the cause. Keep an outstanding difference visible and do not treat a partial capture as a complete refund.',
      checks: [
        'Requested and processed refund amounts',
        'Original order and item-level return amounts',
        'Recorded refund reason or item availability evidence',
        'Cumulative refund balance and processor state',
      ],
    };
  if (/shopify_unmatched_refund/.test(type))
    return {
      title: 'Link the Shopify refund to its original sale',
      detail:
        'Match by exact Shopify order/refund identity, event time, and source receipt time, then verify the processor refund state. If the matching order snapshot arrived after case detection, rerun the match: this supports late synchronization and contradicts deletion only while the current order snapshot exists. Keep manual refund review in place; amount similarity alone is not sufficient.',
      checks: [
        'Shopify order and refund IDs',
        'Order/refund event time and source receipt time',
        'Original POS sale and item linkage',
        'Processor refund reference and state',
      ],
    };
  if (/shopify_eod_total_mismatch/.test(type))
    return {
      title: 'Reconcile the Shopify day total to its order events',
      detail:
        'Compare the day-total snapshot with orders, edits, cancellations, and refunds inside the configured business-date cutoff. Check feed completeness and timezone before attributing a value difference to an order change.',
      checks: [
        'Shopify day-total snapshot and source revision',
        'Order edits, cancellations, and refund events',
        'Business-date cutoff, timezone, and sync completeness',
      ],
    };
  if (/shopify_possible_duplicate_order|possible duplicate/.test(type))
    return {
      title: 'Review the possible duplicate order without excluding either sale',
      detail:
        'A similarity match is only a candidate. Compare separate order IDs, customer and item details, timestamps, and payment/refund state. Two paid orders with separate payment references are two paid records, but they do not prove customer intent or a retry by themselves. Keep both orders in the day total until a human confirms the correct outcome.',
      checks: [
        'Both order IDs and order timelines',
        'Customer, items, amounts, payment state, and payment references',
        'Checkout/session or processor evidence for intent vs retry',
        'Keep both orders counted until a Sales Auditor confirms the duplicate',
      ],
    };
  if (/shopify_duplicate_order|exact duplicate/.test(type))
    return {
      title: 'Confirm the exact duplicate before excluding a copy',
      detail:
        'Verify one unique original and compare the complete transaction fingerprint, including lines, taxes, tenders, amount, and payment references. Any difference or missing detail keeps the case in human review.',
      checks: [
        'Unique original and duplicate source identity',
        'Complete line, tax, tender, and amount fingerprint',
        'Payment side effects and retained audit lineage',
      ],
    };
  if (/duplicate/.test(type))
    return {
      title: 'Confirm which sale belongs in the day total',
      detail:
        'A matching register and transaction number identifies a candidate only. Require one unique original and a complete transaction fingerprint. Any mismatch, missing detail, or ambiguous match keeps both sales counted and the case in human review.',
      checks: [
        'Unique original by source, Store, business date, and transaction identity',
        'Complete header, item, discount, tax, and tender fingerprint',
        'Keep both sales counted when any check differs or is missing',
        'Exact-match disposition and Store Day totals after review',
      ],
    };
  if (/timing|settlement/.test(type))
    return {
      title: 'Match the delayed payment or refund',
      detail:
        'Compare the same payment reference, amount, submission timestamp, explicit cutoff, processor status, and next settlement cycle. A refund submitted after its recorded cutoff supports cutoff timing; do not label normal next-cycle settlement as processor delay without supporting evidence.',
      checks: [
        'Payment or refund reference',
        'Amount and refund submission timestamp',
        'Explicit cutoff and processor settlement status',
        'Next eligible settlement cycle',
      ],
    };
  if (/refund|return|missing evidence/.test(type))
    return {
      title: 'Trace the refund back to its sale',
      detail:
        'Check that the return, processor record, and bank movement refer to the same transaction.',
      checks: [
        'Original sale reference',
        'Refund amount and tender',
        'Processor and bank settlement',
      ],
    };
  if (/card|visa|capture|tender|payment/.test(type))
    return {
      title: 'Reconcile tender amounts and captures',
      detail:
        'Review each tender against its capture, then check whether small differences accumulate across the day.',
      checks: [
        'Tender amount and type',
        'Capture reference and settlement date',
        'Store day total and declared amount',
      ],
    };
  if (/accountable.?for|accounted.?for|ovrsht|over.?short balance/.test(type))
    return {
      title: 'Rebuild the accountable and accounted-for totals',
      detail:
        'Show each configured total in its group with the configured add/subtract sign. Calculate accountable minus accounted-for from the current balancing-level values; positive is short and negative is over. An absent group is not a zero balance.',
      checks: [
        'Accountable-for components and operator signs',
        'Accounted-for components and operator signs',
        'Current register/cashier/store level and signed over/short',
      ],
    };
  if (/cash|deposit|over.?short/.test(type))
    return {
      title: 'Reconcile the count to the deposit',
      detail:
        'Compare declarations, paid-outs or safe drops, recounts, and banked cash for the same register and day.',
      checks: [
        'Latest accepted count',
        'Paid-outs and safe drops',
        'Deposit amount and bag reference',
      ],
    };
  if (/tax/.test(type))
    return {
      title: 'Trace the tax total to source lines',
      detail:
        'Compare each line’s taxable base, code, rate, exemption, and rounded tax with the reference effective on the business date. A current rate outside that date does not explain the historical sale; do not change a tax code or rate from the receipt amount alone.',
      checks: [
        'Line taxable base, rate, exemption, and rounded tax amount',
        'Tax jurisdiction and effective dates for the business date',
        'Tax summary and calculated-versus-declared total',
      ],
    };
  if (/store.?day|not.?ready|marker|control/.test(type))
    return {
      title: 'Check the missing close requirement',
      detail:
        'Find the required source control or day-close marker, then refresh the store day after it arrives.',
      checks: [
        'Required feed or marker',
        'Business date and store',
        'Readiness after the next refresh',
      ],
    };
  if (/sales.?clear|remote|marketplace/.test(type))
    return {
      title: 'Check the sales clearing components',
      detail:
        'Verify register and store area, included merchandise, and any shipping or expense deductions.',
      checks: [
        'Store area and register',
        'Merchandise versus non-merchandise',
        'Declared clearing amount',
      ],
    };
  return {
    title: 'Trace the variance before deciding',
    detail:
      'Use the source records, configured rule, and store-day totals to confirm what changed.',
    checks: [
      'Exception and rule',
      'Source records and evidence',
      'Store-day amount and close impact',
    ],
  };
}

export function caseReviewFocuses(caseType: string, exceptionTypes: string[]) {
  const counts = new Map<string, number>();
  for (const type of exceptionTypes) counts.set(type, (counts.get(type) ?? 0) + 1);
  const genericExceptionTypes = new Set([
    'AMBIGUOUS_MATCH',
    'BALANCING_VARIANCE',
    'CONFIGURED_RULE_VARIANCE',
    'EVALUATION_FAILED',
    'MISSING_SOURCE_SIDE',
    'RULE_STOPPED',
  ]);
  return [...counts.entries()].map(([exceptionType, count]) => ({
    exceptionType,
    count,
    focus: caseReviewFocus(
      counts.size === 1 || genericExceptionTypes.has(exceptionType) ? caseType : '',
      [exceptionType]
    ),
  }));
}

export function CaseReviewFocus({
  focus,
  focuses = [],
}: {
  focus: CaseReviewFocusContent;
  focuses?: {
    exceptionType: string;
    count: number;
    label: string;
    focus: CaseReviewFocusContent;
  }[];
}) {
  return (
    <section className="case-review-focus" aria-labelledby="case-review-focus-title">
      <div className="case-review-focus-mark" aria-hidden="true">
        i
      </div>
      <div>
        <div className="case-review-focus-heading">
          <h2 id="case-review-focus-title">Review focus</h2>
          {focuses.length <= 1 && <b>{focus.title}</b>}
        </div>
        {focuses.length > 1 ? (
          <div className="case-review-focus-list">
            {focuses.map((item) => (
              <section key={item.exceptionType} aria-label={`${item.label} review focus`}>
                <b>
                  {item.label}
                  {item.count > 1 ? ` (${item.count})` : ''}
                </b>
                <strong>{item.focus.title}</strong>
                {item.focus.notice && (
                  <p
                    className="case-review-focus-notice"
                    role="note"
                    aria-label={item.focus.notice}
                  >
                    {item.focus.notice}
                  </p>
                )}
                <div className="case-review-focus-checks">
                  <b>Checks ({item.focus.checks.length})</b>
                  <ul>
                    {item.focus.checks.map((check) => (
                      <li key={check}>{check}</li>
                    ))}
                  </ul>
                </div>
              </section>
            ))}
          </div>
        ) : (
          <>
            {focus.notice && (
              <p className="case-review-focus-notice" role="note" aria-label={focus.notice}>
                {focus.notice}
              </p>
            )}
            <div className="case-review-focus-checks">
              <b>Checks ({focus.checks.length})</b>
              <ul>
                {focus.checks.map((check) => (
                  <li key={check}>{check}</li>
                ))}
              </ul>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
