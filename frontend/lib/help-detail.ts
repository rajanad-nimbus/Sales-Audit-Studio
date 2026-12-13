/**
 * Extended user-guide content layered on top of the short steps in `help.ts`.
 * Kept separate so the in-app Help dialog stays brief while the User Guide page can go deeper.
 * Terminology follows CONTEXT.md and documents/AUDIT_PROCESS.md.
 */

export interface HelpTroubleshooting {
  problem: string;
  fix: string;
}

export interface HelpTopicDetail {
  /** When to use this screen and what it is for. */
  purpose?: string;
  /** What should be true before you start. */
  before?: string[];
  /** What “done” looks like. */
  result?: string;
  /** Practical advice and common pitfalls. */
  tips?: string[];
  troubleshooting?: HelpTroubleshooting[];
  /** Related screen paths, shown as links when the user can open them. */
  related?: string[];
}

export interface HelpConcept {
  term: string;
  meaning: string;
}

export interface HelpBasicsSection {
  title: string;
  body?: string;
  points?: string[];
}

/** “Start here” orientation shown at the top of the User Guide. */
export const GUIDE_BASICS: HelpBasicsSection[] = [
  {
    title: 'How Sales Audit Studio works',
    body: 'Sales Audit Studio receives sales from your selling sources, groups them by store and business date into a Store Day, calculates totals, checks them against audit rules, and sends audited results to Finance.',
    points: [
      'Load: POS and online (OMS) feeds arrive in Imports. Anything invalid is set aside in quarantine rather than posted.',
      'Close: a Store Day closes operationally once its source boundary is met (for POS, the required register close events; for online, the configured local cutoff) and current totals exist.',
      'Reconcile: after close, received sales are compared with source controls and processor and bank evidence. Differences become follow-up cases; they do not reopen the day.',
      'Audit: rules raise audit errors, which are grouped into cases. A day is marked Audited automatically when its data is complete, its totals are current, and nothing is open. There is no manual auditor sign-off.',
      'Deliver: audited totals are sent to Finance from Exports. A receipt confirms delivery only; Finance owns ledger posting.',
    ],
  },
  {
    title: 'Who does what',
    points: [
      'Sales Auditor: validates data, investigates exceptions and cases, proposes corrections, and requests overrides with a rationale.',
      'Finance: approves or rejects corrections and overrides, approves control changes, and owns financial close approval.',
      'IT Admin: manages feeds and integrations, reference data uploads, destinations, system access and configuration.',
      'Viewer: read-only. Anyone without an assigned business role, or with a retired role, is treated as a Viewer.',
      'Your menu and this guide show only what your role can open. If a screen or workflow is missing, ask an administrator whether your business role should change.',
    ],
  },
  {
    title: 'Rules that apply everywhere',
    points: [
      'Source records are never rewritten. Fixes go through a correction proposal that keeps the original and records the evidence.',
      'Independent approval: the person who proposes a correction, override, or control change cannot approve it. A different authorized person decides.',
      'Every governed change asks for a reason and is written to the Audit Trail, which cannot be edited.',
      'Reference data (products, stores, registers, cashiers, calendars, tenders, tax) is owned by your ERP. You review and apply synced uploads; you do not edit those records by hand.',
      'The business date of a transaction never changes after receipt. Moving a sale to another day is a reversal plus a new transaction.',
      'Filters and many queues are kept in the page link. Copy the address to hand an exact view to a colleague.',
    ],
  },
  {
    title: 'Adapting Sales Audit Studio to your organization',
    body: 'Configuration is role-gated and reviewed, so changes are safe to make deliberately and easy to trace.',
    points: [
      'Match your sources first: set up each feed, its delivery mode (end-of-day or trickle polling), and online cutoff times under Settings → Integrations.',
      'Keep reference data current by uploading ERP exports in Foundation Data; affected Store Day totals are revalidated or marked stale.',
      'Tune what counts as an exception with totals, threshold rules and transaction rules in Settings → Controls. Preview the impact on real days before you submit.',
      'Set tolerances and period-close policy to match the finance calendar, and tender and retention policy to match your jurisdiction.',
      'Use Page and module availability to switch off screens your organization does not use. Administrators always keep access.',
      'Promote configuration between environments as a reviewed package from Exchange rather than re-keying it.',
      'Each user can set regional formats, theme, contrast and text size in My Preferences.',
    ],
  },
];

/** Plain-language definitions of terms used across screens. */
export const GUIDE_GLOSSARY: HelpConcept[] = [
  {
    term: 'Store Day',
    meaning:
      'One store (or online source) on one business date. It is the unit of totals, audit and close.',
  },
  {
    term: 'Data status',
    meaning:
      'Whether the day’s feeds are complete, based on received transactions, source control totals and unresolved feed gaps.',
  },
  {
    term: 'Audit status',
    meaning:
      'Where the day is in audit: needs re-totalling, has pending errors, is totaled, or is Audited.',
  },
  {
    term: 'Operational close',
    meaning:
      'The source day is finished and current totals exist. Open errors or reconciliation cases do not block it.',
  },
  {
    term: 'Financial close approval',
    meaning:
      'A separate Finance decision that signs off the audited financial result after operational close.',
  },
  {
    term: 'Audit error',
    meaning:
      'A rule finding on a transaction or day. Errors are grouped into cases for investigation.',
  },
  {
    term: 'Case',
    meaning:
      'A collection of related exceptions with the evidence and decision needed to resolve them.',
  },
  {
    term: 'Override',
    meaning:
      'A reasoned request to accept an audit error. A different Finance user must approve it.',
  },
  {
    term: 'Correction',
    meaning:
      'A proposed change to a transaction or its detail rows. Approval marks the day’s totals stale so they are recalculated.',
  },
  {
    term: 'Quarantine',
    meaning: 'Incoming records that failed validation and were held back from posting.',
  },
  {
    term: 'Over / Short',
    meaning:
      'The difference between declared cash and calculated cash for a register, cashier, store or day.',
  },
  {
    term: 'Total definition',
    meaning:
      'A governed recipe that sums or counts selected transaction fields to produce a Store Day total.',
  },
  {
    term: 'Worksheet',
    meaning: 'A draft control change that is not active until independently approved.',
  },
  {
    term: 'Stale totals',
    meaning:
      'Totals that no longer reflect the data (for example after a correction) and must be recalculated.',
  },
];

/** Deeper, per-screen guidance keyed by the same path used in HELP_TOPICS. */
export const TOPIC_DETAILS: Record<string, HelpTopicDetail> = {
  '/': {
    purpose: 'Your starting point each day: what needs attention across stores, in priority order.',
    tips: [
      'Work from the oldest unfinished business date forward so later days are not built on unresolved ones.',
      'Open items from here rather than searching, so you keep the context of why they were flagged.',
    ],
    related: ['/store-days', '/actions', '/audit-errors'],
  },
  '/store-days': {
    purpose:
      'Use this to see whether each store and business date is complete, totaled and audited, and to act on what is outstanding.',
    before: [
      'The expected POS or online feeds for the date have been loaded (check Imports).',
      'You know which store and business date you are reviewing.',
    ],
    result:
      'The day shows current totals, no open work, and an Audited status. The system sets Audited itself once those conditions hold.',
    tips: [
      'Filter by data status first. A day with incomplete feeds will produce misleading totals and errors.',
      'A day that needs re-totalling has stale totals, usually after an approved correction or a control change. Recalculate before judging variances.',
      'Use Explain on a variance to record why it is acceptable, rather than leaving it unexplained.',
      'Audit findings are follow-up work and do not hold operational close once the source boundary is met and totals are current.',
      'A Store Day opened by mistake can be removed by IT only while it has no transactions, events, cases, cash activity, totals or closure requests. Otherwise it is retained.',
    ],
    troubleshooting: [
      {
        problem: 'The day is not closing.',
        fix: 'Check the readiness panel. For POS, every required register close event must have arrived; for online, the cutoff time must have passed. Totals must also be current.',
      },
      {
        problem: 'A register is missing from readiness.',
        fix: 'If an expected register roster is synced from your ERP, every listed register must send a close event even with no other activity. Confirm the feed, then ask IT whether the roster is correct.',
      },
      {
        problem: 'Totals look wrong after a correction.',
        fix: 'Approved corrections mark totals stale. Recalculate the day and review the Total Audit Trail for the before and after values.',
      },
    ],
    related: ['/imports', '/audit-errors', '/cash-office', '/exports'],
  },
  '/imports': {
    purpose:
      'Use this to load files, watch scheduled deliveries, and trace any record from arrival through validation to the store day.',
    before: [
      'Know the source and the file contract it must match.',
      'Run a preflight first if you are unsure; it reports file issues without posting anything.',
    ],
    result:
      'Accepted records are reconciled into their store days, and rejected or duplicate records are accounted for with a reason.',
    tips: [
      'Quarantined records were not posted. Fix the cause at the source or reference data and resubmit; do not expect them to appear on their own.',
      'Duplicates are expected when a source resends a file and are not an error by themselves.',
      'Copy a batch run link into a handoff so the next person opens the exact run.',
      'Trickle-polled sources create many small deliveries per day; end-of-day sources send one or a few.',
    ],
    troubleshooting: [
      {
        problem: 'A file was rejected.',
        fix: 'Open its validation findings. Common causes are a wrong column layout, an unknown store or tender in reference data, or a malformed date.',
      },
      {
        problem: 'Records quarantined for an unknown store, product or tender.',
        fix: 'The reference value is missing from synced data. Update it in your ERP, apply the sync in Foundation Data, then resubmit.',
      },
      {
        problem: 'Automatic reconciliation failed after an upload.',
        fix: 'Retry reconciliation for that business date from the upload result, and check System Health if it fails again.',
      },
    ],
    related: ['/diagnostics/health', '/foundation', '/store-days'],
  },
  '/audit-errors': {
    purpose:
      'Use this to see which audit rules are firing, how often, and to open the cases they created.',
    tips: [
      'Sort by frequency to find recurring causes. One rule failing everywhere usually points to a data or configuration issue, not many separate problems.',
      'Each error has its own page describing the rule and its override and export-impact settings.',
      'An unresolved error can hold affected transactions or totals from selected export destinations while others are still delivered.',
      'A finding that only requests evidence, such as an unresolved return link, does not by itself mean the transaction is invalid.',
    ],
    troubleshooting: [
      {
        problem: 'An error should have cleared after my fix.',
        fix: 'Use Refresh audit errors on the transaction, or re-total the day, so the rules run against the corrected data.',
      },
    ],
    related: ['/cases', '/transactions', '/corrections'],
  },
  '/cases': {
    purpose:
      'Use this to investigate grouped exceptions and record the decision that resolves them.',
    before: ['Review the linked transactions and their source evidence.'],
    result:
      'Every exception in the case is corrected, overridden or otherwise resolved, and the decision is recorded.',
    tips: [
      'To override an error, a Sales Auditor requests it with a rationale. A different Finance user approves or rejects it; you cannot review your own request.',
      'When a correction changes a case’s amounts, the case is held from export until Finance reviews them. A closed case needs a follow-up case.',
      'Save a filtered view to reopen the same queue later on any device.',
    ],
    related: ['/audit-errors', '/transactions', '/corrections', '/actions'],
  },
  '/actions': {
    purpose: 'One queue for cases, approvals and overdue items so nothing waits unnoticed.',
    tips: [
      'Approvals assigned to you never include your own proposals; those go to another approver.',
      'Check the queue again after acting to confirm the item left your list.',
    ],
    related: ['/cases', '/corrections'],
  },
  '/transactions': {
    purpose:
      'Use this to inspect a single transaction: its items, tenders, tax, references and revision history.',
    tips: [
      'Search by receipt reference when a customer or store quotes one; use register and cashier to narrow a busy day.',
      'The transaction audit trail shows comments, related case decisions and correction events in order.',
      'Compare the transaction with its store-day totals to see whether it explains a variance.',
      'For a nonzero sale with no tender rows, find source evidence of how the customer paid before adding a tender; the missing row alone does not prove it.',
    ],
    related: ['/corrections/new', '/audit-errors', '/store-days'],
  },
  '/corrections': {
    purpose:
      'Use this to propose, review and decide changes to transactions without altering source records.',
    before: [
      'Gather the evidence (receipt, tender slip, source export) that supports the change.',
      'Identify the exact transaction or detail row to change.',
    ],
    result:
      'An independent Finance approver accepts or rejects the proposal, the day’s totals are recalculated, and the related error clears or is explained.',
    tips: [
      'State the reason precisely. Reviewers decide from the proposed before-and-after values and your evidence.',
      'You cannot approve your own proposal.',
      'For a missing transaction, include item lines, line tax, discounts and split tenders from the receipt. Any detail-to-header variance is kept as Unbalanced evidence.',
      'After approval, verify recalculated totals and the store-day audit result.',
    ],
    troubleshooting: [
      {
        problem: 'I cannot approve a correction.',
        fix: 'Approvals require a Finance user who did not propose it. Ask another authorized approver.',
      },
      {
        problem: 'The error is still there after approval.',
        fix: 'Refresh audit errors for the transaction or recalculate the store day.',
      },
    ],
    related: ['/transactions', '/store-days', '/cases'],
  },
  '/foundation': {
    purpose:
      'Use this to review and apply synced reference data such as products, stores, tenders, tax and calendars.',
    before: ['Export the current records from your ERP in the template format.'],
    result:
      'The upload validates cleanly, is applied, and affected store-day totals are revalidated or marked stale.',
    tips: [
      'Reference records are owned by the ERP. Fix the source, then re-upload; do not expect to edit rows here.',
      'Validate first and resolve every row-level error before applying.',
      'A product with no effective date range does not prove it was valid on a past date.',
    ],
    related: ['/imports', '/store-days'],
  },
  '/cash-office': {
    purpose:
      'Use this to compare declared cash with calculated balances, review Over / Short, and manage vouchers.',
    tips: [
      'Start from the biggest Over / Short groups. Summary totals cover the full filtered set even though the table pages.',
      'Record a reason for every adjustment so the balance is explainable later.',
      'Voucher escheat is Finance-confirmed. Eligibility and routing are rechecked at confirmation, and a stale preview rejects the whole batch.',
      'Export the complete filtered result for sharing; the page shows only one page of groups at a time.',
    ],
    related: ['/ach', '/store-days'],
  },
  '/ach': {
    purpose: 'Use this to match processor settlement and bank deposits to store activity.',
    tips: [
      'Settlement date often differs from business date; match by settlement date and bank reference.',
      'This reviews ingested bank evidence, not a live bank connection, and does not change Store Day status.',
    ],
    related: ['/cash-office', '/imports'],
  },
  '/exports': {
    purpose:
      'Use this to deliver audited totals and approved corrections to Finance and track acknowledgement.',
    before: ['The Store Day is audited, and the destination is configured and enabled.'],
    result: 'The batch shows a receiver reference and an acknowledged state.',
    tips: [
      'A receipt confirms delivery only. Finance owns ledger posting and reconciliation.',
      'Do not retry an uncertain attempt until you have confirmed with the receiver what it received.',
      'Open errors can hold affected records from some destinations; check the error’s export impact if a record is missing.',
    ],
    troubleshooting: [
      {
        problem: 'A record is not in the batch.',
        fix: 'Check whether it is held by an unresolved audit error or a case awaiting amount review.',
      },
      {
        problem: 'Delivery failed.',
        fix: 'Read the destination response, correct the endpoint or data, then retry once the earlier outcome is certain.',
      },
    ],
    related: ['/settings/destinations', '/store-days'],
  },
  '/settings/controls': {
    purpose: 'Use this to change how totals are calculated and which patterns raise audit errors.',
    before: [
      'Know the business total or exception you want to express, and the stores and dates it applies to.',
    ],
    result:
      'The change is approved by a different authorized person, active, and affected days are recalculated.',
    tips: [
      'Always preview against a representative day and compare with a figure you trust before you submit.',
      'Changes start as worksheets and do nothing until approved. Activation invalidates totals so days are recalculated.',
      'Rule order matters; a rule can stop later rules on breach.',
      'A joined detail (line, tax, tender or discount) is evaluated independently so records are not multiplied.',
    ],
    related: ['/controls', '/store-days', '/audit-errors'],
  },
  '/settings/integrations': {
    purpose:
      'Use this to connect sources and set reconciliation and voucher policy for your organization.',
    tips: [
      'Set each source’s delivery mode and, for online sources, the local cutoff and timezone that define the business day.',
      'Promote policy between environments as a reviewed package.',
      'Check the readiness panel before relying on a new source in production.',
    ],
    related: ['/imports', '/diagnostics/health'],
  },
  '/settings/access': {
    purpose: 'Use this to give verified employees a business role.',
    before: ['The person has signed in through the identity provider at least once.'],
    tips: [
      'Assign the least role needed and always give a reason.',
      'Review accounts by time since last activity. Inactivity does not prove the identity was removed upstream.',
      'Sales Auditors can access all stores. Store Manager and Store Staff roles are unsupported.',
    ],
    related: ['/settings/admin'],
  },
  '/settings/admin': {
    purpose: 'Use this to turn pages and modules on or off for non-administrators.',
    tips: [
      'Protected pages cannot be disabled, and administrators always keep access.',
      'Test with an affected role afterwards to confirm what they now see.',
    ],
    related: ['/settings/access'],
  },
  '/diagnostics/health': {
    purpose:
      'Use this when data looks late or missing, to see whether the system or a feed is at fault.',
    tips: [
      'Start with failed or degraded checks, fix the cause, then recheck.',
      'A feed that is past its staleness limit explains why a store day is incomplete.',
    ],
    related: ['/imports', '/settings/integrations'],
  },
  '/preferences': {
    purpose: 'Make the workspace comfortable and correct for your region.',
    tips: [
      'Regional date, number and time-zone settings change how you read values, not the stored data.',
      'Contrast, text size and motion options apply across supported screens.',
    ],
  },
  '/totals': {
    purpose:
      'Use this to see how a Store Day’s calculated totals compare with what the store declared, and how those totals changed over time.',
    result:
      'You can explain every difference between declared and calculated values, and every recalculation.',
    tips: [
      'A change in a total with a recorded reason is normal after a correction. A change with no explanation deserves a look at the audit trail.',
      'Totals only reflect the data you have loaded. Check the day’s data status before judging a variance.',
      'Save frequently used filters as a view so a recurring review opens in one click.',
    ],
    troubleshooting: [
      {
        problem: 'A total changed and I do not know why.',
        fix: 'Open the Total audit trail for the store and date. Compare the previous and current values and look at the recalculation actor and reason.',
      },
    ],
    related: ['/store-days', '/corrections', '/reports/variances'],
  },
  '/summaries': {
    purpose:
      'Use this to roll up activity by product, tender, or cashier and register when a total needs explaining.',
    tips: [
      'Tenders is the quickest way to see whether a tender total explains a cash or card difference.',
      'Cashiers & registers shows sales, returns, events and over/short side by side, which helps find who and where a variance sits.',
      'Export the rows to share a figure without sending screenshots.',
    ],
    related: ['/store-days', '/cash-office', '/transactions'],
  },
  '/register-events': {
    purpose:
      'Use this for everything the register does that is not a sale: paid in and out, loans, pulls, no-sale drawer opens and till open or close.',
    before: ['Know the store, business date, and ideally the register or cashier.'],
    tips: [
      'Paid outs need a reason. A missing reason raises Missing Paid-In/Out Reason.',
      'Use the event context to see what happened just before and after an unusual event.',
      'Register events never mean employee intent. Treat counts as prompts to look, not conclusions.',
    ],
    related: ['/cash-office', '/corrections', '/store-days'],
  },
  '/audit': {
    purpose: 'Use this to prove who did what and when, including the actions of automated agents.',
    tips: [
      'Search by business object identifier (a case, correction or transaction) to see its full decision history.',
      'Use the Integrity tab when you need assurance the history has not been altered; report any gap to an administrator.',
      'The trail records actions and offers no edit or delete path.',
    ],
    related: ['/agents', '/cases', '/corrections'],
  },
  '/agents': {
    purpose: 'Use this to understand and govern what each automated audit agent can do.',
    tips: [
      'Agents work at three levels: collect evidence, propose a resolution, or act. Only deterministic, reversible, bounded, evidence-ready cases are acted on.',
      'Agents never override an audit error. Overrides always need a person and a second Finance approver.',
      'After changing a setting, review recent activity and recommendations before widening the limit.',
    ],
    related: ['/audit', '/cases'],
  },
  '/reports/variances': {
    purpose: 'Use this to find store days whose totals fall outside tolerance, largest first.',
    tips: [
      'Sort by variance amount and work from the top.',
      'Open the day to read any explanation already recorded before investigating again.',
    ],
    related: ['/store-days', '/totals', '/settings/close'],
  },
  '/reports/errors': {
    purpose: 'Use this to compare audit-error volume across stores and spot patterns.',
    tips: [
      'One store with many of one error type usually points to a local cause (a register, a cashier, a setup issue).',
      'Many stores with the same error usually points to a data or rule configuration cause.',
    ],
    related: ['/audit-errors', '/cases'],
  },
  '/reports/store-days': {
    purpose:
      'Use this to see where each store day is in the load, audit and close sequence, and which are late or stuck.',
    tips: [
      'Stuck means the Store Day itself has stayed open past the expected time. It is different from a failed audit job.',
      'Work late days first, then open each to see what it is waiting for.',
    ],
    related: ['/store-days', '/imports'],
  },
  '/reports/tax': {
    purpose:
      'Use this to reconcile recorded tax with the configured rates, by jurisdiction and date.',
    tips: [
      'A tax summary row (by code) and line tax (per item) are separate evidence. Compare both when a figure looks wrong.',
      'Where tax values differ from policy, open the transaction and propose a tax correction.',
    ],
    related: ['/reports/tax-corrections', '/corrections'],
  },
  '/reports/tax-corrections': {
    purpose:
      'Use this to review every tax correction with its reviewer, reason and export history.',
    tips: [
      'Compare original and corrected values with the stated reason before accepting a pattern of corrections as normal.',
    ],
    related: ['/reports/tax', '/corrections'],
  },
  '/reports/flash-totals': {
    purpose:
      'Use this for the current Flash Totals values, made from the totals your organization selected for this report.',
    tips: [
      'Only current, non-stale totals appear. If a day is missing, it may need re-totalling.',
      'Which totals feed the report is set in Total Definitions, not here.',
    ],
    related: ['/settings/controls', '/store-days'],
  },
  '/reports/flash-sales-ytd': {
    purpose: 'Use this for year-to-date sales from January 1 to your chosen date.',
    tips: [
      'Check the number of store days included; a low count means missing or stale days, not low sales.',
    ],
    related: ['/reports/flash-totals', '/store-days'],
  },
  '/settings': {
    purpose:
      'Personal appearance and the entry point to every configuration area your role can open.',
    tips: [
      'Choose Light, Dark or System theme. Regional formats and accessibility are in My Preferences.',
    ],
    related: ['/preferences'],
  },
  '/settings/exchange': {
    purpose:
      'Use this to move reviewed configuration between environments, for example test to production.',
    before: ['A package downloaded from the source environment.'],
    result:
      'The package previews cleanly, you apply it with an audit reason, and rules arrive as worksheets for separate approval.',
    tips: [
      'Always read the full change preview before applying.',
      'A preview can go stale if the destination changed meanwhile; re-run it.',
      'Imported rules never go live on their own. They remain worksheets until approved.',
    ],
    related: ['/foundation', '/settings/controls'],
  },
  '/settings/close': {
    purpose:
      'Use this to set how much variance is acceptable and how store days are ordered and closed.',
    tips: [
      'Set tolerances to what Finance will actually accept; a tolerance that is too tight floods the queue.',
      'Store days close in date order, so an earlier open day keeps a later day in Auditing even when its own totals are correct.',
      'Align close-period dates with the finance calendar and review open days before approving a period close.',
    ],
    related: ['/store-days', '/reports/variances'],
  },
  '/settings/tenders': {
    purpose:
      'Use this to keep tender types, their limits and mappings aligned with what the POS sends.',
    tips: [
      'An Unknown Tender Type finding usually means a POS tender code has no active mapping here.',
      'Tender aging policy also drives voucher eligibility in Cash Office.',
    ],
    related: ['/foundation', '/cash-office'],
  },
  '/settings/retention': {
    purpose: 'Use this to see how long each kind of data is kept and what purge runs have done.',
    tips: [
      'Purges are previewed, then explicitly confirmed. Archive failures stop deletion.',
      'Outstanding voucher liabilities are never purged. Settled vouchers keep a permanent retired record.',
    ],
    related: ['/audit', '/cash-office'],
  },
  '/settings/destinations': {
    purpose: 'Use this to define where audited data is delivered and in what format.',
    before: ['The receiver owner, endpoint and format are agreed with Finance.'],
    tips: [
      'Verify that the receiver handles repeats safely and sends an acknowledgement before enabling.',
      'Sales Audit confirms delivery only. Finance owns account mapping and ledger posting.',
    ],
    related: ['/exports'],
  },
};

/** Screenshots of live screens, captured from the running app. Keyed by screen path. */
export const TOPIC_SCREENSHOTS: Record<string, { src: string; alt: string }> = Object.fromEntries(
  [
    ['/store-days', 'store-days', 'Store Days queue with data and audit status filters'],
    ['/imports', 'imports', 'Imports screen with source feeds, batch runs and quarantine'],
    ['/audit-errors', 'audit-errors', 'Audit Errors list showing error types and counts'],
    ['/cases', 'cases', 'Cases queue with next step, exposure and evidence readiness'],
    ['/transactions', 'transactions', 'Transactions search and list'],
    ['/corrections', 'corrections', 'Corrections queue for review'],
    ['/foundation', 'foundation', 'Foundation Data categories, uploads and process history'],
    ['/cash-office', 'cash-office', 'Cash Office with declarations, over/short and vouchers'],
    ['/ach', 'ach', 'Bank transactions matched against store deposits'],
    ['/exports', 'exports', 'Exports with destinations, batches and acknowledgement state'],
    ['/totals', 'totals', 'Totals with miscellaneous totals and the total audit trail'],
    ['/summaries', 'summaries', 'Summaries by item, tender, and cashier and register'],
    ['/register-events', 'register-events', 'Register events such as paid in, paid out and loans'],
    ['/audit', 'audit', 'Audit trail of events, agent activity and integrity'],
    ['/agents', 'agents', 'Audit agents and their limits'],
    ['/reports/variances', 'reports-variances', 'Variance report'],
    ['/reports/errors', 'reports-errors', 'Errors by store report'],
    ['/reports/store-days', 'reports-store-days', 'Store-day status report'],
    ['/reports/tax', 'reports-tax', 'Tax and VAT report'],
    ['/reports/tax-corrections', 'reports-tax-corrections', 'Tax corrections report'],
    ['/reports/flash-totals', 'reports-flash-totals', 'Flash Totals report'],
    ['/reports/flash-sales-ytd', 'reports-flash-sales-ytd', 'Flash Sales Year to Date report'],
    ['/settings', 'settings', 'Settings with appearance and configuration navigation'],
    ['/settings/exchange', 'settings-exchange', 'Exchange of configuration packages'],
    ['/settings/integrations', 'settings-integrations', 'Integrations and readiness'],
    ['/settings/close', 'settings-close', 'Tolerances, store-day order and period close'],
    ['/settings/tenders', 'settings-tenders', 'Tender types'],
    ['/settings/retention', 'settings-retention', 'Data retention'],
    ['/settings/destinations', 'settings-destinations', 'Export destinations'],
    ['/settings/access', 'settings-access', 'Business roles and access'],
    ['/settings/admin', 'settings-admin', 'Page and module availability'],
    ['/preferences', 'preferences', 'My Preferences'],
  ].map(([path, file, alt]) => [path, { src: `/user-guide/${file}.png`, alt: `Example ${alt}` }])
);
