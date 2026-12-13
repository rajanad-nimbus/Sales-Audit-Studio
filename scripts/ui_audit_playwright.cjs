/* UI route, viewport, and synthetic workflow audit. Set PLAYWRIGHT_MODULE if Playwright is not local. */
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const {
  defaultAuditRole,
  evidenceCompletenessFor,
  evidenceRequirementsFor,
  evidenceSnapshotsFor,
} = require('./ui_audit_helpers.cjs');

const BASE = process.env.UI_AUDIT_BASE_URL || 'http://127.0.0.1:3001';
const APP_DIR = path.resolve(__dirname, '../frontend/app');
const OUTPUT = path.resolve(
  process.env.UI_AUDIT_OUTPUT_DIR || path.resolve(__dirname, '../exports/ui-audit')
);
const ALL_VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 1000 },
  { name: 'mobile', width: 390, height: 844 },
];
const VIEWPORTS =
  process.env.UI_AUDIT_INCLUDE_MOBILE === '1' && process.env.UI_AUDIT_DESKTOP_ONLY !== '1'
    ? ALL_VIEWPORTS
    : ALL_VIEWPORTS.filter((viewport) => viewport.name === 'desktop');
const displayBusinessDate = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
  return match ? `${match[2]}/${match[3]}/${match[1]}` : value;
};
const activityPath = path.resolve(__dirname, '../exports/demo-agent-activity.json');
const sourcePath = path.resolve(__dirname, '../exports/demo-source-records.json');
const activityFixture = fs.existsSync(activityPath)
  ? JSON.parse(fs.readFileSync(activityPath, 'utf8'))
  : { cases: [] };
const sourceFixture = fs.existsSync(sourcePath)
  ? JSON.parse(fs.readFileSync(sourcePath, 'utf8'))
  : { cases: [] };
const evaluationPath = path.resolve(__dirname, '../backend/evals/scenarios.json');
const evaluationScenarios = fs.existsSync(evaluationPath)
  ? JSON.parse(fs.readFileSync(evaluationPath, 'utf8'))
  : [];
const configuredRiskPatternType = process.env.UI_AUDIT_CONFIGURED_RISK_CASE || '';
const deferredAiReviewAudit = process.env.UI_AUDIT_DEFERRED_AI_REVIEW === '1';
const storeDayAuditFailedAudit = process.env.UI_AUDIT_STORE_DAY_AUDIT_FAILED === '1';
const failedAuditQueueFlow = process.env.UI_AUDIT_FAILED_AUDIT_QUEUE === '1';
const adminVisibilityFlow = process.env.UI_AUDIT_ADMIN_VISIBILITY === '1';
const configuredRiskPatternTypes = new Set([
  'HIGH_VALUE_ORDER',
  'EXCESSIVE_VOIDS',
  'EXCESSIVE_REFUNDS',
  'EXCESSIVE_DISCOUNTS',
]);
if (configuredRiskPatternType && !configuredRiskPatternTypes.has(configuredRiskPatternType))
  throw new Error(`Unsupported configured risk pattern: ${configuredRiskPatternType}`);
const configuredRiskScenario = {
  HIGH_VALUE_ORDER: {
    slug: 'high-value-order',
    caseTitle: 'High value order',
    caseNumber: 'DEMO-RISK-HIGH-VALUE-01',
    label: 'High-value sale',
    ruleName: 'High-value transaction review',
    eventDescription: 'reviewed a high-value POS sale',
    recordType: 'Sale',
    count: 1,
    amount: '1500.00',
    exposure: '1500.00',
    condition: { field: 'transaction_amount', operator: 'gt', value: '1000' },
    conditionText: 'transaction_amount > 1000',
    evidenceSummary: 'One linked POS sale totals $1,500.00.',
    itemCode: 'SKU-HIGH-VALUE-01',
    unitPrice: '1500.00',
    grossAmount: '1500.00',
    tenderAmount: '1500.00',
  },
  EXCESSIVE_VOIDS: {
    slug: 'excessive-voids',
    caseTitle: 'Excessive voids',
    caseNumber: 'DEMO-RISK-VOIDS-01',
    label: 'Excessive voids',
    ruleName: 'Void count review',
    eventDescription: 'reviewed repeated POS void activity',
    recordType: 'Void',
    count: 3,
    amount: '100.00',
    exposure: '300.00',
    condition: { field: 'transaction_count', operator: 'gt', value: '2' },
    conditionText: 'transaction_count > 2',
    evidenceSummary: 'Three linked POS void events total $300.00.',
    itemCode: 'SKU-VOID-01',
    unitPrice: '100.00',
    grossAmount: '100.00',
    tenderAmount: '100.00',
  },
  EXCESSIVE_REFUNDS: {
    slug: 'excessive-refunds',
    caseTitle: 'Excessive refunds',
    caseNumber: 'DEMO-RISK-REFUND-01',
    label: 'Excessive refunds',
    ruleName: 'Refund count review',
    eventDescription: 'reviewed repeated POS refund activity',
    recordType: 'Refund',
    count: 3,
    amount: '150.00',
    exposure: '450.00',
    condition: { field: 'transaction_count', operator: 'gt', value: '2' },
    conditionText: 'transaction_count > 2',
    evidenceSummary: 'Three linked POS refund transactions total $450.00.',
    itemCode: 'SKU-REFUND-01',
    unitPrice: '150.00',
    grossAmount: '150.00',
    tenderAmount: '150.00',
  },
  EXCESSIVE_DISCOUNTS: {
    slug: 'excessive-discounts',
    caseTitle: 'Excessive discounts',
    caseNumber: 'DEMO-RISK-DISCOUNT-01',
    label: 'Excessive discounts',
    ruleName: 'Discount amount review',
    eventDescription: 'reviewed repeated POS discount activity',
    recordType: 'Sale',
    count: 3,
    amount: '75.00',
    exposure: '75.00',
    condition: { field: 'discount_amount', operator: 'gt', value: '50' },
    conditionText: 'discount_amount > 50',
    evidenceSummary: 'Three linked POS sales include $75.00 in discounts.',
    itemCode: 'SKU-DISCOUNT-01',
    unitPrice: '100.00',
    grossAmount: '100.00',
    tenderAmount: '75.00',
    discount: {
      kind: 'Manager discount',
      code: 'MGR-REVIEW',
      amount: '25.00',
      reference: 'MGR-REVIEW',
    },
  },
}[configuredRiskPatternType];
const configuredRiskCaseId = configuredRiskPatternType ? 'ui-audit-risk-pattern-case' : null;
const configuredRiskRuleRecordId = configuredRiskPatternType
  ? `RULE-${configuredRiskScenario.slug.toUpperCase()}-REVIEW-RECORD`
  : null;
const configuredRiskSourceRecordIds = configuredRiskPatternType
  ? Array.from(
      { length: configuredRiskScenario.count },
      (_, index) =>
        `POS-RISK-${configuredRiskScenario.slug.toUpperCase()}-${String(index + 1).padStart(3, '0')}`
    )
  : [];
const requestedCaseId = process.env.UI_AUDIT_CASE_ID || configuredRiskCaseId;
const caseSlaAudit = process.env.UI_AUDIT_CASE_SLA === '1';
const snoozeLifecycle = process.env.UI_AUDIT_SNOOZE_LIFECYCLE === '1';
const reassignmentFlow = process.env.UI_AUDIT_REASSIGN_CASE === '1';
const reassignmentOnly = process.env.UI_AUDIT_REASSIGN_ONLY === '1';
const healthReadinessBlocked = process.env.UI_AUDIT_HEALTH_READINESS_BLOCKED === '1';
const auditWorkersMissing = process.env.UI_AUDIT_NO_ACTIVE_WORKER === '1' || healthReadinessBlocked;
const currencyListAudit = process.env.UI_AUDIT_VERIFY_CURRENCY_LISTS === '1';
const currencyOverride = process.env.UI_AUDIT_CURRENCY?.trim().toUpperCase() || '';
if (currencyOverride && !/^[A-Z]{3}$/.test(currencyOverride))
  throw new Error('UI_AUDIT_CURRENCY must be a three-letter ISO currency code');
const snoozeCaseId = 'ui-audit-snooze-case';
const snoozeCaseNumber = 'DEMO-SNOOZE-01';
const verifyRegisterCashierCase = process.env.UI_AUDIT_VERIFY_REGISTER_CASHIER === '1';
const automatedCloseFixture = process.env.UI_AUDIT_VERIFY_AUTOMATIC_CLOSE === '1';
const storeDayAgentTraceFlow = process.env.UI_AUDIT_STORE_DAY_AGENT_TRACE === '1';
let automatedCloseFlowExercised = false;
let sourceIntakeFlowExercised = false;
const totalAuditTrailFlow = process.env.UI_AUDIT_VERIFY_TOTAL_HISTORY === '1';
const missingDefinitionRevisionFlow = process.env.UI_AUDIT_MISSING_DEFINITION_REVISION === '1';
const tenderAmountCorrectionFlow = process.env.UI_AUDIT_TENDER_AMOUNT_CORRECTION_FLOW === '1';
const tenderReferenceTraceFlow = process.env.UI_AUDIT_TENDER_REFERENCE_TRACE === '1';
const taxReferenceTraceFlow = process.env.UI_AUDIT_TAX_REFERENCE_TRACE === '1';
const validSaleLifecycleFlow = process.env.UI_AUDIT_VALID_SALE_LIFECYCLE === '1';
let validSaleLifecycleFlowExercised = false;
let agentProposalFlowExercised = false;
let agentProposalApprovalFlowExercised = false;
const transactionRegisterFlow = process.env.UI_AUDIT_VERIFY_TRANSACTION_REGISTER_FLOW === '1';
const multiStoreImportFlow = process.env.UI_AUDIT_MULTI_STORE_IMPORT === '1';
const failedBatchRetryFlow = process.env.UI_AUDIT_BATCH_RETRY === '1';
const storeReferenceFallbackFlow = process.env.UI_AUDIT_STORE_REFERENCE_FALLBACK === '1';
const chatAssistantFlow = process.env.UI_AUDIT_CHAT_ASSISTANT_FLOW === '1';
const manualDecisionConfigFailure = process.env.UI_AUDIT_DECISION_CONFIG_FAILURE === '1';
const specialistConflictFlow = process.env.UI_AUDIT_SPECIALIST_CONFLICT_FLOW === '1';
const returnWithoutReceipt = process.env.UI_AUDIT_RETURN_NO_REFERENCE === '1';
const returnReferenceRequired = process.env.UI_AUDIT_RETURN_REF_REQUIRED === '1';
const returnWithoutLocatedSale = process.env.UI_AUDIT_RETURN_NO_ORIGINAL === '1';
const returnCrossStoreCandidate = process.env.UI_AUDIT_CROSS_STORE_RETURN === '1';
const exchangeComponentsFixture = process.env.UI_AUDIT_EXCHANGE_COMPONENTS === '1';
const zeroValueTransactionFixture = process.env.UI_AUDIT_ZERO_VALUE_TRANSACTION === '1';
const negativeSalePriceFixture = process.env.UI_AUDIT_NEGATIVE_SALE_PRICE === '1';
const itemDiscountOverageFixture = process.env.UI_AUDIT_ITEM_DISCOUNT_OVERAGE === '1';
const giftCardTenderFixture = process.env.UI_AUDIT_GIFT_CARD_TENDER === '1';
const loyaltyRedemptionFixture = process.env.UI_AUDIT_LOYALTY_REDEMPTION === '1';
if (
  [
    returnWithoutReceipt,
    returnReferenceRequired,
    returnWithoutLocatedSale,
    returnCrossStoreCandidate,
  ].filter(Boolean).length > 1
)
  throw new Error('Choose one synthetic return-lineage scenario at a time');
const returnLineageFixture =
  returnWithoutReceipt ||
  returnReferenceRequired ||
  returnWithoutLocatedSale ||
  returnCrossStoreCandidate;
const returnReferenceActivity = {
  case_id: 'demo-return-reference-case',
  case_number: 'DEMO-RETURN-REF-001',
  investigation_status: 'Awaiting Source Data',
  actual_recommendation_action: 'Source Sync Recheck',
  scenario: 'return-reference-required',
  expected: {
    supported: ['No original-sale reference is present in the received POS return'],
    inconclusive: ['No original sale exists'],
    contradicted: [],
    not_supported: [],
  },
  run_diagnostics: { outcome: 'structured_result', tool_call_count: 2, fallback_run_count: 0 },
  events: [
    {
      event_type: 'SPECIALIST_AGENT_RUN',
      actor: 'specialist:returns_refunds',
      description: 'Returns specialist checked the return reference and linked POS source record',
      created_at: '2026-12-07T10:20:00Z',
      activity: {
        kind: 'specialist_run',
        specialist: 'returns_refunds',
        exception_types: ['RETURN_REF_REQ'],
        status: 'Completed',
        summary:
          'The received POS return contains no original-sale reference. This supports only that the field is absent from this record; it does not establish that no original sale exists. The source return remains unlinked until corrected POS detail with the exact reference is synchronized. No sale link was guessed or assigned.',
        hypotheses: [
          {
            cause: 'No original-sale reference is present in the received POS return',
            verdict: 'supported',
            reasoning:
              'The linked return detail and original POS source record both show original_reference as empty.',
            cited_ids: ['DEMO-TX-RETURN-LINEAGE-001', 'POS-RETURN-RECEIPT-DEMO-001'],
          },
          {
            cause: 'No original sale exists',
            verdict: 'inconclusive',
            reasoning:
              'Without an exact original-sale identifier, the available records cannot establish whether the sale exists. A similar sale is not enough to create a link.',
            cited_ids: ['DEMO-TX-RETURN-LINEAGE-001', 'POS-RETURN-RECEIPT-DEMO-001'],
          },
        ],
        contradictions: [],
        missing_evidence: ['Receipt or corrected POS return with original-sale reference'],
        steps: ['list_transaction_details', 'get_source_record'],
        step_statuses: [
          {
            tool: 'list_transaction_details',
            input_summary: 'Case-linked POS Return DEMO-TX-RETURN-LINEAGE-001',
            status: 'completed',
            records_returned: 1,
            observation: {
              source_context: {
                transaction_id: 'DEMO-TX-RETURN-LINEAGE-001',
                record_type: 'Return',
              },
            },
          },
          {
            tool: 'get_source_record',
            input_summary: 'POS-RETURN-RECEIPT-DEMO-001',
            status: 'completed',
            records_returned: 1,
            observation: {
              source_record_id: 'POS-RETURN-RECEIPT-DEMO-001',
              original_reference: null,
              source_system: 'POS',
              source_context: {
                transaction_id: 'DEMO-TX-RETURN-LINEAGE-001',
                receipt_id: 'POS-RETURN-RECEIPT-DEMO-001',
                record_type: 'Return',
              },
            },
          },
        ],
        failed_steps: [],
      },
    },
  ],
};
if (configuredRiskPatternType) {
  const ruleId = `RULE-${configuredRiskPatternType}`;
  const { count, slug, label, ruleName, recordType, amount, exposure, condition } =
    configuredRiskScenario;
  const sourceRecordIds = configuredRiskSourceRecordIds;
  const ruleRecordId = configuredRiskRuleRecordId;
  const evidenceCaveat =
    'The revision applied at detection is unavailable, so this remains a review signal and does not establish fraud or intent.';
  const riskActivity = {
    case_id: configuredRiskCaseId,
    case_number: configuredRiskScenario.caseNumber,
    investigation_status: 'Investigated',
    actual_recommendation_action: 'Manual Review',
    scenario: `configured-risk-${slug}`,
    expected: {},
    run_diagnostics: { outcome: 'structured_result', tool_call_count: 2, fallback_run_count: 0 },
    events: [
      {
        event_type: 'SPECIALIST_AGENT_RUN',
        actor: 'specialist:configured_transaction_rule',
        description: `Configured transaction rule specialist ${configuredRiskScenario.eventDescription}`,
        created_at: '2026-12-06T10:20:00Z',
        activity: {
          kind: 'specialist_run',
          specialist: 'configured_transaction_rule',
          exception_types: [configuredRiskPatternType],
          status: 'Completed',
          summary: `${configuredRiskScenario.evidenceSummary} The current rule condition is met. ${evidenceCaveat}`,
          hypotheses: [
            {
              cause: `${label} requires rule-history review`,
              verdict: 'inconclusive',
              reasoning: `${configuredRiskScenario.evidenceSummary} The current approved rule condition is ${configuredRiskScenario.conditionText}, but its current revision does not prove which revision was applied when this case was detected. Treat the finding as a review signal only; it does not establish fraud or intent.`,
              cited_ids: [...sourceRecordIds, ruleRecordId],
            },
          ],
          contradictions: [],
          provider_attempts: [],
          steps: ['list_transactions', 'list_configured_transaction_rule_context'],
          missing_evidence: ['Applied rule revision'],
          failed_steps: [],
          step_statuses: [
            {
              tool: 'list_transactions',
              input_summary: 'Case store and business date; refund transactions only',
              status: 'completed',
              records_returned: configuredRiskScenario.count,
            },
            {
              tool: 'list_configured_transaction_rule_context',
              input_summary: `Exception code: ${configuredRiskPatternType} · Rule ID: ${ruleId}`,
              status: 'completed',
              records_returned: 1,
              observation: {
                configured_transaction_rule_context: {
                  release_id: `release-${slug}-21`,
                  case_scope: { store_id: 'STORE-RISK-01', business_date: '2026-10-01' },
                  historical_revision_warning:
                    'The current definition does not establish which rule revision was applied at detection.',
                  findings: [
                    {
                      exception_type: configuredRiskPatternType,
                      detected_rule_id: ruleId,
                      detected_rule_name: ruleName,
                      current_rule_status: 'matching_rule_id_and_error_code',
                      current_rules: [
                        {
                          rule_id: ruleId,
                          source_record_id: ruleRecordId,
                          name: ruleName,
                          revision: 4,
                          status: 'Active',
                          record_type: recordType,
                          evaluation_scope: 'Store Day',
                          start_date: '2026-10-01',
                          conditions: [condition],
                        },
                      ],
                    },
                  ],
                },
              },
            },
          ],
        },
      },
    ],
  };
  const riskSource = {
    case_id: configuredRiskCaseId,
    scenario: `configured-risk-${slug}`,
    case_number: riskActivity.case_number,
    store_id: 'STORE-RISK-01',
    business_date: '2026-10-01',
    exceptions: [
      {
        id: `EX-RISK-${slug.toUpperCase()}`,
        type: configuredRiskPatternType,
        family: 'Configured transaction rule',
        rule_id: ruleId,
        rule_name: ruleName,
        source_system: 'POS',
        amount: exposure,
        exposure,
        severity: 'High',
        confidence: 'Medium',
        close_impact: 'Yes',
      },
    ],
    transactions: sourceRecordIds.map((source_record_id, index) => ({
      transaction_id: `TX-RISK-${slug.toUpperCase()}-${String(index + 1).padStart(3, '0')}`,
      source_record_id,
      source: 'POS',
      type: recordType,
      amount: recordType === 'Refund' || recordType === 'Void' ? `-${amount}` : amount,
      currency: 'USD',
      payment_reference: `PAY-RISK-${slug.toUpperCase()}-${String(index + 1).padStart(3, '0')}`,
      received_at: `2026-10-01T10:${String(10 + index * 5).padStart(2, '0')}:00Z`,
      source_lineage: 'pos-map-v1',
      source_payload: {
        receipt_id: `${slug.toUpperCase()}-RECEIPT-${String(index + 1).padStart(3, '0')}`,
        ...(recordType === 'Refund'
          ? {
              original_reference: `SALE-ORIGINAL-${String(index + 1).padStart(3, '0')}`,
              return_reason: 'Customer return',
            }
          : {}),
      },
      lines: [
        {
          line_no: 1,
          item_code: configuredRiskScenario.itemCode,
          description: `${label} audit scenario product`,
          quantity: recordType === 'Refund' ? '-1.000' : '1.000',
          unit_price: configuredRiskScenario.unitPrice,
          gross_amount: configuredRiskScenario.grossAmount,
        },
      ],
      tenders:
        recordType === 'Void'
          ? []
          : [
              {
                type: recordType === 'Refund' ? 'Store Credit' : 'Cash',
                amount:
                  recordType === 'Refund'
                    ? `-${configuredRiskScenario.tenderAmount}`
                    : configuredRiskScenario.tenderAmount,
                reference: `${slug.toUpperCase()}-TENDER-${String(index + 1).padStart(3, '0')}`,
              },
            ],
      taxes: [],
      discounts: configuredRiskScenario.discount ? [configuredRiskScenario.discount] : [],
    })),
    store_day_totals: [],
    control_records: [],
    configured_rules: [],
    rule_evaluations: [],
    reference_data: [],
    catalog_snapshots: [],
    register_events: [],
  };
  activityFixture.cases.unshift(riskActivity);
  sourceFixture.cases.unshift(riskSource);
}
const returnLinkUnresolvedActivity = {
  case_id: 'demo-return-link-unresolved-case',
  case_number: 'DEMO-RETURN-LINK-001',
  investigation_status: 'Awaiting Source Data',
  actual_recommendation_action: 'Source Sync Recheck',
  scenario: 'return-link-unresolved',
  expected: {
    supported: ['The Return supplied original-sale reference SALE-MISSING'],
    inconclusive: ['The referenced Sale is absent from the available source records'],
    contradicted: [],
    inconclusive: ['No original sale exists'],
  },
  run_diagnostics: { outcome: 'structured_result', tool_call_count: 3, fallback_run_count: 0 },
  events: [
    {
      event_type: 'SPECIALIST_AGENT_RUN',
      actor: 'specialist:returns_refunds',
      description:
        'Returns specialist checked the supplied reference, POS Return, and available Sale records',
      created_at: '2026-12-13T10:20:00Z',
      activity: {
        kind: 'specialist_run',
        specialist: 'returns_refunds',
        exception_types: ['RETURN_LINK_UNRESOLVED'],
        status: 'Completed',
        summary:
          'The POS Return supplies reference SALE-MISSING, but no exact Sale is present in the records available to this investigation. This does not establish that no original Sale exists. Keep the link and cause unverified until the exact Sale or corrected Return detail is synchronized; do not guess a nearby Sale.',
        hypotheses: [
          {
            cause: 'The Return supplied original-sale reference SALE-MISSING',
            verdict: 'supported',
            reasoning:
              'The received Return transaction and its POS source record both carry the exact original-sale reference SALE-MISSING.',
            cited_ids: ['DEMO-TX-RETURN-LINEAGE-001', 'POS-RETURN-RECEIPT-DEMO-001'],
          },
          {
            cause: 'The referenced Sale is absent from the available source records',
            verdict: 'inconclusive',
            reasoning:
              'No exact Sale was returned by the available source lookup. Feed completeness is not established, so absence from this result does not prove that the Sale does not exist.',
            cited_ids: ['POS-RETURN-RECEIPT-DEMO-001'],
          },
          {
            cause: 'No original sale exists',
            verdict: 'inconclusive',
            reasoning:
              'The current lookup cannot establish whether the referenced Sale exists outside the records currently available.',
            cited_ids: ['POS-RETURN-RECEIPT-DEMO-001'],
          },
        ],
        contradictions: [],
        missing_evidence: ['POS Sale record with exact reference SALE-MISSING'],
        steps: ['list_transaction_details', 'get_source_record', 'list_transactions'],
        step_statuses: [
          {
            tool: 'list_transaction_details',
            input_summary: 'Case-linked POS Return DEMO-TX-RETURN-LINEAGE-001',
            status: 'completed',
            records_returned: 1,
            observation: {
              source_context: {
                transaction_id: 'DEMO-TX-RETURN-LINEAGE-001',
                record_type: 'Return',
                original_reference: 'SALE-MISSING',
              },
            },
          },
          {
            tool: 'get_source_record',
            input_summary: 'POS-RETURN-RECEIPT-DEMO-001',
            status: 'completed',
            records_returned: 1,
            observation: {
              source_record_id: 'POS-RETURN-RECEIPT-DEMO-001',
              original_reference: 'SALE-MISSING',
              source_system: 'POS',
            },
          },
          {
            tool: 'list_transactions',
            input_summary: 'Exact reference SALE-MISSING in source system POS',
            status: 'completed',
            records_returned: 0,
            observation: {
              source_system: 'POS',
              original_reference: 'SALE-MISSING',
              matching_sale_count: 0,
              feed_completeness: 'unknown',
            },
          },
        ],
        failed_steps: [],
      },
    },
  ],
};
const standaloneReturnSource = returnLineageFixture
  ? {
      case_id: returnReferenceRequired
        ? returnReferenceActivity.case_id
        : returnWithoutLocatedSale
          ? returnLinkUnresolvedActivity.case_id
          : undefined,
      store_id: 'DEMO-RETURN-LINEAGE',
      business_date: '2026-10-01',
      exceptions: returnReferenceRequired
        ? [
            {
              id: 'EX-RETURN-REF-REQUIRED-001',
              type: 'RETURN_REF_REQ',
              family: 'Transaction Audit',
              rule_id: 'return-reference-required',
              rule_name: 'Return reference required',
              source_system: 'POS',
              amount: '0.00',
              exposure: '0.00',
              severity: 'Medium',
              confidence: 'High',
              close_impact: 'Yes',
            },
          ]
        : returnWithoutLocatedSale
          ? [
              {
                id: 'EX-RETURN-LINK-UNRESOLVED-001',
                type: 'RETURN_LINK_UNRESOLVED',
                family: 'Transaction Audit',
                rule_id: 'return-link-unresolved',
                rule_name: 'Return sale link unresolved',
                source_system: 'POS',
                amount: '0.00',
                exposure: '0.00',
                severity: 'Medium',
                confidence: 'High',
                close_impact: 'Yes',
              },
            ]
          : [],
      transactions: [
        {
          transaction_id: 'DEMO-TX-RETURN-LINEAGE-001',
          source_record_id: 'POS-RETURN-RECEIPT-DEMO-001',
          source: 'POS',
          type: 'Return',
          amount: '-12.50',
          currency: 'USD',
          received_at: '2026-10-01T14:00:00Z',
          original_reference:
            returnWithoutReceipt || returnReferenceRequired
              ? null
              : returnCrossStoreCandidate
                ? 'SALE-CROSS-STORE'
                : 'SALE-MISSING',
          source_payload: {
            receipt_id: 'RETURN-RECEIPT-001',
            transaction_number: 'RET-1001',
            original_reference:
              returnWithoutReceipt || returnReferenceRequired
                ? null
                : returnCrossStoreCandidate
                  ? 'SALE-CROSS-STORE'
                  : 'SALE-MISSING',
          },
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-RETURN-01',
              description: 'Return lineage demo item',
              quantity: '1.000',
              unit_price: '12.50',
              gross_amount: '12.50',
            },
          ],
          tenders: [{ tender_type: 'Store Credit', amount: '-12.50', reference: null }],
          taxes: [],
          discounts: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const selectedActivity = taxReferenceTraceFlow
  ? {
      case_id: 'ui-audit-tax-reference-case',
      case_number: 'DEMO-SC-TAX-REF',
      scenario: 'tax-mismatch-current-rate-starts-after-business-date',
      actual_recommendation_action: 'Manual Review',
      investigation_status: 'In Investigation',
      events: [
        {
          event_type: 'AGENT_EVIDENCE_FALLBACK',
          actor: 'evidence-validation-fallback',
          description: 'Read-only Tax reference check completed',
          created_at: '2026-10-01T10:01:00Z',
          activity: {
            kind: 'evidence_fallback',
            specialist: 'Evidence validation fallback',
            exception_types: ['TAX_MISMATCH'],
            status: 'Completed',
            summary: 'The current Tax rate starts after the transaction business date.',
            hypotheses: [],
            contradictions: [],
            missing_evidence: ['Historical Tax rate'],
            steps: ['list_transactions', 'list_transaction_details', 'lookup_tax_code_references'],
            step_statuses: [
              { tool: 'list_transactions', status: 'completed', records_returned: 1 },
              {
                tool: 'list_transaction_details',
                status: 'completed',
                records_returned: 1,
                observation: {
                  transaction_ids: ['DEMO-TX-TAX-REF-01'],
                  component_counts: [
                    {
                      transaction_id: 'DEMO-TX-TAX-REF-01',
                      lines: 1,
                      taxes: 1,
                      discounts: 0,
                      tenders: 1,
                      truncated_components: [],
                    },
                  ],
                  line_count_checks: [
                    {
                      transaction_id: 'DEMO-TX-TAX-REF-01',
                      source_record_id: 'DEMO-SOURCE-TAX-REF-01',
                      source_system: 'POS',
                      expected_line_count: 1,
                      canonical_line_count: 1,
                      comparison: 'Source-declared and loaded line counts match',
                    },
                  ],
                  balance_checks: [
                    {
                      transaction_id: 'DEMO-TX-TAX-REF-01',
                      status: 'incomplete_detail',
                      header_amount: '105.00',
                      expected_total: '105.00',
                      tendered: '105.00',
                    },
                  ],
                },
              },
              {
                tool: 'lookup_tax_code_references',
                status: 'completed',
                records_returned: 1,
                observation: {
                  reference_scope: 'Current governed TaxCode references',
                  business_date: '2026-10-01',
                  tax_codes: [
                    {
                      tax_code: 'TX',
                      status: 'active',
                      reference_id: 'tax-reference-0',
                      name: 'Sales tax',
                      source: 'approved-setup-revision',
                      rate_status: 'present',
                      effective_date_status: 'not_applicable',
                      configuration: {
                        rate: '0.0750',
                        effective_from: '2026-11-01',
                      },
                    },
                  ],
                },
              },
            ],
          },
        },
      ],
    }
  : tenderReferenceTraceFlow
    ? {
        case_id: 'ui-audit-tender-reference-case',
        case_number: 'DEMO-SC-TENDER-REF',
        scenario: 'tender_not_found-reference-updated-after-case-detection',
        actual_recommendation_action: 'Manual Review',
        investigation_status: 'In Investigation',
        events: [
          {
            event_type: 'AGENT_EVIDENCE_FALLBACK',
            actor: 'evidence-validation-fallback',
            description: 'Read-only Tender reference check completed',
            created_at: '2026-10-01T10:01:00Z',
            activity: {
              kind: 'evidence_fallback',
              specialist: 'Evidence validation fallback',
              exception_types: ['TENDER_NOT_FOUND'],
              status: 'Completed',
              summary: 'Compared the POS tender code with the available Tender reference.',
              hypotheses: [],
              contradictions: [],
              missing_evidence: [],
              steps: ['list_transactions', 'list_transaction_details', 'lookup_tender_references'],
              step_statuses: [
                { tool: 'list_transactions', status: 'completed', records_returned: 1 },
                { tool: 'list_transaction_details', status: 'completed', records_returned: 1 },
                {
                  tool: 'lookup_tender_references',
                  status: 'completed',
                  records_returned: 1,
                  observation: {
                    catalog_status: 'references_present',
                    tender_types: [
                      {
                        tender_type: 'LocalWallet',
                        status: 'active',
                        reference_id: 'tender-reference-0',
                        name: 'Local wallet',
                        updated_after_case_detection: true,
                      },
                    ],
                  },
                },
              ],
            },
          },
        ],
      }
    : returnReferenceRequired
      ? returnReferenceActivity
      : returnWithoutLocatedSale
        ? returnLinkUnresolvedActivity
        : process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
            tenderAmountCorrectionFlow ||
            returnLineageFixture ||
            exchangeComponentsFixture ||
            zeroValueTransactionFixture ||
            negativeSalePriceFixture ||
            itemDiscountOverageFixture ||
            giftCardTenderFixture ||
            loyaltyRedemptionFixture ||
            transactionRegisterFlow ||
            process.env.UI_AUDIT_NO_CASE_CONTEXT === '1'
          ? null
          : requestedCaseId
            ? activityFixture.cases.find((row) => row.case_id === requestedCaseId)
            : process.env.UI_AUDIT_AGENT_PROPOSALS === '1'
              ? activityFixture.cases.find(
                  (row) =>
                    row.scenario === 'timing-difference-refund-after-explicit-settlement-cutoff'
                ) || activityFixture.cases[0]
              : activityFixture.cases[0];
const bulkCaseNumber = selectedActivity?.case_number || 'DEMO-CASE';
if (requestedCaseId && !selectedActivity && !returnLineageFixture) {
  throw new Error(`No activity fixture exists for requested case ${requestedCaseId}`);
}
if (process.env.UI_AUDIT_UNKNOWN_LOOKUP_STATUS === '1') {
  if (!selectedActivity) {
    throw new Error('Unknown lookup status replay requires an existing case activity fixture');
  }
  selectedActivity.events ||= [];
  selectedActivity.events.push({
    event_type: 'AGENT_RUN',
    actor: 'investigation-agent',
    description: 'Investigation agent run',
    created_at: '2026-12-12T10:00:00Z',
    activity: {
      kind: 'agent_run',
      status: 'Completed',
      summary: 'A result was returned, but one evidence lookup status was not recorded.',
      hypotheses: [],
      step_statuses: [
        {
          tool: 'list_transactions',
          input_summary: `Store: ${selectedActivity.case_number}`,
          status: 'unknown',
          records_returned: 1,
        },
      ],
    },
  });
}
if (process.env.UI_AUDIT_REJECTED_CITATION_TRACE === '1') {
  if (!selectedActivity) {
    throw new Error('Rejected citation replay requires an existing case activity fixture');
  }
  selectedActivity.events ||= [];
  selectedActivity.events.push({
    event_type: 'AGENT_RUN',
    actor: 'investigation-agent',
    description: 'Investigation agent run',
    created_at: '2026-12-12T10:01:00Z',
    activity: {
      kind: 'agent_run',
      status: 'Completed',
      summary: 'The product reference is missing; transaction detail lookup failed.',
      hypotheses: [
        {
          cause: 'Missing Product reference',
          verdict: 'inconclusive',
          cited_ids: ['SOURCE-1'],
          reasoning: 'The Product lookup returned no matching record.',
        },
      ],
      rejected_citations: ['GHOST-9'],
      step_statuses: [
        {
          tool: 'lookup_item_catalog',
          input_summary: 'Product code: SKU-17 · Business date: 2026-11-30',
          status: 'completed',
          records_returned: 0,
        },
        {
          tool: 'list_transaction_details',
          input_summary: 'Transaction ID: TX-5001',
          status: 'failed',
          error: 'DatabaseUnavailable',
        },
        {
          tool: 'lookup_register_cashier_references',
          input_summary: 'Case store and business date; no additional filters',
          status: 'completed',
          records_returned: 1,
        },
      ],
    },
  });
}
const isExactDuplicateResolvedDemo =
  selectedActivity?.scenario === 'duplicate-exact-copy-agent-resolved-demo';
if (process.env.UI_AUDIT_AGENT_PROVIDER_FAILURE_TRACE === '1' && selectedActivity) {
  selectedActivity.events.push({
    event_type: 'AGENT_RUN',
    actor: 'investigation-agent',
    description: 'Investigation agent run failed',
    created_at: '2026-12-06T10:00:00Z',
    activity: {
      kind: 'agent_run',
      status: 'Failed',
      failure_code: 'provider_unavailable',
      failure_summary:
        'Agent provider returned a service error (HTTP 503); no findings were returned.',
      step_statuses: [
        {
          tool: 'lookup_item_catalog',
          input_summary: 'Product code: D335774F58F-SKU-NEW · Business date: 2026-10-01',
          status: 'completed',
          records_returned: 0,
        },
      ],
    },
  });
}
if (deferredAiReviewAudit && selectedActivity) {
  selectedActivity.events ||= [];
  selectedActivity.events.push({
    event_type: 'AI_REVIEW_DEFERRED',
    actor: 'investigation-agent',
    description: 'AI review deferred after a provider rate limit',
    created_at: '2026-12-12T10:00:00Z',
  });
}
const matchingSource = selectedActivity
  ? sourceFixture.cases.find((row) => row.case_id === selectedActivity.case_id)
  : process.env.UI_AUDIT_NO_CASE_CONTEXT === '1'
    ? null
    : sourceFixture.cases[0];
const selectedEvaluationScenario = evaluationScenarios.find(
  (scenario) => scenario.id === selectedActivity?.scenario
);
const evaluationSourceFallback = (() => {
  if (!selectedActivity || !selectedEvaluationScenario) return null;
  const suffix = selectedActivity.case_number?.replace(/^DEMO-SC-/, '');
  if (!suffix) return null;
  const fallbackEvent = [...(selectedActivity.events || [])]
    .reverse()
    .find((event) => event.activity?.kind === 'evidence_fallback');
  const sourceRecordId = fallbackEvent?.activity?.step_statuses
    ?.filter((outcome) => outcome.tool === 'get_source_record')
    .map((outcome) => outcome.observation?.source_record_id)
    .find(Boolean);
  const transactions = (selectedEvaluationScenario.records || []).map((record, index) => ({
    transaction_id: `DEMO-TX-${suffix}-${String(index + 1).padStart(2, '0')}`,
    transaction_number: record.ref || `DEMO-TXN-${suffix}-${String(index + 1).padStart(2, '0')}`,
    source_record_id:
      sourceRecordId || `DEMO-SOURCE-${suffix}-${String(index + 1).padStart(2, '0')}`,
    source: record.source || 'POS',
    type: record.type || 'Sale',
    amount: String(record.amount ?? selectedEvaluationScenario.amount ?? '0.00'),
    currency: record.currency || 'USD',
    source_status: 'Processed',
    source_payload: record.payload || {},
    source_lineage: 'pos-map-v1',
    received_at: record.received_at || '2026-10-01T10:00:00Z',
    event_time: record.event_time || record.received_at || '2026-10-01T10:00:00Z',
    lines:
      process.env.UI_AUDIT_POS_SUPPRESSION_CONFLICT === '1' &&
      selectedActivity.scenario === 'sku_not_found-pos-status-suppressed-code'
        ? (record.lines || []).map((line, lineIndex) =>
            lineIndex === 0 ? { ...line, item_code: line.item_code || 'POS-CODE-17' } : line
          )
        : record.lines || [],
    tenders: record.tenders || record.payload?.tenders || [],
    taxes: record.taxes || [],
    discounts: record.discounts || [],
  }));
  return {
    case_id: selectedActivity.case_id,
    scenario: selectedActivity.scenario,
    case_number: selectedActivity.case_number,
    store_id: `DEMO-${suffix}`,
    business_date: selectedEvaluationScenario.business_date || '2026-10-01',
    exceptions: [
      {
        type: selectedEvaluationScenario.exception_type,
        amount: String(selectedEvaluationScenario.amount ?? '0.00'),
      },
    ],
    transactions,
    reference_data: (selectedEvaluationScenario.store_references || []).map((reference, index) => ({
      id: `DEMO-STORE-REFERENCE-${suffix}-${String(index + 1).padStart(2, '0')}`,
      category: 'Store',
      code:
        reference.code ||
        transactions.find((transaction) => transaction.source_payload?.store_id)?.source_payload
          .store_id ||
        `DEMO-${suffix}`,
      name: reference.name || null,
      active: reference.active !== false,
      attributes: reference.attributes || {},
    })),
    store_day_totals: [],
    catalog_snapshots: [],
    control_records: [],
  };
})();
const standaloneSplitTenderSource =
  process.env.UI_AUDIT_BALANCED_SPLIT_TENDER === '1' || tenderAmountCorrectionFlow
    ? {
        store_id: 'DEMO-SPLIT-TENDER',
        business_date: '2026-10-01',
        exceptions: tenderAmountCorrectionFlow ? [{ type: 'TRAN_OUT_BAL', amount: '2.00' }] : [],
        transactions: [
          {
            transaction_id: tenderAmountCorrectionFlow
              ? 'acdf4586-e206-4da0-b64c-efbb1f5dec3b'
              : 'DEMO-TX-SPLIT-001',
            source_record_id: 'POS-RECEIPT-DEMO-SPLIT-001',
            source: 'POS',
            type: 'Sale',
            amount: '20.00',
            currency: 'USD',
            payment_reference: 'PAY-DEMO-SPLIT-001',
            received_at: '2026-10-01T11:30:00Z',
            source_payload: { receipt_id: 'R-DEMO-SPLIT-001', transaction_number: '1042' },
            lines: [
              {
                line_no: 1,
                item_code: 'DEMO-ITEM-001',
                description: 'Synthetic split-tender demo item',
                quantity: '1',
                unit_price: '20.00',
                gross_amount: '20.00',
                tax_amount: '0.00',
              },
            ],
            tenders: [
              {
                tender_type: 'Card',
                amount: tenderAmountCorrectionFlow ? '10.00' : '12.00',
                reference: 'AUTH-DEMO-12',
              },
              { tender_type: 'Cash', amount: '8.00', reference: null },
            ],
            taxes: [],
            discounts: [],
          },
          {
            transaction_id: 'DEMO-PROC-SPLIT-001',
            source_record_id: 'PROCESSOR-CAPTURE-DEMO-SPLIT-001',
            source: 'Processor',
            type: 'Capture',
            amount: '12.00',
            currency: 'USD',
            payment_reference: 'PAY-DEMO-SPLIT-001',
            received_at: '2026-10-01T11:31:00Z',
            source_payload: { authorization: 'AUTH-DEMO-12' },
            reconciliation_status: 'Matched',
          },
        ],
        store_day_totals:
          validSaleLifecycleFlow || automatedCloseFixture
            ? [
                {
                  id: 'ui-audit-valid-sale-total',
                  name: 'Net Sales',
                  category: 'Sales',
                  level: 'Store',
                  calculated: '20.00',
                  declared: '20.00',
                  variance: '0.00',
                  currency: 'USD',
                  audit_version: 1,
                  definition_revision: 1,
                },
              ]
            : [],
        control_records: automatedCloseFixture
          ? [
              {
                source_record_id: 'POS-CONTROL-DEMO-SPLIT-001',
                source: 'POS',
                status: 'Processed',
                payload: {
                  record_type: 'DayTotal',
                  record_id: 'POS-CONTROL-DEMO-SPLIT-001',
                  store_id: 'DEMO-SPLIT-TENDER',
                  business_date: '2026-10-01',
                  currency: 'USD',
                  transaction_count: 1,
                  declared_total: '20.00',
                },
              },
            ]
          : [],
      }
    : null;
const standaloneExchangeSource = exchangeComponentsFixture
  ? {
      scenario: 'ui-audit-source-exchange',
      store_id: 'DEMO-EXCHANGE',
      business_date: '2026-12-08',
      exceptions: [],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-EXCHANGE-RETURN',
          source_record_id: 'POS-EVENT-EXCHANGE-RETURN',
          source: 'POS',
          type: 'Return',
          amount: '-10.00',
          currency: 'USD',
          reconciliation_status: 'Matched',
          original_reference: 'ORIGINAL-RECEIPT-1001',
          source_payload: {
            transaction_group_id: 'POS-EVENT-EXCHANGE',
            transaction_number: 'EX-1042-R',
            original_reference: 'ORIGINAL-RECEIPT-1001',
          },
          received_at: '2026-12-08T12:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'EXCHANGE-RETURN-ITEM',
              description: 'Returned exchange item',
              quantity: '-1',
              unit_price: '10.00',
              gross_amount: '-10.00',
              tax_amount: '0.00',
            },
          ],
          tenders: [{ tender_type: 'Store Credit', amount: '-10.00', reference: 'CREDIT-EX-1042' }],
          taxes: [],
          discounts: [],
        },
        {
          transaction_id: 'UI-AUDIT-EXCHANGE-SALE',
          source_record_id: 'POS-EVENT-EXCHANGE-SALE',
          source: 'POS',
          type: 'Sale',
          amount: '15.00',
          currency: 'USD',
          reconciliation_status: 'Matched',
          payment_reference: 'PAY-EXCHANGE-NEW-SALE',
          source_payload: {
            transaction_group_id: 'POS-EVENT-EXCHANGE',
            transaction_number: 'EX-1042-S',
          },
          received_at: '2026-12-08T12:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'EXCHANGE-NEW-ITEM',
              description: 'Replacement exchange item',
              quantity: '1',
              unit_price: '15.00',
              gross_amount: '15.00',
              tax_amount: '0.00',
            },
          ],
          tenders: [
            { tender_type: 'Store Credit', amount: '10.00', reference: 'CREDIT-EX-1042' },
            { tender_type: 'Cash', amount: '5.00', reference: null },
          ],
          taxes: [],
          discounts: [],
        },
        {
          transaction_id: 'UI-AUDIT-EXCHANGE-ORIGINAL-SALE',
          source_record_id: 'POS-EVENT-ORIGINAL-SALE',
          business_date: '2026-12-01',
          source: 'POS',
          type: 'Sale',
          amount: '20.00',
          currency: 'USD',
          payment_reference: 'ORIGINAL-RECEIPT-1001',
          source_payload: { receipt_id: 'ORIGINAL-RECEIPT-1001' },
          received_at: '2026-12-01T12:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'EXCHANGE-RETURN-ITEM',
              description: 'Original item before exchange',
              quantity: '2',
              unit_price: '10.00',
              gross_amount: '20.00',
              tax_amount: '0.00',
            },
          ],
          tenders: [{ tender_type: 'Card', amount: '20.00', reference: 'AUTH-ORIGINAL-1001' }],
          taxes: [],
          discounts: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const standaloneZeroValueSource = zeroValueTransactionFixture
  ? {
      scenario: 'ui-audit-zero-value-sale',
      store_id: 'DEMO-ZERO-VALUE',
      business_date: '2026-12-08',
      exceptions: [],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-ZERO-VALUE-SALE',
          source_record_id: 'POS-ZERO-VALUE-SALE-001',
          source: 'POS',
          type: 'Sale',
          amount: '0.00',
          currency: 'USD',
          reconciliation_status: 'Matched',
          source_payload: { receipt_id: 'ZERO-VALUE-RECEIPT-001' },
          received_at: '2026-12-08T13:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'ZERO-COST',
              description: 'Fully discounted item',
              quantity: '1',
              unit_price: '10.00',
              gross_amount: '10.00',
              tax_amount: '0.00',
              discount_amount: '10.00',
            },
          ],
          discounts: [
            {
              kind: 'Coupon',
              code: 'FULL-WAIVER',
              description: 'Full value coupon',
              line_no: 1,
              amount: '10.00',
            },
          ],
          tenders: [],
          taxes: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const standaloneNegativeSalePriceSource = negativeSalePriceFixture
  ? {
      scenario: 'ui-audit-negative-sale-price',
      store_id: 'DEMO-NEGATIVE-PRICE',
      business_date: '2026-12-08',
      exceptions: [
        {
          id: 'UI-AUDIT-NEGATIVE-PRICE-ERROR',
          type: 'NEGATIVE_SELLING_PRICE',
          family: 'Transaction Audit',
          rule_id: 'negative-sale-price-review',
          rule_name: 'Negative sale unit price',
          amount: '5.00',
          severity: 'Medium',
          confidence: 'High',
          close_impact: 'Yes',
        },
      ],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-NEGATIVE-PRICE-SALE',
          source_record_id: 'POS-NEGATIVE-PRICE-SALE-001',
          source: 'POS',
          type: 'Sale',
          amount: '10.00',
          currency: 'USD',
          reconciliation_status: 'Exception',
          source_payload: { receipt_id: 'NEGATIVE-PRICE-RECEIPT-001' },
          received_at: '2026-12-08T14:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-NEG-1',
              description: 'Sale line with a negative unit price',
              quantity: '1',
              unit_price: '-5.00',
              gross_amount: '-5.00',
              tax_amount: '0.00',
              discount_amount: '0.00',
            },
            {
              line_no: 2,
              item_code: 'SKU-REG-1',
              description: 'Regular sale line',
              quantity: '1',
              unit_price: '15.00',
              gross_amount: '15.00',
              tax_amount: '0.00',
              discount_amount: '0.00',
            },
          ],
          discounts: [],
          tenders: [{ tender_type: 'Cash', amount: '10.00', reference: 'RECEIPT-NEG-PRICE-01' }],
          taxes: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const standaloneItemDiscountOverageSource = itemDiscountOverageFixture
  ? {
      scenario: 'ui-audit-item-discount-overage',
      store_id: 'DEMO-DISCOUNT-OVERAGE',
      business_date: '2026-12-08',
      exceptions: [
        {
          id: 'UI-AUDIT-ITEM-DISCOUNT-ERROR',
          type: 'DISCOUNT_EXCEEDS_ITEM_PRICE',
          family: 'Item',
          rule_id: 'approved-item-discount-limit',
          rule_name: 'Item discount limit',
          amount: '0.01',
          severity: 'Medium',
          confidence: 'High',
          close_impact: 'Yes',
        },
      ],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-ITEM-DISCOUNT-OVERAGE',
          source_record_id: 'POS-ITEM-DISCOUNT-OVERAGE-001',
          source: 'POS',
          type: 'Sale',
          amount: '9.99',
          currency: 'USD',
          reconciliation_status: 'Exception',
          source_payload: { receipt_id: 'ITEM-DISCOUNT-OVERAGE-001' },
          received_at: '2026-12-08T14:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-DISCOUNT-LIMIT',
              description: 'Item with an allocated coupon',
              quantity: '1',
              unit_price: '10.00',
              gross_amount: '10.00',
              tax_amount: '0.00',
              discount_amount: '10.01',
            },
            {
              line_no: 2,
              item_code: 'SKU-FULL-PRICE',
              description: 'Full price balancing item',
              quantity: '1',
              unit_price: '10.00',
              gross_amount: '10.00',
              tax_amount: '0.00',
              discount_amount: '0.00',
            },
          ],
          discounts: [
            {
              kind: 'Coupon',
              code: 'COUPON-OVER-ITEM',
              description: 'Coupon exceeds item price by one cent',
              line_no: 1,
              amount: '10.01',
            },
          ],
          tenders: [
            { tender_type: 'Cash', amount: '9.99', reference: 'ITEM-DISCOUNT-OVERAGE-001' },
          ],
          taxes: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const standaloneGiftCardTenderSource = giftCardTenderFixture
  ? {
      scenario: 'ui-audit-gift-card-tender',
      store_id: 'DEMO-GIFT-CARD',
      business_date: '2026-12-08',
      exceptions: [],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-GIFT-CARD-TENDER',
          source_record_id: 'POS-GIFT-CARD-001',
          source: 'POS',
          type: 'Sale',
          amount: '100.00',
          currency: 'USD',
          reconciliation_status: 'Matched',
          source_payload: { receipt_id: 'GIFT-CARD-RECEIPT-001' },
          received_at: '2026-12-08T14:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-GIFT-CARD-SALE',
              description: 'Sale paid with a Gift Card',
              quantity: '1',
              unit_price: '100.00',
              gross_amount: '100.00',
              tax_amount: '0.00',
              discount_amount: '0.00',
            },
          ],
          discounts: [],
          tenders: [
            {
              tender_type: 'GiftCard',
              amount: '100.00',
              reference: 'GC-2048',
              authorization: 'AUTH-77',
            },
          ],
          taxes: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const standaloneLoyaltyRedemptionSource = loyaltyRedemptionFixture
  ? {
      scenario: 'ui-audit-loyalty-redemption',
      store_id: 'DEMO-LOYALTY',
      business_date: '2026-12-08',
      exceptions: [],
      reference_field_definitions: [
        { code: 'LOYALTY_POINTS_REDEEMED', name: 'Points redeemed', level: 'Customer' },
        { code: 'LOYALTY_VALUE_APPLIED', name: 'Loyalty value applied', level: 'Customer' },
      ],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-LOYALTY-REDEMPTION',
          source_record_id: 'POS-LOYALTY-001',
          source: 'POS',
          type: 'Sale',
          transaction_number: 'LOY-1001',
          amount: '95.00',
          currency: 'USD',
          reconciliation_status: 'Matched',
          source_payload: {
            receipt_id: 'LOYALTY-RECEIPT-001',
            transaction_number: 'LOY-1001',
          },
          customer_attributes: {
            LOYALTY_POINTS_REDEEMED: '250',
            LOYALTY_VALUE_APPLIED: '5.00',
          },
          received_at: '2026-12-08T14:00:00Z',
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-LOYALTY-SALE',
              description: 'Sale with recorded loyalty redemption',
              quantity: '1',
              unit_price: '100.00',
              gross_amount: '100.00',
              tax_amount: '0.00',
              discount_amount: '5.00',
            },
          ],
          discounts: [
            {
              kind: 'Loyalty redemption',
              code: 'POINTS-250',
              description: 'Recorded loyalty value applied',
              line_no: 1,
              amount: '5.00',
            },
          ],
          tenders: [{ tender_type: 'Card', amount: '95.00', reference: 'LOYALTY-SALE-001' }],
          taxes: [],
        },
      ],
      store_day_totals: [],
    }
  : null;
const transactionRegisterSourceFallback = transactionRegisterFlow
  ? {
      scenario: 'ui-audit-transaction-register-filter',
      store_id: 'DEMO-REGISTER-FILTER',
      business_date: '2026-12-08',
      exceptions: [],
      transactions: [
        {
          transaction_id: 'UI-AUDIT-REGISTER-001',
          source_record_id: 'POS-UI-AUDIT-REGISTER-001',
          source: 'POS',
          type: 'Sale',
          amount: '20.00',
          currency: 'USD',
          payment_reference: 'REGISTER-FILTER-REF-001',
          received_at: '2026-12-08T10:00:00Z',
          source_payload: { receipt_id: 'REGISTER-FILTER-RECEIPT-001' },
          lines: [
            {
              line_no: 1,
              item_code: 'UX-REGISTER-ITEM-001',
              description: 'Transaction register filter demo item',
              quantity: '1.000',
              unit_price: '20.00',
              gross_amount: '20.00',
              tax_amount: '0.00',
            },
          ],
          tenders: [{ tender_type: 'Cash', amount: '20.00', reference: null }],
          taxes: [],
          discounts: [],
        },
      ],
      store_day_totals: [
        {
          id: 'ui-audit-register-sales-total',
          name: 'Sales',
          level: 'Store',
          calculated: '20.00',
          declared: '20.00',
          variance: '0.00',
          currency: 'USD',
        },
      ],
    }
  : null;
const baseSelectedSource =
  standaloneReturnSource ||
  standaloneExchangeSource ||
  standaloneNegativeSalePriceSource ||
  standaloneItemDiscountOverageSource ||
  standaloneGiftCardTenderSource ||
  standaloneLoyaltyRedemptionSource ||
  standaloneZeroValueSource ||
  standaloneSplitTenderSource ||
  transactionRegisterSourceFallback ||
  (matchingSource?.transactions?.length ||
  matchingSource?.store_day_totals?.length ||
  matchingSource?.exceptions?.length
    ? matchingSource
    : null) ||
  evaluationSourceFallback;
const headerOnlyDetailFixture = process.env.UI_AUDIT_HEADER_ONLY_DETAIL === '1';
const partialItemDetailFixture = process.env.UI_AUDIT_PARTIAL_ITEM_DETAIL === '1';
const selectedSourceBaseFixture =
  returnLineageFixture && baseSelectedSource
    ? {
        ...baseSelectedSource,
        transactions: (baseSelectedSource.transactions || []).slice(0, 1).map((transaction) => ({
          ...transaction,
          type: 'Return',
          amount: `-${String(transaction.amount || '1.00').replace(/^-/, '')}`,
          lines: (transaction.lines || []).map((line) => ({
            ...line,
            quantity: `-${String(line.quantity || '1').replace(/^-/, '')}`,
            gross_amount: `-${String(line.gross_amount || line.unit_price || '0.00').replace(/^-/, '')}`,
            tax_amount: `-${String(line.tax_amount || '0.00').replace(/^-/, '')}`,
            discount_amount: `-${String(line.discount_amount || '0.00').replace(/^-/, '')}`,
          })),
          discounts: (transaction.discounts || []).map((discount) => ({
            ...discount,
            amount: `-${String(discount.amount || '0.00').replace(/^-/, '')}`,
          })),
          taxes: (transaction.taxes || []).map((tax) => ({
            ...tax,
            amount: `-${String(tax.amount || '0.00').replace(/^-/, '')}`,
          })),
          tenders: (transaction.tenders || []).map((tender) => ({
            ...tender,
            amount: `-${String(tender.amount || '0.00').replace(/^-/, '')}`,
          })),
          original_reference:
            returnWithoutReceipt || returnReferenceRequired
              ? null
              : returnCrossStoreCandidate
                ? 'SALE-CROSS-STORE'
                : 'SALE-MISSING',
          source_payload: {
            ...transaction.source_payload,
            original_reference:
              returnWithoutReceipt || returnReferenceRequired
                ? null
                : returnCrossStoreCandidate
                  ? 'SALE-CROSS-STORE'
                  : 'SALE-MISSING',
          },
        })),
      }
    : process.env.UI_AUDIT_MISSING_TAX === '1' && baseSelectedSource?.transactions?.[0]
      ? {
          ...baseSelectedSource,
          exceptions: [
            {
              ...(baseSelectedSource.exceptions?.[0] || {}),
              type: 'TAX_MISMATCH',
              amount: '7.50',
            },
          ],
          transactions: baseSelectedSource.transactions.slice(0, 1).map((transaction) => ({
            ...transaction,
            type: 'Sale',
            amount: '100.00',
            lines: (transaction.lines || []).map((line) => ({
              ...line,
              tax_code: line.tax_code || 'TX',
              tax_rate: line.tax_rate && Number(line.tax_rate) > 0 ? line.tax_rate : '0.0750',
              tax_amount: '0.00',
            })),
            taxes: [],
            tenders: [
              {
                tender_type: 'Cash',
                type: 'Cash',
                amount: '100.00',
                reference: 'RECEIPT-TAX-MISSING',
              },
            ],
          })),
        }
      : process.env.UI_AUDIT_INVALID_TAX_AMOUNT === '1' && baseSelectedSource?.transactions?.[0]
        ? {
            ...baseSelectedSource,
            exceptions: [
              {
                ...(baseSelectedSource.exceptions?.[0] || {}),
                type: 'TAX_MISMATCH',
                amount: '5.00',
              },
            ],
            transactions: baseSelectedSource.transactions.slice(0, 1).map((transaction) => ({
              ...transaction,
              type: 'Sale',
              amount: '107.50',
              lines: (transaction.lines || []).slice(0, 1).map((line) => ({
                ...line,
                gross_amount: '100.00',
                tax_code: 'TX',
                tax_rate: '0.0750',
                tax_amount: '7.50',
              })),
              taxes: [
                {
                  tax_code: 'TX',
                  tax_name: 'Sales tax',
                  rate: '0.0750',
                  taxable_amount: '100.00',
                  tax_amount: '2.50',
                },
              ],
              tenders: [
                {
                  tender_type: 'Cash',
                  type: 'Cash',
                  amount: '107.50',
                  reference: 'RECEIPT-TAX-SUMMARY',
                },
              ],
            })),
          }
        : partialItemDetailFixture && baseSelectedSource?.transactions?.[0]
          ? {
              ...baseSelectedSource,
              exceptions: [
                {
                  ...(baseSelectedSource.exceptions?.[0] || {}),
                  type: 'ITEM_DETAIL_MISSING',
                  amount: String(baseSelectedSource.transactions[0].amount || '100.00').replace(
                    /^-/,
                    ''
                  ),
                },
              ],
              transactions: baseSelectedSource.transactions.slice(0, 1).map((transaction) => {
                const partialLine = (transaction.lines || [])[0] || {
                  line_no: 1,
                  item_code: 'SKU-PARTIAL-DETAIL-01',
                  description: 'Loaded receipt line',
                  quantity: '1',
                  unit_price: String(transaction.amount || '100.00'),
                  gross_amount: String(transaction.amount || '100.00'),
                  tax_amount: '0.00',
                };
                return {
                  ...transaction,
                  type: 'Sale',
                  lines: [partialLine],
                  source_payload: {
                    ...(transaction.source_payload || {}),
                    item_code: partialLine.item_code,
                    expected_line_count: 2,
                  },
                };
              }),
            }
          : headerOnlyDetailFixture && baseSelectedSource?.transactions?.[0]
            ? {
                ...baseSelectedSource,
                exceptions: [
                  {
                    ...(baseSelectedSource.exceptions?.[0] || {}),
                    type: 'ITEM_DETAIL_MISSING',
                    amount: String(baseSelectedSource.transactions[0].amount || '100.00').replace(
                      /^-/,
                      ''
                    ),
                  },
                ],
                transactions: baseSelectedSource.transactions.slice(0, 1).map((transaction) => ({
                  ...transaction,
                  type: 'Sale',
                  amount: String(transaction.amount || '100.00').replace(/^-/, ''),
                  lines: [],
                  taxes: [],
                  discounts: [],
                  tenders: [
                    {
                      tender_type: 'Cash',
                      type: 'Cash',
                      amount: String(transaction.amount || '100.00').replace(/^-/, ''),
                      reference: 'RECEIPT-HEADER-ONLY',
                    },
                  ],
                })),
              }
            : process.env.UI_AUDIT_MULTI_EXCEPTION_TRANSACTION === '1' &&
                baseSelectedSource?.transactions?.[0]
              ? {
                  ...baseSelectedSource,
                  transactions: baseSelectedSource.transactions.slice(0, 1).map((transaction) => {
                    const unknownTender = {
                      tender_type: 'UNRECOGNIZED_POS_TENDER',
                      type: 'UNRECOGNIZED_POS_TENDER',
                      amount: transaction.amount,
                      reference: 'POS-TENDER-UNKNOWN-01',
                      authorization: 'POS-AUTH-UNKNOWN-01',
                    };
                    return {
                      ...transaction,
                      tenders: [unknownTender],
                      source_payload: {
                        ...(transaction.source_payload || {}),
                        tenders: [unknownTender],
                      },
                    };
                  }),
                }
              : baseSelectedSource;
const selectedSource =
  process.env.UI_AUDIT_MISC_TOTAL_FIXTURE === '1' && selectedSourceBaseFixture
    ? {
        ...selectedSourceBaseFixture,
        store_day_totals: [
          ...(selectedSourceBaseFixture.store_day_totals || []),
          {
            id: 'ui-audit-demo-tax-total',
            name: 'Demo tax collected',
            category: 'Miscellaneous',
            reporting_category: 'Tax',
            calculated: '7.50',
            declared: null,
            currency: 'USD',
            level: 'Store',
            audit_version: 1,
            definition_revision: 1,
          },
          {
            id: 'ui-audit-demo-sales-total',
            name: 'Demo store sales',
            category: 'Sales',
            reporting_category: 'Sales',
            calculated: '100.00',
            declared: null,
            currency: 'USD',
            level: 'Store',
            audit_version: 1,
            definition_revision: 1,
          },
        ],
      }
    : selectedSourceBaseFixture;
const requestedTransactionId =
  process.env.UI_AUDIT_TRANSACTION_ID ||
  (process.env.UI_AUDIT_AGENT_PROPOSALS === '1'
    ? selectedSource?.transactions?.find((transaction) => transaction.source === 'Processor')
        ?.transaction_id
    : undefined);
const sourceSelectedTransaction = requestedTransactionId
  ? selectedSource?.transactions?.find(
      (transaction) => transaction.transaction_id === requestedTransactionId
    )
  : selectedSource?.transactions?.[0];
if (requestedTransactionId && !sourceSelectedTransaction) {
  throw new Error(
    `No source transaction fixture ${requestedTransactionId} exists for case ${requestedCaseId || selectedActivity?.case_id || 'default'}`
  );
}
const selectedTransaction =
  process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1' &&
  sourceSelectedTransaction?.lines?.[0]?.item_code
    ? {
        ...sourceSelectedTransaction,
        source_payload: {
          ...sourceSelectedTransaction.source_payload,
          // This mode represents an independently verified POS source record. Keep it
          // explicit so ordinary missing-Product fixtures retain their original lineage.
          item_code: sourceSelectedTransaction.lines[0].item_code,
        },
      }
    : sourceSelectedTransaction &&
        selectedActivity?.scenario === 'tender_not_found-reference-updated-after-case-detection' &&
        selectedEvaluationScenario?.records?.[0]
      ? {
          ...sourceSelectedTransaction,
          tenders:
            selectedEvaluationScenario.records[0].tenders ||
            selectedEvaluationScenario.records[0].payload?.tenders ||
            sourceSelectedTransaction.tenders,
          source_payload: {
            ...sourceSelectedTransaction.source_payload,
            ...selectedEvaluationScenario.records[0].payload,
          },
        }
      : sourceSelectedTransaction;
if (process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1' && selectedTransaction) {
  const linkedSourceTransaction = selectedSource?.transactions?.find(
    (transaction) => transaction.transaction_id === selectedTransaction.transaction_id
  );
  if (linkedSourceTransaction) {
    linkedSourceTransaction.source_payload = {
      ...linkedSourceTransaction.source_payload,
      item_code: selectedTransaction.lines?.[0]?.item_code,
    };
  }
}
if (
  (process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE === '1' ||
    process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE === '1') &&
  process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1' &&
  selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog' &&
  selectedTransaction?.lines?.[0]?.item_code
) {
  const productCode = selectedTransaction.lines[0].item_code;
  const appliedRevision = selectedSource?.catalog_snapshots?.[0]?.details?.applied_generation ?? 2;
  selectedActivity.actual_recommendation_action = 'Manual Review';
  selectedActivity.events.push({
    event_type: 'AGENT_RUN',
    actor: 'investigation-agent',
    description: 'Investigation completed with verified POS and Product lookup evidence',
    created_at: '2026-12-12T10:00:00Z',
    activity: {
      kind: 'agent_run',
      specialist: 'Investigation Agent',
      exception_types: ['SKU_NOT_FOUND'],
      status: 'Completed',
      summary:
        'The POS Product code matches the transaction line and is absent from the applied Product snapshot. Sale-date validity remains unverified until the approved ERP sync is reviewed.',
      hypotheses: [
        {
          cause: 'Product code absent from applied Product snapshot',
          verdict: 'supported',
          reasoning: `The POS source record and transaction line both report ${productCode}. Applied Product snapshot revision ${appliedRevision} has no matching record. This does not establish sale-date validity; sync the approved ERP Product record, rerun transaction audit, and re-total the Store Day.`,
          cited_ids: [selectedTransaction.source_record_id].filter(Boolean),
        },
        ...(process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1'
          ? [
              {
                cause: 'Receipt identifies SKU-REPLACEMENT-17 as the sold Product',
                verdict: 'supported',
                reasoning:
                  'The linked receipt line POS-RECEIPT-LINE-17 identifies SKU-REPLACEMENT-17, while the normalized POS transaction line carries D335774F58F-SKU-NEW. This supports a governed line correction; it does not authorize the change. Independent Finance approval, transaction re-audit, and Store Day re-total are still required.',
                cited_ids: ['POS-RECEIPT-LINE-17'],
              },
            ]
          : []),
      ],
      missing_evidence: [
        'Product effective-date history',
        ...(process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1' ? [] : ['Receipt line detail']),
      ],
      steps: ['get_source_record', 'lookup_item_catalog'],
      step_statuses: [
        {
          tool: 'get_source_record',
          status: 'completed',
          records_returned: 1,
          observation: {
            source_record_id: selectedTransaction.source_record_id,
            source_system: 'POS',
            status: selectedTransaction.source_status,
            truncated: false,
            source_context: {
              item_code: productCode,
              transaction_line_item_code: productCode,
            },
          },
        },
        {
          tool: 'lookup_item_catalog',
          status: 'completed',
          records_returned: 0,
          observation: {
            catalog_status: 'applied_snapshot',
            catalog_source: 'ERP sync batch',
            catalog_revision: appliedRevision,
            items: [
              {
                item_code: productCode,
                status: 'not_found_in_applied_snapshot',
                effective_date_support: 'not_recorded',
              },
            ],
          },
        },
      ],
    },
  });
}
if (
  process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE === '1' &&
  selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog' &&
  process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE !== '1'
) {
  throw new Error(
    'This Product lifecycle fixture has conflicting POS and normalized Product codes. Use UI_AUDIT_VERIFY_PRODUCT_CODE_MISMATCH=1 to verify the safe handoff, or provide independently verified POS code evidence before running correction/setup.'
  );
}
if (process.env.UI_AUDIT_VERIFY_TRANSACTION_REGISTER_FLOW === '1' && !selectedTransaction) {
  throw new Error(
    'The transaction-register filter flow requires a seeded transaction with a Product code'
  );
}
if (process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1') {
  const sourceProductCode = selectedTransaction?.source_payload?.item_code;
  const transactionProductCode = selectedTransaction?.lines?.[0]?.item_code;
  if (
    !selectedSource?.exceptions?.some((exception) => exception.type === 'SKU_NOT_FOUND') ||
    !selectedTransaction?.source_record_id ||
    !sourceProductCode ||
    sourceProductCode !== transactionProductCode
  ) {
    throw new Error(
      'Verified Product source fixture requires a linked POS Product code matching the transaction line'
    );
  }
}
if (
  process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1' &&
  process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE !== '1'
) {
  throw new Error('Receipt-backed correction fixture also requires verified POS source lineage');
}
const sourceLineageBySystem = {
  POS: 'pos-map-v1',
  OMS: 'oms-map-v1',
  Processor: 'processor-map-v1',
  Bank: 'bank-map-v1',
  ERP: 'erp-map-v1',
  Shopify: 'shopify-map-v1',
};
const sourceLineageFor = (transaction) =>
  transaction?.source_lineage || sourceLineageBySystem[transaction?.source] || null;
const demoCaseId = selectedActivity?.case_id || 'demo-case';
const demoSpecialistConflictId = 'ui-audit-specialist-conflict';
let specialistConflictResolved = false;
let specialistConflictResolution = null;
const demoTransactionId = selectedTransaction?.transaction_id || 'demo-transaction';
const demoStoreId = selectedSource?.store_id || 'STORE-014';
const demoAmount = selectedTransaction?.amount || '1.00';
const demoCurrency = currencyOverride || selectedTransaction?.currency || 'USD';
const isUnknownProductScenario = selectedActivity?.scenario?.startsWith('sku_not_found') ?? false;
const selectedException = selectedSource?.exceptions?.[0] || null;
const demoExceptionAmount = String(selectedException?.amount ?? demoAmount);
const demoExceptionExposure = String(
  selectedException?.exposure ?? selectedException?.amount ?? demoExceptionAmount
);
const selectedExceptionType = specialistConflictFlow
  ? 'DUPLICATE_SALES'
  : selectedException?.type || (isUnknownProductScenario ? 'SKU_NOT_FOUND' : 'AUDIT_EXCEPTION');
const agentProposalFinding =
  'Processor recorded the refund in the next settlement cycle after the stated cutoff';
const agentProposalEvidenceIds = (selectedSource?.transactions || [])
  .slice(0, 2)
  .map((transaction) => transaction.source_record_id)
  .filter(Boolean);
if (process.env.UI_AUDIT_AGENT_PROPOSALS === '1' && agentProposalEvidenceIds.length < 2) {
  throw new Error('Agent proposal fixture requires two linked source record IDs');
}
const displayCaseType = specialistConflictFlow
  ? 'Duplicate sales'
  : isUnknownProductScenario
    ? 'Product not found'
    : selectedExceptionType === 'MISSING_TRAN'
      ? 'Missing Transaction Number'
      : selectedExceptionType === 'RETURN_REF_REQ'
        ? 'Return reference required'
        : selectedExceptionType === 'RETURN_LINK_UNRESOLVED'
          ? 'Return sale link unresolved'
          : configuredRiskPatternTypes.has(selectedExceptionType)
            ? 'Configured transaction rule'
            : selectedExceptionType === 'CONFIGURED_RULE_VARIANCE'
              ? 'Total variance'
              : selectedExceptionType;
const multiExceptionBaseResolved = process.env.UI_AUDIT_MULTI_EXCEPTION_BASE_RESOLVED === '1';
let independentTransactionFindingsFlowExercised = false;
const demoRecommendationAction =
  (process.env.UI_AUDIT_VERIFY_AGENT_GATE || specialistConflictFlow ? 'Manual Review' : null) ||
  selectedActivity?.actual_recommendation_action ||
  'Evidence Retrieval';
const demoDispositionByAction = {
  'Evidence Retrieval': 'Request Evidence',
  'Source Sync Recheck': 'Awaiting Source Data',
  'Manual Review': 'Escalation',
  'Governed Adjustment': 'Correction',
  'Disposition Only': 'Timing',
  'Source Reprocess': 'Recovery',
};
const demoWorkflowByException = {
  SKU_NOT_FOUND:
    'Review the linked POS transaction and observed Product code against the ERP-synced Product table; keep the cause unverified until source detail and the applied Product snapshot are available.',
  TIMING_DIFFERENCE: 'Apply timing classification, monitor the next settlement cycle, then close.',
  DUPLICATE_SALES:
    'Compare both transaction and source IDs, timestamps, lines, tax, and tenders. Keep both sales in Store Day totals while identity is uncertain. If evidence confirms a duplicate, apply the approved disposition, refresh audit, and re-total the Store Day.',
  AMOUNT_MISMATCH:
    'Compare POS and tender amounts with the applicable processor capture and configured tolerance. Correct only from evidence with approval, refresh audit, and re-total Store Day totals.',
  MISSING_REFUND: 'Reprocess the refund, validate the bank posting, then close.',
  UNMATCHED_SALE:
    'Keep the sale match unverified until the processor capture file is synchronized; replay and validate the record before closure.',
  INCOMPLETE_FEED:
    'Keep the control unverified until all required source records are synchronized; replay them and rerun the control before closure.',
  GL_VARIANCE:
    'Review the current Sales Audit Store Day totals and export reference, then route the posting question to Finance.',
  MISSING_GL_POSTING:
    'Check the Sales Audit totals and outbound export reference, then ask Finance to confirm posting status in its financial system.',
  FUTURE_DATED_TRANSACTION:
    'Route the source-assigned business date to its owner for correction and synchronization. Then rerun audit and re-total the Store Day before Finance recheck.',
  RETURN_REF_REQ:
    'Keep the Return unlinked until corrected source detail carries the original-sale reference; then rerun audit and validate the exact link.',
  RETURN_LINK_UNRESOLVED:
    'Keep the supplied reference unverified until the exact Sale or corrected Return detail is synchronized; then rerun audit and validate the link.',
};
const demoWorkflowByScenario = {
  'sku_not_found-reference-updated-after-case-detection':
    'Review the POS transaction and Product table snapshot; confirm the item’s effective date before deciding whether a correction is needed.',
  'sku_not_found-pos-status-suppressed-code':
    'The source Product code remains unverified until corrected POS detail or the approved mapping is synchronized. Do not infer a Product code.',
};
const demoExpectedWorkflow =
  demoWorkflowByScenario[selectedActivity?.scenario] ||
  demoWorkflowByException[selectedExceptionType] ||
  {
    'Evidence Retrieval': 'Recheck after source data sync; keep the finding unverified until then.',
    'Source Sync Recheck':
      'Wait for corrected or matching source detail to synchronize, then rerun the audit and validate the result.',
    'Manual Review': 'Review the cited evidence and record the audit decision.',
    'Governed Adjustment': 'Review the proposed correction, then validate the updated totals.',
    'Disposition Only': 'Apply the supported classification and monitor the next processing cycle.',
    'Source Reprocess': 'Reprocess the source record, then rerun reconciliation.',
  }[demoRecommendationAction] ||
  'Review the cited evidence and record the audit decision.';
const demoManualReviewRationale = selectedActivity?.scenario?.includes('duplicate')
  ? 'Reviewed both order records; processor and settlement evidence is missing, so neither sale is excluded.'
  : selectedExceptionType === 'SKU_NOT_FOUND'
    ? 'Reviewed the available evidence; Product table history and receipt detail are missing, so the product cause remains unconfirmed.'
    : 'Reviewed the cited evidence; the cause remains inconclusive, so no automatic adjustment or exclusion is approved.';
const demoTransactionCount = selectedSource?.transactions?.length ?? 0;
const demoControlRecords = selectedSource?.control_records?.length
  ? selectedSource?.control_records || []
  : storeDayAgentTraceFlow
    ? [
        {
          source_record_id: 'POS-CONTROL-AGENT-DAY-001',
          source: 'POS',
          status: 'Processed',
          payload: {
            record_type: 'DayTotal',
            record_id: 'POS-CONTROL-AGENT-DAY-001',
            store_id: demoStoreId,
            business_date: selectedSource?.business_date || '2026-10-01',
            currency: 'USD',
            declared_count: 5,
            declared_total: '100.00',
          },
        },
      ]
    : process.env.UI_AUDIT_RETOTAL_FLOW && demoTransactionCount > 0
      ? [
          {
            source_record_id: 'DEMO-RETOTAL-CONTROL-001',
            source: 'POS',
            status: 'Processed',
            payload: {
              record_type: 'DayTotal',
              record_id: 'DEMO-RETOTAL-CONTROL-001',
              store_id: demoStoreId,
              business_date: selectedSource?.business_date || '2026-10-01',
              currency: demoCurrency,
              transaction_count: demoTransactionCount,
              declared_total: '20.00',
            },
          },
        ]
      : selectedSource?.control_records || [];
const demoExceptionTypes = (selectedSource?.exceptions || []).map((exception) => exception.type);
const demoSourceBoundaryReady = process.env.UI_AUDIT_CLOSE_READY === '1' || automatedCloseFixture;
const demoIngestState = process.env.UI_AUDIT_SIGNOFF
  ? 'Complete'
  : demoExceptionTypes.some((type) =>
        ['INCOMPLETE_FEED', 'MISSING_TRAN_BIG_GAP', 'SHOPIFY_INCOMPLETE_FEED'].includes(type)
      )
    ? 'Incomplete'
    : demoExceptionTypes.some((type) =>
          ['BALANCING_VARIANCE', 'SHOPIFY_EOD_TOTAL_MISMATCH'].includes(type)
        )
      ? 'Control variance'
      : demoControlRecords.some((record) => record.status === 'Processed')
        ? 'Complete'
        : demoControlRecords.length > 0
          ? 'Not reconciled'
          : demoTransactionCount > 0
            ? 'No control total'
            : 'No data';
const demoIngestDetail =
  demoIngestState === 'Incomplete'
    ? "Fewer transactions arrived than the store's control total"
    : demoIngestState === 'Control variance'
      ? 'Reconciliation found a source control total variance'
      : demoIngestState === 'Complete'
        ? "Transactions match the store's control total"
        : demoIngestState === 'Not reconciled'
          ? 'Control total received; reconciliation has not run'
          : demoIngestState === 'No control total'
            ? 'Transactions arrived but no control total to check them'
            : 'No transactions or control total yet';
const demoDataStatus = demoSourceBoundaryReady
  ? 'Fully Loaded'
  : demoIngestState === 'No data'
    ? 'Ready for Import'
    : 'Partially Loaded';
const demoDataQuality = demoIngestState === 'Complete' ? 'Final' : 'Provisional';
const demoAuditVersion = Math.max(
  1,
  ...(selectedSource?.store_day_totals || []).map((total) => Number(total.audit_version) || 1)
);
let retotalCompleted = false;
const currentDemoAuditVersion = () => demoAuditVersion + (retotalCompleted ? 1 : 0);
const demoUnknownProductCase = {
  id: demoCaseId,
  case_number: selectedActivity?.case_number || 'DEMO-CASE',
  case_type: 'Product not found',
  status: 'Open',
  exposure: demoExceptionExposure,
  currency: demoCurrency,
};
const demoScenarioCase = {
  ...demoUnknownProductCase,
  case_type: displayCaseType,
  status: isExactDuplicateResolvedDemo ? 'Closed' : 'Open',
};
const demoUnknownProductError = {
  id: 'demo-unknown-product-error',
  code: 'SKU_NOT_FOUND',
  family: 'Product',
  detection_origin: 'Sales audit',
  detection_rule_id: 'DEMO-SKU_NOT_FOUND',
  detection_rule_name: 'Product code not found',
  severity: 'High',
  confidence: 'High',
  close_impact: 'Yes',
  close_blocker_reason: 'Product code is not in the Product table',
  status: 'Open',
  override_authority: 'HQ',
  amount: demoExceptionAmount,
  exposure: demoExceptionExposure,
  currency: demoCurrency,
  created_at: selectedTransaction?.received_at || '2026-10-01T10:05:00Z',
  case_id: demoCaseId,
  case_number: selectedActivity?.case_number || 'DEMO-CASE',
  case_status: 'Open',
  transaction_ids: selectedTransaction ? [selectedTransaction.transaction_id] : [],
  correctable_transaction_id: selectedTransaction?.transaction_id || null,
  override_reason: null,
  override_requested_by: null,
  override_requested_at: null,
  override_approved_by: null,
  override_approved_at: null,
};
let demoTransactionError = selectedException
  ? {
      id: selectedException.id || 'demo-scenario-error',
      code: selectedException.type || selectedExceptionType,
      family: selectedException.family || selectedExceptionType.split('_')[0],
      detection_origin: 'Sales audit',
      detection_rule_id: selectedException.rule_id || null,
      detection_rule_name:
        selectedException.rule_name || selectedException.type || 'Audit exception',
      severity: selectedException.severity || 'Not assessed',
      confidence: selectedException.confidence || 'Not assessed',
      status: 'Open',
      close_impact: selectedException.close_impact || 'Not assessed',
      amount: selectedException.amount ?? selectedTransaction?.amount ?? demoAmount,
      case_id: demoCaseId,
      case_number: selectedActivity?.case_number || 'DEMO-CASE',
      case_status: 'Open',
    }
  : isUnknownProductScenario
    ? demoUnknownProductError
    : null;
const storeDayExceptionSeeds =
  selectedSource?.exceptions?.length > 0
    ? selectedSource.exceptions
    : isUnknownProductScenario
      ? [{ type: 'SKU_NOT_FOUND', amount: demoExceptionAmount }]
      : [];
const demoStoreDayErrors = storeDayExceptionSeeds.map((exception, index) => {
  const code = exception.type || selectedExceptionType;
  const unknownProductError = code === 'SKU_NOT_FOUND' ? demoUnknownProductError : {};
  const amount = String(exception.amount ?? demoAmount);
  return {
    ...unknownProductError,
    id: exception.id || `${demoCaseId}-error-${index + 1}`,
    code,
    family: exception.family || unknownProductError.family || code.split('_')[0],
    detection_origin: 'Sales audit',
    detection_rule_id: exception.rule_id || unknownProductError.detection_rule_id || null,
    detection_rule_name: exception.rule_name || code,
    severity: exception.severity || unknownProductError.severity || 'High',
    confidence: exception.confidence || unknownProductError.confidence || 'High',
    close_impact: 'Yes',
    close_blocker_reason: exception.close_blocker_reason || 'Audit finding requires review',
    status: 'Open',
    override_authority: 'HQ',
    amount,
    exposure: String(exception.exposure ?? amount),
    currency: demoCurrency,
    created_at: selectedTransaction?.received_at || '2026-10-01T10:05:00Z',
    case_id: demoCaseId,
    case_number: selectedActivity?.case_number || 'DEMO-CASE',
    case_status: 'Open',
    transaction_ids: selectedTransaction ? [selectedTransaction.transaction_id] : [],
    correctable_transaction_id: selectedTransaction?.transaction_id || null,
    override_reason: null,
    override_requested_by: null,
    override_requested_at: null,
    override_approved_by: null,
    override_approved_at: null,
  };
});
const registerEventType = (type) =>
  ({ PAIDOUT: 'paid_out', PAIDIN: 'paid_in', NO_SALE: 'no_sale', POST_VOID: 'post_void' })[
    String(type || '').toUpperCase()
  ] || String(type || 'event').toLowerCase();
const demoRegisterEventCode = selectedSource?.exceptions?.[0]?.type || null;
const demoRegisterEvents = [...(selectedSource?.register_events || [])]
  .sort((left, right) => {
    const leftNumber = Number(left.transaction_number);
    const rightNumber = Number(right.transaction_number);
    return Number.isFinite(leftNumber) && Number.isFinite(rightNumber)
      ? leftNumber - rightNumber
      : String(left.event_id).localeCompare(String(right.event_id));
  })
  .map((event, index) => ({
    id: event.event_id,
    business_date: selectedSource.business_date,
    event_time: `${selectedSource.business_date}T10:${String(index + 1).padStart(2, '0')}:00Z`,
    store_id: demoStoreId,
    register_id: 'R1',
    cashier_id: 'cashier-01',
    event_type: registerEventType(event.type),
    sub_type: null,
    transaction_number: String(event.transaction_number || '0'),
    original_transaction_number: null,
    reason_code: event.reason_code || null,
    amount: event.amount || null,
    currency: demoCurrency,
    audit_code: demoRegisterEventCode,
    audit_rule_id: selectedSource.exceptions?.[0]?.rule_id || null,
    audit_rule_name: selectedSource.exceptions?.[0]?.type || null,
    details: event.details || {},
  }));
const demoRegisterEvent =
  demoRegisterEvents.find((event) => event.id === process.env.UI_AUDIT_REGISTER_EVENT_ID) ||
  demoRegisterEvents[0] ||
  null;
const demoRegisterEventId = demoRegisterEvent?.id || 'demo-register-event';
let registerCorrectionSubmission = null;
let registerCorrectionStatus = 'Proposed';
const approvedRegisterCorrection = () =>
  process.env.UI_AUDIT_REGISTER_EVENT_REVIEW
    ? { reason_code: 'PETTY_CASH' }
    : registerCorrectionSubmission?.proposed_values || {};
const currentRegisterEvents = () => {
  const updates = registerCorrectionStatus === 'Approved' ? approvedRegisterCorrection() : {};
  return demoRegisterEvents.map((event) => {
    if (event.id !== demoRegisterEventId) return event;
    return {
      ...event,
      reason_code: updates.reason_code || event.reason_code,
      audit_code:
        event.audit_code === 'PAIDOUT_REASON_REQ' && updates.reason_code ? null : event.audit_code,
    };
  });
};
let varianceExplanationSubmission = null;
let cashDeclarationSubmission = null;
let cashDepositSubmission = null;
let sequenceGapDecision = null;
let closureRequestor = null;
const selectedTenderCode =
  selectedTransaction?.tenders?.[0]?.type || selectedTransaction?.tenders?.[0]?.tender_type || null;
const selectedTenderReference = selectedEvaluationScenario?.tender_references?.find(
  (reference) => reference.code === selectedTenderCode
);
const tenderReferenceUpdatedAfterDetection =
  selectedEvaluationScenario?.expected_tender_reference_timing?.[selectedTenderCode] === true;
const demoTimeline = (selectedActivity?.events || []).map((event, index) => ({
  id: `${demoCaseId}-event-${index + 1}`,
  seq: index + 1,
  investigation_id:
    event.event_type === 'INVESTIGATION_COMPLETED'
      ? event.description.match(/Investigation\s+(INV-[A-Z0-9]+)/)?.[1]
      : undefined,
  event_type: event.event_type,
  actor: event.actor,
  description: event.description,
  created_at: event.created_at,
  specialist_activity:
    event.activity?.kind === 'agent_run' &&
    typeof event.activity.status === 'string' &&
    event.activity.status.toLowerCase().includes('no result') &&
    !event.activity.failure_summary &&
    selectedActivity?.run_diagnostics?.outcome === 'no_structured_result'
      ? {
          ...event.activity,
          failure_summary:
            selectedActivity.run_diagnostics.error_type === 'TimeoutError'
              ? 'The investigation timed out before findings were returned. No cause was asserted; the current recommendation remains in effect. Retry or continue manual review.'
              : 'The agent run ended before it submitted findings. No cause was asserted; the current recommendation remains in effect. Retry or continue manual review.',
        }
      : event.activity?.kind === 'evidence_fallback' &&
          event.activity.hypotheses?.length === 0 &&
          selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog' &&
          selectedExceptionType === 'SKU_NOT_FOUND' &&
          selectedSource?.catalog_snapshots?.[0]?.event_id &&
          selectedTransaction?.lines?.[0]?.item_code
        ? {
            ...event.activity,
            hypotheses: [
              {
                cause: 'Product code absent from applied Product snapshot',
                verdict: 'supported',
                reasoning: `The POS transaction contains Product code ${selectedTransaction.lines[0].item_code}, and the applied Product snapshot at revision ${selectedSource.catalog_snapshots[0].details?.applied_generation} has no matching record. This establishes absence from that snapshot only. Effective-date history is not recorded, so it does not establish whether the Product was valid on the sale date. After Product setup or an approved code correction, revalidate linked transaction lines, re-total the Store Day, and rerun the audit before closing the case.`,
                cited_ids: [
                  selectedSource.catalog_snapshots[0].event_id,
                  selectedTransaction.source_record_id,
                ].filter(Boolean),
              },
              ...(process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1'
                ? [
                    {
                      cause: 'POS Product code matches normalized transaction line',
                      verdict: 'supported',
                      reasoning: `The original POS record reports Product code ${selectedTransaction.source_payload?.item_code || selectedTransaction.lines[0].item_code}, which matches transaction ${selectedTransaction.transaction_id} line ${selectedTransaction.lines[0].line_no}. This confirms the code passed from POS; it does not establish that the code is correct for the item sold or valid in Product data on the sale date.`,
                      cited_ids: [
                        selectedTransaction.source_record_id,
                        selectedTransaction.transaction_id,
                      ].filter(Boolean),
                    },
                  ]
                : []),
              ...(process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1'
                ? [
                    {
                      cause: 'Receipt identifies SKU-REPLACEMENT-17 as the sold Product',
                      verdict: 'supported',
                      reasoning:
                        'The linked receipt line POS-RECEIPT-LINE-17 identifies SKU-REPLACEMENT-17, while the normalized POS transaction line carries D335774F58F-SKU-NEW. This receipt evidence supports proposing a governed line correction; it does not authorize the change. Obtain independent Finance approval, then re-audit and re-total the Store Day.',
                      cited_ids: [
                        'POS-RECEIPT-LINE-17',
                        selectedTransaction.source_record_id,
                      ].filter(Boolean),
                    },
                  ]
                : []),
            ],
            // Keep the displayed check list aligned with the outcomes we actually
            // recorded. Some older demo events carry only a partial step_statuses
            // list; retaining their broader `steps` list makes the UI correctly
            // report missing outcomes, but obscures this verified fixture's result.
            steps:
              process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1'
                ? [
                    ...(event.activity.step_statuses || [])
                      .filter((step) => step.tool !== 'get_source_record')
                      .map((step) => step.tool),
                    'get_source_record',
                  ]
                : event.activity.steps,
            step_statuses:
              process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1'
                ? [
                    ...(event.activity.step_statuses || []).filter(
                      (step) => step.tool !== 'get_source_record'
                    ),
                    {
                      tool: 'get_source_record',
                      status: 'completed',
                      records_returned: 1,
                      observation: {
                        source_record_id: selectedTransaction.source_record_id,
                        source_system: selectedTransaction.source,
                        status: selectedTransaction.source_status,
                        truncated: false,
                        source_context: {
                          item_code:
                            selectedTransaction.source_payload?.item_code ||
                            selectedTransaction.lines[0].item_code,
                          source_mapping: selectedTransaction.source_lineage,
                          ...(process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1'
                            ? {
                                receipt_id: selectedTransaction.source_payload?.receipt_id,
                                receipt_product_code: 'SKU-REPLACEMENT-17',
                              }
                            : {}),
                        },
                      },
                    },
                  ]
                : event.activity.step_statuses,
          }
        : event.activity?.kind === 'evidence_fallback' &&
            event.activity.hypotheses?.length === 0 &&
            selectedActivity?.scenario === 'tender_missing-pos-receipt-has-no-tender-rows' &&
            selectedExceptionType === 'TENDER_MISSING' &&
            Array.isArray(selectedTransaction?.source_payload?.tenders) &&
            selectedTransaction.source_payload.tenders.length === 0
          ? {
              ...event.activity,
              summary:
                'The linked POS sale payload contains no tender rows. It does not establish whether tender detail was omitted or delivered separately; The source delivery pattern remains unverified until receipt or linked payment detail is available.',
              hypotheses: [
                {
                  cause: 'Selling system omitted tender rows from the sale',
                  verdict: 'inconclusive',
                  reasoning:
                    'The linked POS sale payload contains no tender rows, but that does not establish whether the selling system omitted them or sends tender detail separately. The source delivery pattern remains unverified until receipt or linked payment detail is available; do not infer a tender type or amount from the sale total.',
                  cited_ids: [selectedTransaction.source_record_id].filter(Boolean),
                },
                {
                  cause: 'Tender detail was delivered separately from the sale',
                  verdict: 'inconclusive',
                  reasoning:
                    'The POS sale payload has no tender rows, but no separate tender feed or receipt was returned for this case. The source delivery pattern and payment detail remain unverified; do not propose a correction without them.',
                  cited_ids: [selectedTransaction.source_record_id].filter(Boolean),
                },
              ],
              step_statuses: [
                ...(event.activity.step_statuses || []).filter(
                  (step) => step.tool !== 'get_source_record'
                ),
                {
                  tool: 'get_source_record',
                  status: 'completed',
                  records_returned: 1,
                  observation: {
                    source_record_id: selectedTransaction.source_record_id,
                    source_system: 'POS',
                    status: selectedTransaction.source_status,
                    truncated: false,
                    source_context: {
                      record_type: selectedTransaction.source_payload.record_type,
                      amount: selectedTransaction.source_payload.amount,
                      tender_row_count: 0,
                    },
                  },
                },
              ],
            }
          : event.activity?.kind === 'evidence_fallback' &&
              event.activity.hypotheses?.length === 0 &&
              selectedActivity?.scenario ===
                'tender_not_found-reference-updated-after-case-detection' &&
              selectedTenderReference &&
              tenderReferenceUpdatedAfterDetection
            ? {
                ...event.activity,
                summary:
                  `Tender type ${selectedTenderCode} is active now and its reference was updated after case detection. ` +
                  'Historical effective dates are unavailable, so sale-date validity remains unverified.',
                hypotheses: [
                  {
                    cause: 'Tender reference updated after case detection',
                    verdict: 'supported',
                    reasoning:
                      `Tender type ${selectedTenderCode} is active in the current reference data, which was updated at ${selectedTenderReference.updated_at} after this case was detected. ` +
                      'Reference history and effective dates are unavailable, so this does not establish whether the tender type was valid when the sale occurred.',
                    cited_ids: [
                      'tender-reference-0',
                      `tender-row-${selectedTenderCode}`,
                      selectedTransaction?.transaction_id,
                      selectedTransaction?.source_record_id,
                    ].filter(Boolean),
                  },
                ],
                step_statuses: [
                  ...(event.activity.step_statuses || []).filter(
                    (step) => step.tool !== 'lookup_tender_references'
                  ),
                  {
                    tool: 'lookup_tender_references',
                    status: 'completed',
                    records_returned: 1,
                    observation: {
                      reference_scope:
                        'Current manually governed Tender references; history and effective dates are not recorded.',
                      catalog_status: 'references_present',
                      tender_types: [
                        {
                          tender_type: selectedTenderCode,
                          status: 'active',
                          reference_id: 'tender-reference-0',
                          name: selectedTenderReference.name,
                          reference_updated_at: selectedTenderReference.updated_at,
                          updated_after_case_detection: true,
                          transaction_tender_ids: [`tender-row-${selectedTenderCode}`],
                          transaction_ids: [selectedTransaction?.transaction_id].filter(Boolean),
                          source_record_ids: [selectedTransaction?.source_record_id].filter(
                            Boolean
                          ),
                          configuration: selectedTenderReference.attributes || {},
                        },
                      ],
                    },
                  },
                ],
              }
            : event.activity || null,
}));
if (
  verifyRegisterCashierCase &&
  selectedEvaluationScenario?.expected_register_cashier &&
  selectedTransaction &&
  !selectedActivity?.scenario?.endsWith('with-no-evidence')
) {
  const evidenceFallback = demoTimeline.findLast(
    (event) => event.specialist_activity?.kind === 'evidence_fallback'
  );
  if (evidenceFallback) {
    const status = selectedEvaluationScenario.expected_register_cashier;
    const observation = {
      reference_scope:
        'Current Register and Cashier references with recorded effective dates when available',
      note: 'An active reference without effective dates does not establish validity on the transaction date.',
      transactions: [
        {
          transaction_id: selectedTransaction.transaction_id,
          register: {
            code:
              selectedTransaction.register_id ||
              selectedTransaction.source_payload?.register_id ||
              null,
            status: status.register,
            effective_date_state: status.register === 'active' ? 'not_recorded' : undefined,
          },
          cashier: {
            code:
              selectedTransaction.cashier_id ||
              selectedTransaction.source_payload?.cashier_id ||
              null,
            status: status.cashier,
            effective_date_state: status.cashier === 'active' ? 'not_recorded' : undefined,
          },
        },
      ],
      truncated: false,
    };
    const activity = evidenceFallback.specialist_activity;
    const lookupResult = {
      tool: 'lookup_register_cashier_references',
      status: 'completed',
      records_returned: 1,
      observation,
    };
    const existingOutcomes = activity.step_statuses || [];
    activity.step_statuses = existingOutcomes.some(
      (step) => step.tool === 'lookup_register_cashier_references'
    )
      ? existingOutcomes.map((step) =>
          step.tool === 'lookup_register_cashier_references' ? lookupResult : step
        )
      : [...existingOutcomes, lookupResult];
  }
}
if (
  storeReferenceFallbackFlow &&
  selectedActivity?.scenario === 'store-not-found-pos-id-absent-from-active-references'
) {
  if (
    !selectedTransaction?.source_record_id ||
    selectedTransaction.source_payload?.store_id !== 'STORE-UNKNOWN'
  ) {
    throw new Error(
      'The Store-reference fallback journey requires the original STORE-UNKNOWN source'
    );
  }
  demoTimeline.push({
    id: `${demoCaseId}-store-reference-fallback`,
    seq: demoTimeline.reduce((latest, event) => Math.max(latest, event.seq), 0) + 1,
    event_type: 'AGENT_EVIDENCE_FALLBACK',
    actor: 'evidence-validation-fallback',
    description: 'Read-only Store-reference validation fallback completed',
    created_at: '2026-12-06T10:00:00Z',
    specialist_activity: {
      kind: 'evidence_fallback',
      specialist: 'Evidence validation fallback',
      exception_types: ['STORE_NOT_FOUND'],
      status: 'Completed',
      summary:
        'The original POS source confirms Store code STORE-UNKNOWN. Current Store references do not contain it; whether the source mapping or Store setup needs correction remains for the authorized owners to confirm. Re-audit and re-total the Store Day after the approved update.',
      hypotheses: [
        {
          cause: 'The POS store code is not present in the maintained Store references',
          verdict: 'supported',
          reasoning:
            'The original POS payload contains Store code STORE-UNKNOWN, which is not present in the current maintained Store references. This confirms the current reference gap but does not establish whether setup or source mapping should change.',
          cited_ids: [selectedTransaction.source_record_id, selectedTransaction.transaction_id],
        },
        {
          cause: 'The source store mapping is incorrect',
          verdict: 'inconclusive',
          reasoning:
            'The current Store references do not contain STORE-UNKNOWN, but the available evidence does not show whether the source mapping is wrong or the Store reference is missing. Keep this cause inconclusive until the source mapping or ERP setup is confirmed and synchronized.',
          cited_ids: [selectedTransaction.source_record_id, selectedTransaction.transaction_id],
        },
      ],
      contradictions: [],
      missing_evidence: [],
      steps: ['list_transactions', 'lookup_store_references', 'get_source_record'],
      step_statuses: [
        {
          tool: 'list_transactions',
          status: 'completed',
          records_returned: 1,
          observation: {
            transactions: [
              {
                transaction_id: selectedTransaction.transaction_id,
                store_id: selectedSource.store_id,
                source_store_id: 'STORE-UNKNOWN',
                source_record_id: selectedTransaction.source_record_id,
                source_system: 'POS',
                business_date: selectedSource.business_date,
              },
            ],
            truncated: false,
          },
        },
        {
          tool: 'lookup_store_references',
          status: 'completed',
          records_returned: 1,
          observation: {
            reference_scope: 'Current ERP-synced Store references with recorded effective dates',
            catalog_status: 'configured',
            business_date: selectedSource.business_date,
            transactions: [
              {
                transaction_id: selectedTransaction.transaction_id,
                store_id: selectedSource.store_id,
                source_store_id: 'STORE-UNKNOWN',
                source_record_id: selectedTransaction.source_record_id,
                status: 'not_found',
                reference_id: null,
              },
            ],
          },
        },
        {
          tool: 'get_source_record',
          status: 'completed',
          records_returned: 1,
          observation: {
            source_record_id: selectedTransaction.source_record_id,
            source_system: 'POS',
            status: selectedTransaction.source_status,
            source_context: { store_id: 'STORE-UNKNOWN' },
          },
        },
      ],
    },
  });
}
const latestDemoInvestigationId = [...demoTimeline]
  .reverse()
  .find((event) => event.investigation_id)?.investigation_id;
const demoRerunTimeline = () => {
  const routingIndex = demoTimeline.findLastIndex(
    (event) => event.event_type === 'SPECIALIST_ROUTING_PLAN'
  );
  const nextSequence = demoTimeline.reduce((latest, event) => Math.max(latest, event.seq), 0) + 1;
  const specialistCycle =
    routingIndex >= 0
      ? demoTimeline
          .slice(routingIndex)
          .filter((event) =>
            [
              'SPECIALIST_ROUTING_PLAN',
              'SPECIALIST_AGENT_RUN',
              'AGENT_RUN',
              'AGENT_EVIDENCE_FALLBACK',
            ].includes(event.event_type)
          )
      : [];
  const rerunEvents = specialistCycle.map((event, index) => ({
    ...event,
    id: `${demoCaseId}-ui-audit-rerun-${index + 1}`,
    seq: nextSequence + index,
    created_at: '2026-12-05T10:00:00Z',
  }));
  rerunEvents.push({
    id: `${demoCaseId}-ui-audit-rerun-completed`,
    seq: nextSequence + rerunEvents.length,
    event_type: 'INVESTIGATION_COMPLETED',
    actor: 'investigation-agent',
    description: 'Investigation run recorded; evidence checks and specialist findings refreshed.',
    created_at: '2026-12-05T10:00:00Z',
    specialist_activity: null,
  });
  return [...demoTimeline, ...rerunEvents].sort((left, right) => right.seq - left.seq);
};
const demoAgentRun = [...demoTimeline]
  .reverse()
  .find((event) =>
    ['agent_run', 'specialist_run'].includes(event.specialist_activity?.kind || '')
  )?.specialist_activity;
if (demoAgentRun && selectedEvaluationScenario?.expected_missing_evidence?.length) {
  demoAgentRun.missing_evidence = [
    ...new Set([
      ...(demoAgentRun.missing_evidence || []),
      ...selectedEvaluationScenario.expected_missing_evidence,
    ]),
  ];
}
const demoEvidenceFallback = [...demoTimeline]
  .reverse()
  .find((event) => event.specialist_activity?.kind === 'evidence_fallback')?.specialist_activity;
const demoFallbackSourceRecordIds = [
  ...new Set([
    ...(selectedTransaction?.source_record_id ? [selectedTransaction.source_record_id] : []),
    ...(demoEvidenceFallback?.step_statuses || [])
      .filter((outcome) => outcome.tool === 'get_source_record')
      .map((outcome) => outcome.observation?.source_record_id)
      .filter(Boolean),
  ]),
];
const demoHypotheses = demoAgentRun?.hypotheses?.length
  ? demoAgentRun.hypotheses
  : demoEvidenceFallback?.hypotheses || [];
function demoEvidenceCompleteness() {
  const required = demoRequiredEvidence();
  const complete = new Set();
  if (selectedTransaction) {
    complete.add('Transaction detail');
    if (required.includes('Source record')) complete.add('Source record');
  }
  if (required.includes('POS journal') && (selectedSource?.transactions?.length || 0) > 0)
    complete.add('POS journal');
  if (
    selectedExceptionType === 'SKU_NOT_FOUND' &&
    selectedSource?.catalog_snapshots?.some((snapshot) => snapshot.event_id)
  )
    complete.add('Product table lookup');
  if (tenderReferenceUpdatedAfterDetection) complete.add('Tender reference lookup');
  return evidenceCompletenessFor(required, [...complete]);
}
function demoRequiredEvidence() {
  const required = evidenceRequirementsFor(
    selectedExceptionType,
    demoAgentRun?.missing_evidence || []
  );
  if (
    process.env.UI_AUDIT_POS_SUPPRESSED_EVIDENCE &&
    selectedExceptionType === 'SKU_NOT_FOUND' &&
    !required.includes('Recovered POS Product code')
  )
    required.push('Recovered POS Product code');
  if (
    process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1' &&
    selectedExceptionType === 'SKU_NOT_FOUND' &&
    !required.includes('Receipt line detail')
  )
    required.push('Receipt line detail');
  return required;
}
async function submitRetotalWithReason(page, reason) {
  await page.getByRole('button', { name: 'Re-total', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Re-total Store Day' });
  await dialog.waitFor();
  const submit = dialog.getByRole('button', { name: /^Re-total$/ });
  if (!(await submit.isDisabled())) {
    throw new Error('Re-total was enabled before its reason was entered');
  }
  await dialog.getByLabel('Reason').fill(reason);
  await submit.click();
}
const demoFindings = demoHypotheses.map((hypothesis, index) => ({
  id: `${demoCaseId}-finding-${index + 1}`,
  conclusion: hypothesis.cause,
  finding_type:
    hypothesis.verdict === 'supported'
      ? 'Supported Finding'
      : hypothesis.verdict === 'contradicted'
        ? 'Contradicted Finding'
        : 'Inconclusive',
  confidence: 'Not assessed',
  supporting_rationale: hypothesis.reasoning,
}));
const demoEvidenceFindings = demoHypotheses.map((hypothesis) => ({
  cause: hypothesis.cause,
  verdict: hypothesis.verdict,
  observation: hypothesis.reasoning,
  cited_ids: hypothesis.cited_ids || [],
  producer:
    demoAgentRun?.specialist || demoEvidenceFallback?.specialist || 'Evidence validation fallback',
  model: demoAgentRun?.model || null,
}));
const DYNAMIC_SEGMENTS = {
  '[storeId]': demoStoreId,
  '[date]': '2026-10-01',
  '[code]': 'SKU_NOT_FOUND',
};
const dashboardOverview = {
  generated_at: '2026-11-03T10:00:00Z',
  freshness: {
    freshness: 'stale',
    data_as_of: '2026-11-01',
    hours_since_success: 30,
    last_failed: true,
    last_run: { business_date: '2026-11-02', status: 'Failed' },
  },
  work: {
    counts: {
      needs_decision: 4,
      agent_prepared: 1,
      agent_waiting_evidence: 2,
      sla_breached: 3,
      at_risk: 5,
      unassigned: 2,
      mine: 1,
      snoozed: 1,
      open_total: 12,
      stores_affected: 7,
      open_exposure: '1250.00',
      currency: 'USD',
      amounts_by_currency: [],
      straight_through_rate: 82,
      by_day: [
        { date: '2026-10-30', count: 3 },
        { date: '2026-10-31', count: 6 },
        { date: '2026-11-01', count: 4 },
      ],
    },
    queue: [
      {
        id: 'cc-case-1',
        case_number: 'SA-20261102-001',
        case_type: 'Cash variance',
        store_id: 'STORE-014',
        currency: 'USD',
        amount_needs_review: false,
        business_date: '2026-11-02',
        status: 'Open',
        priority: 'Critical',
        exposure: '450.00',
        close_blocking_errors: 1,
        sla_state: 'breached',
        assigned_to: null,
      },
    ],
    mine: [
      {
        id: 'cc-case-2',
        case_number: 'SA-20261102-002',
        case_type: 'Tax mismatch',
        store_id: 'STORE-021',
        currency: 'USD',
        amount_needs_review: false,
        business_date: '2026-11-02',
        status: 'In Review',
        priority: 'High',
        exposure: '85.00',
        close_blocking_errors: 0,
        sla_state: 'at_risk',
        assigned_to: 'ui-audit@example.test',
      },
    ],
    hotspots: {
      stores: [
        { name: 'STORE-014', open: 4, past_sla: 2 },
        { name: 'STORE-021', open: 3, past_sla: 0 },
      ],
      types: [
        { name: 'Cash variance', open: 5, past_sla: 2 },
        { name: 'Tax mismatch', open: 3, past_sla: 0 },
      ],
    },
  },
  store_days: {
    business_date: '2026-11-02',
    expected_stores: 10,
    late_total: 2,
    late_stores: [
      { store_id: 'STORE-014', state: 'Missing Day Close' },
      { store_id: 'STORE-021', state: 'TLOG delayed' },
    ],
    stuck_total: 1,
    stuck_truncated: false,
    stuck: [
      {
        store_id: 'STORE-014',
        business_date: '2026-10-30',
        status: 'Auditing',
        days_open: 4,
        holding_back: ['Missing tender declaration'],
      },
    ],
    missing_transactions: {
      store_days: 2,
      numbers: 4,
      top: [
        { store_id: 'STORE-014', missing: 3 },
        { store_id: 'STORE-021', missing: 1 },
      ],
      top_truncated: false,
    },
  },
  audit_errors: {
    open_total: 7,
    open_types: 3,
    window_days: 30,
    top: [
      { code: 'CASH_OVER_SHORT', label: 'Cash over/short', open_count: 4, open_by_currency: [] },
    ],
  },
  exports: {
    failed: 1,
    pending: 1,
    awaiting_ack: 2,
    failed_batches: [
      {
        id: 'demo-export-1',
        dataset: 'gl',
        destination: 'Finance system',
        error: 'HTTP 503',
        created_at: '2026-11-03T09:00:00Z',
        retries: 0,
      },
    ],
  },
  health: {
    status: 'warning',
    attention_total: 1,
    attention: [
      { name: 'Reconciliation worker', status: 'warning', detail: 'Queue latency is above target' },
    ],
  },
  close: {
    business_date: '2026-11-02',
    expected_stores: 10,
    opened: 9,
    closed: 5,
    ready: 1,
    blocked: 3,
    unchecked: 1,
    blocked_reasons: [
      { reason: 'Needs attention', store_days: 2 },
      { reason: 'Missing source close', store_days: 1 },
    ],
    blocked_examples: [
      { store_id: 'STORE-014', reasons: ['Audit: 2 open case(s)', 'Missing POS Day Close'] },
    ],
    export: { Final: 3, Exported: 1, 'In progress': 1, 'Not exported': 0 },
  },
  balancing: {
    business_date: '2026-11-02',
    by_currency: [
      {
        currency: 'USD',
        store_days: 8,
        stale_store_days: 1,
        out_of_balance: 2,
        short: '125.00',
        over: '18.00',
      },
    ],
    top: [
      { store_id: 'STORE-014', status: 'Auditing', currency: 'USD', variance_amount: '75.00' },
      { store_id: 'STORE-021', status: 'Open', currency: 'USD', variance_amount: '-28.00' },
    ],
    top_truncated: false,
  },
  feeds: {
    stale_after_hours: 24,
    feeds: [
      {
        source_system: 'POS',
        state: 'Current',
        last_accepted_at: '2026-11-03T09:45:00Z',
        received_24h: 10,
        quarantined_total: 0,
      },
      {
        source_system: 'Online',
        state: 'Stale',
        last_accepted_at: '2026-11-02T06:00:00Z',
        received_24h: 0,
        quarantined_total: 2,
      },
    ],
    quarantine_reasons: [{ source_system: 'Online', reason: 'Unknown item code', records: 2 }],
  },
  cash: {
    window_days: 7,
    declarations: 52,
    out_of_balance: 2,
    short: '125.00',
    over: '18.00',
    vouchers_outstanding: [{ currency: 'USD', vouchers: 3, amount: '60.00' }],
    vouchers_expired: [],
  },
  activity: {
    events: [
      {
        seq: 1,
        created_at: '2026-11-03T09:55:00Z',
        actor: 'ui-audit@example.test',
        event_type: 'CASE_ASSIGNED',
        description: 'Assigned SA-20261102-002 to the Sales Auditor',
        case_id: 'cc-case-2',
      },
    ],
  },
  kpis: {
    window_days: 30,
    transactions: 4800,
    exceptions: 52,
    flagged_transactions: 48,
    exception_rate: 10.8,
    accuracy: 99,
    close_target_days: 3,
    due_store_days: 20,
    closed_on_time: 16,
    timeliness: 80,
  },
};

function pagesUnder(folder, prefix = '') {
  return fs.readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    if (entry.name.startsWith('_') || entry.name === 'api') return [];
    const abs = path.join(folder, entry.name);
    if (entry.isDirectory()) {
      return pagesUnder(abs, `${prefix}/${entry.name}`);
    }
    if (entry.name !== 'page.tsx') return [];
    const pathname =
      `${prefix}/${entry.name === 'page.tsx' ? '' : entry.name}`.replace(/\/$/, '') || '/';
    // Do not invent a transaction-detail route for scenarios with no transaction evidence.
    if (pathname.startsWith('/transactions/') && pathname.includes('[id]') && !selectedTransaction)
      return [];
    const resolved = pathname
      .split('/')
      .map((segment) =>
        segment === '[id]'
          ? prefix.startsWith('/cases/')
            ? demoCaseId
            : demoTransactionId
          : DYNAMIC_SEGMENTS[segment] || segment
      )
      .join('/');
    const firstDynamicSegment = pathname
      .split('/')
      .findIndex((segment) => /^\[.+\]$/.test(segment));
    const registryPath =
      firstDynamicSegment >= 0
        ? pathname.split('/').slice(0, firstDynamicSegment).join('/') || '/'
        : pathname;
    return [
      {
        route: resolved,
        registryPath,
      },
    ];
  });
}

const SCREEN_META = {
  '/preferences': [
    'my-preferences',
    'My Preferences',
    'Your Account',
    ['admin', 'finance', 'it', 'analyst', 'viewer'],
  ],
  '/': ['command-center', 'Command Center', 'Workspace', ['analyst', 'finance', 'it']],
  '/tasks': [
    'guided-tasks',
    'Guided Tasks',
    'Workspace',
    ['admin', 'finance', 'it', 'analyst', 'viewer'],
  ],
  '/actions': ['actions', 'Action Center', 'Workspace', ['analyst', 'finance']],
  '/cases': ['cases', 'Cases', 'Workspace', ['analyst', 'finance']],
  '/store-days': [
    'store-days',
    'Store Days & Totals',
    'Store Day Audit',
    ['analyst', 'finance', 'it'],
  ],
  '/totals': ['totals-review', 'Totals Review', 'Store Day Audit', ['analyst', 'finance', 'it']],
  '/summaries': ['summaries', 'Summaries', 'Store Day Audit', ['analyst', 'finance', 'it']],
  '/transactions': [
    'transactions',
    'Transactions',
    'Store Day Audit',
    ['analyst', 'finance', 'it'],
  ],
  '/register-events': [
    'register-events',
    'Register Events',
    'Store Day Audit',
    ['analyst', 'finance', 'it'],
  ],
  '/cash-office': ['cash-office', 'Cash Office', 'Store Day Audit', ['analyst', 'finance']],
  '/ach': ['ach-maintenance', 'ACH Maintenance', 'Store Day Audit', ['finance', 'it']],
  '/foundation': ['foundation', 'Foundation Data', 'Store Day Audit', ['finance', 'it']],
  '/audit-errors': [
    'audit-errors',
    'Audit Errors',
    'Investigate & Correct',
    ['analyst', 'finance', 'it'],
  ],
  '/corrections': [
    'corrections',
    'Transaction Corrections',
    'Investigate & Correct',
    ['analyst', 'finance'],
  ],
  '/audit': ['audit', 'Audit Trail', 'Investigate & Correct', ['finance', 'it']],
  '/agents': ['agents', 'Agents', 'Agents', ['analyst', 'finance', 'it']],
  '/reports': ['reports-index', 'Reports home (redirect)', 'Reports', ['analyst', 'finance', 'it']],
  '/reports/variances': [
    'reports-variances',
    'Total variances',
    'Reports',
    ['analyst', 'finance', 'it'],
  ],
  '/reports/errors': ['reports-errors', 'Errors by store', 'Reports', ['analyst', 'finance', 'it']],
  '/reports/store-days': [
    'reports-store-days',
    'Store day status',
    'Reports',
    ['analyst', 'finance', 'it'],
  ],
  '/reports/tax': ['reports-tax', 'Tax / VAT', 'Reports', ['analyst', 'finance', 'it']],
  '/reports/tax-corrections': [
    'reports-tax-corrections',
    'Tax corrections',
    'Reports',
    ['analyst', 'finance', 'it'],
  ],
  '/reports/flash-totals': [
    'reports-flash-totals',
    'Flash Totals',
    'Reports',
    ['analyst', 'finance', 'it'],
  ],
  '/reports/flash-sales-ytd': [
    'reports-flash-sales-ytd',
    'Flash Sales Year to Date',
    'Reports',
    ['analyst', 'finance', 'it'],
  ],
  '/imports': ['imports', 'Imports', 'Integrations', ['it']],
  '/exports': ['exports', 'Exports', 'Integrations', ['finance', 'it']],
  '/diagnostics/health': ['diagnostics-health', 'System health', 'Diagnostics', ['finance', 'it']],
  '/diagnostics/feeds': ['diagnostics-feeds', 'Data feeds', 'Diagnostics', ['finance', 'it']],
  '/diagnostics/integrity': [
    'diagnostics-integrity',
    'Audit integrity',
    'Diagnostics',
    ['finance', 'it'],
  ],
  '/diagnostics/activity': [
    'diagnostics-activity',
    'Audit activity',
    'Diagnostics',
    ['finance', 'it'],
  ],
  '/activity': ['activity', 'Agent Activity', 'Diagnostics', ['finance', 'it']],
  '/settings': [
    'settings',
    'General',
    'Configuration',
    ['admin', 'finance', 'it', 'analyst', 'viewer'],
  ],
  '/settings/exchange': [
    'settings-exchange',
    'Data Exchange',
    'Configuration',
    ['analyst', 'finance', 'it'],
  ],
  '/settings/integrations': [
    'settings-integrations',
    'Integrations & readiness',
    'Configuration',
    ['finance', 'it'],
  ],
  '/settings/controls': [
    'settings-controls',
    'Totals & audit rules',
    'Configuration',
    ['analyst', 'finance', 'it'],
  ],
  '/settings/close': [
    'settings-close',
    'Tolerances, store-day order and period close',
    'Configuration',
    ['finance', 'it'],
  ],
  '/settings/tenders': [
    'settings-tenders',
    'Tender types',
    'Configuration',
    ['analyst', 'finance', 'it'],
  ],
  '/settings/retention': ['settings-retention', 'Data retention', 'Configuration', ['it']],
  '/settings/agents': ['settings-agents', 'Agents', 'Configuration', ['analyst', 'finance', 'it']],
  '/settings/destinations': [
    'settings-destinations',
    'Export destinations',
    'Configuration',
    ['finance', 'it'],
  ],
  '/settings/access': [
    'settings-access',
    'Roles & access',
    'Configuration',
    ['admin', 'finance', 'it', 'analyst', 'viewer'],
  ],
  '/settings/admin': ['settings-admin', 'Admin', 'Configuration', []],
};
const ROLE_LABELS = {
  admin: 'Administrator',
  finance: 'Finance',
  it: 'IT Admin',
  analyst: 'Sales Auditor',
  viewer: 'Viewer',
};
const discoveredRoutes = pagesUnder(APP_DIR).sort((a, b) => a.route.localeCompare(b.route));
const routeFilter = process.env.UI_AUDIT_ROUTE;
const routeFilters = process.env.UI_AUDIT_ROUTES
  ? new Set(
      process.env.UI_AUDIT_ROUTES.split(',')
        .map((route) => route.trim())
        .filter(Boolean)
    )
  : null;
const routePathOverride = process.env.UI_AUDIT_PATH;
const routes = discoveredRoutes.filter(
  (item) =>
    (!routeFilter || item.route === routeFilter) && (!routeFilters || routeFilters.has(item.route))
);
if (routeFilter && routes.length === 0) {
  throw new Error(`UI_AUDIT_ROUTE did not match a discovered route: ${routeFilter}`);
}
if (routeFilters && routes.length === 0) {
  throw new Error(
    `UI_AUDIT_ROUTES did not match discovered routes: ${[...routeFilters].join(', ')}`
  );
}
const role = defaultAuditRole(process.env.UI_AUDIT_ROLE, Boolean(process.env.UI_AUDIT_SIGNOFF));
const registryPaths = [...new Set(discoveredRoutes.map((item) => item.registryPath))];
// Route pages outside GET /api/me.screens are intentional supporting/legacy pages.
const supportingPagePaths = new Set([
  '/actions/learning',
  '/controls',
  '/corrections/new',
  '/demo-scenarios',
  '/design-system',
  '/diagnostics',
  '/ledger',
  '/login',
  '/pipeline',
]);
const missingScreenMeta = registryPaths.filter(
  (path) => !SCREEN_META[path] && !supportingPagePaths.has(path)
);
if (missingScreenMeta.length) {
  throw new Error(`UI audit navigation metadata missing for: ${missingScreenMeta.join(', ')}`);
}
const registryForRole = (selectedRole) =>
  registryPaths
    .filter((path) => SCREEN_META[path])
    .map((path) => {
      const [key, label, group, allowedRoles] = SCREEN_META[path];
      const allowed = selectedRole === 'admin' || allowedRoles.includes(selectedRole);
      return {
        key,
        path,
        label,
        group,
        allowed,
        roles: allowedRoles.map((r) => ROLE_LABELS[r]),
      };
    });
const registry = registryForRole(role);

let adminHiddenScreens = [];
let adminVisibilitySubmission = null;
const adminConfiguration = () => {
  const screens = registryForRole('admin');
  const protectedKeys = new Set(['my-preferences', 'settings-admin', 'settings-access']);
  const moduleScreens = (group) =>
    screens.filter((screen) => screen.group === group).map((screen) => screen.key);
  return {
    screens: screens.map((screen) => ({
      key: screen.key,
      path: screen.path,
      label: screen.label,
      group: screen.group,
      hidden: adminHiddenScreens.includes(screen.key),
      protected: protectedKeys.has(screen.key),
    })),
    modules: [
      {
        key: 'workspace',
        label: 'Workspace',
        description: 'Guided tasks, Action Center and Cases.',
        screens: ['guided-tasks', 'actions', 'cases'],
      },
      {
        key: 'cash',
        label: 'Cash office and ACH',
        description: 'Cash office deposits and ACH maintenance.',
        screens: ['cash-office', 'ach-maintenance'],
      },
      {
        key: 'reports',
        label: 'Reports',
        description: 'Every report under Reports.',
        screens: moduleScreens('Reports'),
      },
      {
        key: 'diagnostics',
        label: 'Diagnostics',
        description: 'System health, feeds, integrity and activity.',
        screens: moduleScreens('Diagnostics'),
      },
      {
        key: 'corrections',
        label: 'Investigate and correct',
        description: 'Audit errors, transaction corrections and the audit trail.',
        screens: moduleScreens('Investigate & Correct'),
      },
      {
        key: 'integrations',
        label: 'Imports and exports',
        description: 'Source imports and export deliveries.',
        screens: ['imports', 'exports'],
      },
    ],
  };
};

let caseNoteSubmission = null;
let closureRequestSubmission = null;
let closureOpenCaseSummary = null;
let closureApproved = false;
let closureEverApproved = false;
let closureApprover = null;
let dayReopened = false;
let reopenSubmission = null;
let openStoreDaySubmission = null;
let decisionSubmission = null;
let manualDecisionConfigFailureCount = 0;
let agentProposalApprovalSubmission = null;
let correctionSubmission = null;
let chatSubmissions = [];
let taxCorrectionApproved = false;
let taxAuditRefreshed = false;
let productBatchPreviewRequest = null;
let productBatchSubmission = null;
let productBatchRecord = null;
let productDirectWriteAttempt = false;
let operatorReferenceSubmission = null;
let correctedDetailReviewSubmission = null;
let retotalSubmission = null;
let auditedTotalsExportSubmission = null;
let investigationRunRecorded = false;
let productAuditRefreshed = false;
let correctedDetailReviewAttempts = [];
let managerAssignmentSubmission = null;
let assignmentRequest = null;
let snoozeLifecycleState = 'open';
let snoozeLifecycleRequests = [];
let promptSaveSubmission = null;
let promptRestoreSubmission = null;
let uiAuditPromptPending = null;
let uiAuditPromptRecent = [];
let uiAuditPromptProposalSequence = 0;
let uiAuditPromptApprovalActor = null;
let agentSettingsSubmission = null;
let multiStoreImportCompleted = false;
const uiAuditAgentSettings = {
  investigator_enabled: false,
  auto_investigate: false,
  act_duplicate_enabled: process.env.UI_AUDIT_VERIFY_AGENT_SETTINGS === '1',
  act_daily_cap: process.env.UI_AUDIT_VERIFY_AGENT_SETTINGS === '1' ? 50 : 0,
  investigator_max_turns: 8,
  investigator_max_output_tokens: 1200,
  investigator_timeout_s: 90,
  investigator_max_cost_usd: 0.5,
  specialist_max_per_case: 3,
  specialist_budget_share: 0.4,
  specialist_max_turns: 5,
  specialist_max_output_tokens: 600,
  chat_history_turns: 10,
  chat_timeout_s: 60,
  answer_word_limit: 150,
  narration_sentences: 2,
  narration_max_tokens: 250,
  organization_name: 'Nimbus',
  audit_domain: 'retail sales audit',
  reviewer_audience: 'finance reviewer',
  rationale_word_limit: 45,
  summary_max_sentences: 3,
  judgment_rules_enabled: false,
  approval_bypass_enabled: false,
  bypass_requires_second_approver: true,
  auto_review_sample_rate: 0.1,
  bypass_offer_min_approvals: 10,
  bypass_offer_window_days: 30,
  distill_min_support: 5,
  distill_min_agreement: 0.8,
  distill_window_days: 90,
  rule_contradiction_ratio: 0.3,
  rule_contradiction_min: 3,
  model: 'claude-sonnet-5-5',
  specialist_model: 'claude-sonnet-5-5',
  assistant_model: 'claude-sonnet-5-5',
  narration_model: 'claude-sonnet-5-5',
  tools: ['list_transactions'],
};
let uiAuditAgentSettingsHistory = [];
const uiAuditPromptText =
  'Test each candidate cause against retrieved evidence. Cite source records. Keep unsupported causes inconclusive. Do not invent outcomes.';
let uiAuditPromptHistory = [
  {
    version: 1,
    text: uiAuditPromptText,
    note: 'Built-in default',
    active: true,
    created_by: 'system',
    created_at: '2026-12-01T10:00:00Z',
  },
];
let uiAuditPromptActiveVersion = 1;
let correctionReviewStatus = 'Proposed';
let correctionProposedBy = process.env.UI_AUDIT_USER || 'ui-audit@example.test';
let missingTenderAuditRefreshed = false;
let activeUiAuditUser = process.env.UI_AUDIT_USER || 'ui-audit@example.test';
let activeUiAuditRole = role;
let manualReviewStatus = 'Proposed';
let batchRetryCount = 0;
let batchRetryRun = null;
const failedBatchRun = {
  id: 'ui-audit-failed-batch',
  business_date: '2026-10-01',
  status: 'Failed',
  trigger: 'api',
  started_at: '2026-10-02T01:00:00Z',
  finished_at: '2026-10-02T01:01:00Z',
  transactions_loaded: 12,
  matched_pairs: 0,
  cases_created: 0,
  error: 'Batch failed (source timeout)',
  store_day_open_status: null,
  store_days_opened: 0,
  store_days_already_open: 0,
  store_day_open_error: null,
  source_counts: { POS: 12 },
  heartbeat_at: '2026-10-02T01:01:00Z',
};
function uiAuditPromptDetail() {
  const active = uiAuditPromptHistory.find((item) => item.version === uiAuditPromptActiveVersion);
  return {
    name: 'investigator_system',
    label: 'Investigation agent: standing instructions',
    description: 'Rules the investigation agent follows on every case.',
    group: 'Investigation',
    placeholders: [],
    required: [],
    active_version: uiAuditPromptActiveVersion,
    versions: uiAuditPromptHistory.length,
    text: active?.text ?? uiAuditPromptText,
    default: uiAuditPromptText,
    modified: active?.text !== uiAuditPromptText,
    updated_by: active?.created_by ?? 'system',
    updated_at: active?.created_at ?? '2026-12-01T10:00:00Z',
    history: [...uiAuditPromptHistory].sort((a, b) => b.version - a.version),
    proposals: uiAuditPromptPending ? [uiAuditPromptPending] : [],
  };
}

function mockResponse(url) {
  const requestUrl = new URL(url);
  const p = requestUrl.pathname;
  const page = { items: [], total: 0, pages: 1, page: 1, page_size: 50 };
  if (p === '/api/ingest/stats' && multiStoreImportFlow) {
    return multiStoreImportCompleted
      ? { source_records: { Processed: 2 }, transactions: { Exception: 1 } }
      : { source_records: {}, transactions: {} };
  }
  if (process.env.UI_AUDIT_VERIFY_IMPORT_SOURCE_TABLE === '1' && p === '/api/ingest/sources')
    return [
      {
        source_system: 'POS',
        enabled: true,
        in_daily_batch: true,
        manual_sync: true,
        require_day_close: true,
        expected_delivery_count: 3,
        pulled: true,
        configured: true,
        last_received_at: '2026-12-12T08:00:00Z',
        quarantined: 2,
        sync_frequency: null,
        sync_time: null,
        sync_weekday: null,
        sync_timezone: null,
        store_day_cutoff_time: null,
        store_day_cutoff_timezone: null,
        schedule: null,
        last_scheduled_run_at: null,
        last_scheduled_status: null,
        last_scheduled_message: null,
        next_run_at: null,
        delivery_mode: 'trickle',
        poll_interval_minutes: 15,
      },
    ];
  if (process.env.UI_AUDIT_VERIFY_IMPORT_SOURCE_TABLE === '1' && p === '/api/ingest/pos-cutoffs')
    return [];
  if (process.env.UI_AUDIT_VERIFY_IMPORT_SOURCE_TABLE === '1' && p === '/api/stores') return ['S1'];
  if (process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS && p === '/api/agent/prompts') {
    const active = uiAuditPromptHistory.find((item) => item.version === uiAuditPromptActiveVersion);
    return {
      prompts: [
        {
          name: 'investigator_system',
          label: 'Investigation agent: standing instructions',
          description: 'Rules the investigation agent follows on every case.',
          group: 'Investigation',
          placeholders: [],
          required: [],
          active_version: uiAuditPromptActiveVersion,
          versions: uiAuditPromptHistory.length,
          text: active?.text ?? uiAuditPromptText,
          default: uiAuditPromptText,
          modified: active?.text !== uiAuditPromptText,
          updated_by: active?.created_by ?? 'system',
          updated_at: active?.created_at ?? '2026-12-01T10:00:00Z',
        },
      ],
      pending: uiAuditPromptPending ? [uiAuditPromptPending] : [],
      recent: uiAuditPromptRecent,
    };
  }
  if (process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS && p === '/api/agent/prompts/investigator_system')
    return uiAuditPromptDetail();
  if (
    p === `/api/cases/${demoCaseId}/shopify-duplicates/candidates` &&
    selectedSource?.scenario === 'shopify-possible-duplicate-orders-preserve-uncertainty'
  ) {
    const orders = (selectedSource.transactions || []).filter(
      (transaction) => transaction.source === 'Shopify' && transaction.type === 'Order'
    );
    return {
      pairs:
        orders.length === 2
          ? [
              {
                transaction_ids: orders.map((transaction) => transaction.transaction_id),
                labels: orders.map(
                  (transaction) =>
                    `${transaction.payment_reference} · ${transaction.received_at} · ${transaction.currency} ${transaction.amount}`
                ),
              },
            ]
          : [],
    };
  }
  if (p === '/api/transaction-audit-rules' && process.env.UI_AUDIT_EFFECTIVE_RULE) {
    return [
      {
        id: 'ui-audit-seasonal-rule',
        name: 'Seasonal high-value sale',
        error_code: 'HIGH_VALUE_SALE',
        record_type: 'Sale',
        conditions: [{ field: 'signed_amount', operator: 'gt', value: '1000' }],
        match_mode: 'Match',
        evaluation_scope: 'Transaction',
        start_date: '2026-11-01',
        end_date: '2026-11-30',
        location_traits: ['North'],
        execution_order: 10,
        stop_processing: false,
        status: 'Active',
        revision: 2,
        ontology_release: 8,
      },
    ];
  }
  if (
    p === '/api/transaction-adjustments' &&
    (process.env.UI_AUDIT_PRODUCT_CORRECTION_REVIEW ||
      (process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE && correctionSubmission))
  ) {
    const fullLifecycle = Boolean(process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE);
    const lineNo = selectedTransaction?.lines?.[0]?.line_no || 1;
    return {
      items: [
        {
          id: 'ui-audit-product-correction-review',
          transaction_id: fullLifecycle ? correctionSubmission.transaction_id : demoTransactionId,
          adjustment_type: 'Item',
          proposed_values: {
            line_no: lineNo,
            before_item_code:
              correctionSubmission?.proposed_values?.before_item_code ||
              selectedTransaction?.lines?.[0]?.item_code ||
              'UNKNOWN-SKU-17',
            item: fullLifecycle ? correctionSubmission.proposed_values.item : 'SKU-REPLACEMENT-17',
          },
          rationale:
            correctionSubmission?.rationale ||
            'Receipt evidence confirms the intended Product code.',
          status: correctionReviewStatus,
          proposed_by: 'auditor.one',
          reviewed_by: correctionReviewStatus === 'Approved' ? activeUiAuditUser : null,
          created_at: '2026-12-05T10:00:00Z',
        },
      ],
      total: 1,
      pages: 1,
      status_counts: {
        Proposed: correctionReviewStatus === 'Proposed' ? 1 : 0,
        Approved: correctionReviewStatus === 'Approved' ? 1 : 0,
        Rejected: 0,
      },
    };
  }
  if (
    p === '/api/transaction-adjustments' &&
    (process.env.UI_AUDIT_CORRECTION_REVIEW || process.env.UI_AUDIT_CORRECTION_FIXTURE)
  ) {
    return {
      items: [
        {
          id: 'ui-audit-correction-review',
          transaction_id: demoTransactionId,
          adjustment_type: 'ItemDetails',
          proposed_values: {
            line_no: 1,
            fields: { source_attributes: { swiped_or_scanned_at_pos: 'true' } },
          },
          rationale: 'Verified against the original register journal.',
          status: correctionReviewStatus,
          proposed_by: 'auditor@example.test',
          reviewed_by: correctionReviewStatus === 'Approved' ? 'finance@example.test' : null,
          created_at: '2026-12-01T13:30:00Z',
        },
      ],
      total: 1,
      pages: 1,
      status_counts: {
        Proposed: correctionReviewStatus === 'Proposed' ? 1 : 0,
        Approved: correctionReviewStatus === 'Approved' ? 1 : 0,
        Rejected: 0,
      },
    };
  }
  if (
    p === '/api/transaction-adjustments' &&
    (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
      process.env.UI_AUDIT_INVALID_TAX_AMOUNT ||
      tenderAmountCorrectionFlow) &&
    correctionSubmission
  ) {
    return {
      items: [
        {
          id: tenderAmountCorrectionFlow
            ? 'ui-audit-tender-amount-correction'
            : 'ui-audit-missing-tender-correction',
          transaction_id: correctionSubmission.transaction_id,
          adjustment_type: correctionSubmission.adjustment_type,
          proposed_values: correctionSubmission.proposed_values,
          rationale: correctionSubmission.rationale,
          status: correctionReviewStatus,
          proposed_by: correctionProposedBy,
          reviewed_by: correctionReviewStatus === 'Approved' ? activeUiAuditUser : null,
          created_at: '2026-12-05T10:00:00Z',
        },
      ],
      total: 1,
      pages: 1,
      status_counts: {
        Proposed: correctionReviewStatus === 'Proposed' ? 1 : 0,
        Approved: correctionReviewStatus === 'Approved' ? 1 : 0,
        Rejected: correctionReviewStatus === 'Rejected' ? 1 : 0,
      },
    };
  }
  if (p === '/api/transaction-adjustments' && correctionSubmission) {
    return {
      items: [
        {
          id: 'ui-audit-correction',
          transaction_id: correctionSubmission.transaction_id,
          adjustment_type: correctionSubmission.adjustment_type,
          proposed_values: correctionSubmission.proposed_values,
          rationale: correctionSubmission.rationale,
          status: 'Proposed',
          proposed_by: process.env.UI_AUDIT_USER || 'ui-audit@example.test',
          reviewed_by: null,
          created_at: '2026-12-01T13:30:00Z',
        },
      ],
      total: 1,
      pages: 1,
      status_counts: { Proposed: 1, Approved: 0, Rejected: 0 },
    };
  }
  if (
    p === '/api/stores' &&
    (process.env.UI_AUDIT_CASH_OFFICE_FLOW ||
      process.env.UI_AUDIT_OPEN_STORE_DAY ||
      process.env.UI_AUDIT_MISC_TOTAL_FIXTURE === '1')
  )
    return [demoStoreId];
  if (p === '/api/stores' && process.env.UI_AUDIT_FLASH_TREND) return ['STORE-014'];
  if (p === '/api/lookups/registers' && process.env.UI_AUDIT_CASH_OFFICE_FLOW)
    return [{ code: 'R1', name: 'Register 1' }];
  if (p === '/api/lookups/cashiers' && process.env.UI_AUDIT_CASH_OFFICE_FLOW)
    return [{ code: 'C1', name: 'Cashier 1' }];
  if (p === '/api/cash-controls/position' && process.env.UI_AUDIT_CASH_OFFICE_FLOW) {
    const expected = (selectedSource?.transactions || []).reduce((sum, transaction) => {
      const cashTenders = (transaction.tenders || []).filter(
        (entry) => String(entry.tender_type || entry.type).toLowerCase() === 'cash'
      );
      return sum + cashTenders.reduce((subtotal, entry) => subtotal + Number(entry.amount || 0), 0);
    }, 0);
    const accounted = cashDeclarationSubmission
      ? Number(cashDeclarationSubmission.declared_cash || 0) +
        Number(cashDeclarationSubmission.paid_out || 0) +
        Number(cashDeclarationSubmission.safe_drop || 0)
      : 0;
    const toBank = cashDeclarationSubmission
      ? Number(cashDeclarationSubmission.declared_cash || 0) +
        Number(cashDeclarationSubmission.safe_drop || 0)
      : 0;
    const banked = cashDepositSubmission ? Number(cashDepositSubmission.deposited_amount || 0) : 0;
    return {
      currency: demoCurrency,
      declarations: cashDeclarationSubmission ? 1 : 0,
      expected_amount: expected.toFixed(2),
      accounted_amount: accounted.toFixed(2),
      variance_amount: cashDeclarationSubmission ? (expected - accounted).toFixed(2) : null,
      to_bank_amount: toBank.toFixed(2),
      banked_amount: banked.toFixed(2),
      left_to_bank_amount: (toBank - banked).toFixed(2),
    };
  }
  if (p === '/api/cash-controls')
    return cashDeclarationSubmission
      ? (() => {
          const expected = (selectedSource?.transactions || []).reduce((sum, transaction) => {
            const tenders = transaction.tenders || [];
            const matched = tenders.filter(
              (entry) => (entry.tender_type || entry.type) === cashDeclarationSubmission.tender_type
            );
            return (
              sum + matched.reduce((subtotal, entry) => subtotal + Number(entry.amount || 0), 0)
            );
          }, 0);
          const accounted =
            Number(cashDeclarationSubmission.declared_cash || 0) +
            Number(cashDeclarationSubmission.paid_out || 0) +
            Number(cashDeclarationSubmission.safe_drop || 0);
          const variance = expected - accounted;
          return [
            {
              id: 'ui-audit-cash-control',
              currency: demoCurrency,
              store_id: cashDeclarationSubmission.store_id,
              business_date: cashDeclarationSubmission.business_date,
              register_id: cashDeclarationSubmission.register_id,
              cashier_id: cashDeclarationSubmission.cashier_id,
              tender_type: cashDeclarationSubmission.tender_type,
              declared_cash: cashDeclarationSubmission.declared_cash,
              paid_out: cashDeclarationSubmission.paid_out,
              safe_drop: cashDeclarationSubmission.safe_drop,
              expected_amount: expected.toFixed(2),
              variance_amount: variance.toFixed(2),
              status: variance === 0 ? 'Balanced' : 'Over/Short',
            },
          ];
        })()
      : [];
  if (p === '/api/cash-controls/deposits')
    return cashDepositSubmission
      ? (() => {
          const expected =
            Number(cashDeclarationSubmission?.declared_cash || 0) +
            Number(cashDeclarationSubmission?.safe_drop || 0);
          const variance = expected - Number(cashDepositSubmission.deposited_amount || 0);
          return [
            {
              id: 'ui-audit-cash-deposit',
              currency: demoCurrency,
              store_id: cashDepositSubmission.store_id,
              business_date: cashDepositSubmission.business_date,
              deposit_reference: cashDepositSubmission.deposit_reference,
              bank_account: cashDepositSubmission.bank_account,
              deposited_amount: cashDepositSubmission.deposited_amount,
              expected_amount: expected.toFixed(2),
              variance_amount: variance.toFixed(2),
              status: variance === 0 ? 'Balanced' : 'Over/Short',
            },
          ];
        })()
      : [];
  if (p === '/api/command-center' && process.env.UI_AUDIT_COMMAND_CENTER_DATE) {
    const selectedDate = new URL(url).searchParams.get('business_date');
    if (!selectedDate) return [];
    const data = structuredClone(dashboardOverview);
    data.close.business_date = selectedDate;
    data.balancing.business_date = selectedDate;
    data.store_days.business_date = selectedDate;
    data.work.queue = data.work.queue.map((row) => ({ ...row, business_date: selectedDate }));
    data.work.mine = data.work.mine.map((row) => ({ ...row, business_date: selectedDate }));
    return data;
  }
  if (p === '/api/command-center' && process.env.UI_AUDIT_COMMAND_CENTER) return dashboardOverview;
  if (p === '/api/me') {
    return {
      user: activeUiAuditUser,
      name: 'UI Audit',
      role: activeUiAuditRole,
      real_role: activeUiAuditRole,
      role_label: ROLE_LABELS[activeUiAuditRole] || activeUiAuditRole,
      screens: registryForRole(activeUiAuditRole),
    };
  }
  if (p === '/api/me/preferences') return {};
  if (p.includes('/api/me/saved-views/')) return { views: [] };
  if (p === '/api/action-center/facets')
    return {
      status: caseSlaAudit
        ? [
            { value: 'In Review', count: 1 },
            { value: 'Open', count: 1 },
          ]
        : process.env.UI_AUDIT_BULK || process.env.UI_AUDIT_SAMPLE_CASE
          ? [{ value: 'Open', count: 1 }]
          : [],
      priority: process.env.UI_AUDIT_SAMPLE_CASE ? [{ value: 'High', count: 1 }] : [],
      case_type: process.env.UI_AUDIT_SAMPLE_CASE ? [{ value: displayCaseType, count: 1 }] : [],
      store: process.env.UI_AUDIT_SAMPLE_CASE ? [{ value: demoStoreId, count: 1 }] : [],
    };
  if (p === '/api/action-center/summary')
    return process.env.UI_AUDIT_BULK ||
      process.env.UI_AUDIT_SAMPLE_CASE ||
      caseSlaAudit ||
      snoozeLifecycle
      ? {
          needs_decision: selectedActivity?.investigation_status === 'Ready for Decision' ? 1 : 0,
          sla_breached: caseSlaAudit ? 1 : 0,
          at_risk: caseSlaAudit ? 1 : 0,
          unassigned: reassignmentFlow || managerAssignmentSubmission ? 0 : 1,
          mine: 0,
          snoozed: snoozeLifecycleState === 'snoozed' ? 1 : 0,
          open_total: caseSlaAudit ? 2 : 1,
          open_exposure: demoExceptionExposure,
          amounts_by_currency: [
            {
              currency: demoCurrency,
              amount: demoExceptionAmount,
              exposure: demoExceptionExposure,
            },
          ],
          currency: demoCurrency,
          stale_amount_cases: 0,
          stores_affected: caseSlaAudit ? 2 : 1,
          closed: 0,
          straight_through_rate: null,
          by_day: [],
        }
      : {
          needs_decision: 0,
          sla_breached: 0,
          at_risk: 0,
          unassigned: 0,
          mine: 0,
          snoozed: 0,
          open_total: 0,
          open_exposure: null,
          amounts_by_currency: [],
          currency: null,
          stale_amount_cases: 0,
          stores_affected: 0,
          closed: 0,
          straight_through_rate: null,
          by_day: [],
        };
  if (p === '/api/action-center/cases') {
    if (snoozeLifecycle) {
      const showSnoozed = requestUrl.searchParams.get('snoozed') === 'only';
      const visible =
        (showSnoozed && snoozeLifecycleState === 'snoozed') ||
        (!showSnoozed && snoozeLifecycleState === 'open');
      return {
        ...page,
        total: visible ? 1 : 0,
        items: visible
          ? [
              {
                id: snoozeCaseId,
                case_number: snoozeCaseNumber,
                case_type: 'Tender mismatch',
                store_id: 'STORE-014',
                currency: 'USD',
                amount_needs_review: false,
                business_date: '2026-12-07',
                status: 'Open',
                priority: 'Normal',
                amount: '18.00',
                exposure: '18.00',
                evidence: 2,
                investigation_status: 'In Progress',
                assigned_to: null,
                sla_due_at: null,
                sla_state: 'none',
                snoozed_until: snoozeLifecycleState === 'snoozed' ? '2026-12-09T12:00:00Z' : null,
                age_hours: 2,
              },
            ]
          : [],
      };
    }
    if (caseSlaAudit)
      return {
        ...page,
        total: 2,
        items: [
          {
            id: 'case-sla-overdue',
            case_number: 'DEMO-SLA-OVERDUE',
            case_type: 'TENDER_MISMATCH',
            store_id: 'STORE-SLA-01',
            currency: 'USD',
            amount_needs_review: false,
            business_date: '2026-12-01',
            status: 'In Review',
            priority: 'High',
            amount: '80.00',
            exposure: '80.00',
            evidence: 100,
            investigation_status: 'Ready for Decision',
            assigned_to: 'auditor.one',
            sla_due_at: '2026-12-02T10:00:00Z',
            sla_state: 'breached',
            snoozed_until: null,
            age_hours: 120,
          },
          {
            id: 'case-sla-at-risk',
            case_number: 'DEMO-SLA-AT-RISK',
            case_type: 'SKU_NOT_FOUND',
            store_id: 'STORE-SLA-02',
            currency: 'USD',
            amount_needs_review: false,
            business_date: '2026-12-01',
            status: 'Open',
            priority: 'Normal',
            amount: '24.00',
            exposure: '24.00',
            evidence: 50,
            investigation_status: 'In Progress',
            assigned_to: 'auditor.two',
            sla_due_at: '2026-12-08T10:00:00Z',
            sla_state: 'at_risk',
            snoozed_until: null,
            age_hours: 20,
          },
        ],
      };
    if (process.env.UI_AUDIT_BULK)
      return {
        ...page,
        total: 1,
        items: [
          {
            id: demoCaseId,
            case_number: bulkCaseNumber,
            case_type: displayCaseType,
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            business_date: '2026-10-01',
            status: 'Open',
            priority: 'Normal',
            amount: '10',
            exposure: '10',
            evidence: 50,
            investigation_status: 'In Investigation',
            assigned_to:
              managerAssignmentSubmission?.params?.assignee ||
              (reassignmentFlow ? 'alice@example.test' : null),
            sla_due_at: null,
            sla_state: 'none',
            snoozed_until: null,
            age_hours: 1,
          },
        ],
      };
    if (process.env.UI_AUDIT_SAMPLE_CASE)
      return {
        ...page,
        total: 1,
        items: [
          {
            id: demoCaseId,
            case_number: selectedActivity?.case_number || 'DEMO-CASE',
            case_type: demoScenarioCase.case_type,
            store_id: demoStoreId,
            currency: demoCurrency,
            amount_needs_review: false,
            business_date: selectedSource?.business_date || '2026-10-01',
            status: 'Open',
            priority: 'High',
            amount: demoExceptionAmount,
            exposure: demoExceptionExposure,
            evidence: selectedTransaction ? 60 : 0,
            investigation_status: selectedActivity?.investigation_status || 'In Investigation',
            assigned_to: null,
            sla_due_at: null,
            sla_state: 'none',
            snoozed_until: null,
            age_hours: 1,
          },
        ],
      };
    return page;
  }
  if (p === '/api/action-center/assignees') {
    const query = new URL(url).searchParams.get('q') || '';
    if (query.toLowerCase() === 'fail') return { __status: 503, detail: 'Lookup unavailable' };
    return query
      ? {
          items: [
            {
              user_identifier: 'marcus.auditor@example.test',
              display_name: 'Marcus Auditor',
            },
          ],
          total: 1,
        }
      : {
          items: [{ user_identifier: 'alice@example.test', display_name: 'Alice Auditor' }],
          total: 1,
        };
  }
  if (p === '/api/exports/destinations')
    return [
      {
        id: 'ui-audit-gl',
        name: 'Finance system',
        kind: 'file',
        format: 'csv',
        enabled: true,
        config: {},
        target_application: 'generic',
      },
      {
        id: 'ui-audit-reim',
        name: 'Inventory system',
        kind: 'file',
        format: 'json',
        enabled: true,
        config: {},
        target_application: 'generic',
      },
    ];
  if (p === '/api/audit-errors')
    return {
      items: [
        {
          code: 'SKU_NOT_FOUND',
          label: 'Product not found',
          family: 'Transaction Audit',
          description:
            'No matching Product was found in the Product table snapshot applied during this audit. This does not establish whether a Product was valid on the business date.',
          form: 'Transaction Detail',
          tab: 'Item',
          recommended_solution:
            'Check the source product code and Product table, then rerun the audit.',
          known_causes: [
            'Incorrect product code',
            'Product is missing or inactive in the Product table',
          ],
          resolution: null,
          open_count: 1,
          total_count: 1,
          latest_at: '2026-10-01T10:00:00Z',
          open_by_currency: [
            {
              currency: demoCurrency,
              amount: demoExceptionAmount,
              exposure: demoExceptionExposure,
            },
          ],
        },
      ],
      open_total: 1,
      open_types: 1,
      window_days: 90,
    };
  if (p === '/api/demo-scenarios')
    return activityFixture.cases.map((row) => {
      const source = sourceFixture.cases.find((item) => item.case_id === row.case_id);
      const activities = (row.events || []).map((event) => event.activity).filter(Boolean);
      const count = (kind) => activities.filter((activity) => activity.kind === kind).length;
      const review = row.expectation_review || {};
      return {
        case_id: row.case_id,
        case_number: row.case_number,
        scenario: row.scenario,
        exception_type:
          source?.exceptions?.[0]?.type ||
          row.events?.flatMap((event) => event.activity?.exception_types || [])[0] ||
          'Unknown',
        investigation_status: row.investigation_status,
        actual_recommendation_action: row.actual_recommendation_action,
        agent_runs: count('agent_run'),
        specialist_runs: count('specialist_run'),
        evidence_fallback_runs: count('evidence_fallback'),
        result_available: Boolean(row.comparison_source),
        comparison_source: row.comparison_source || null,
        run_diagnostics: row.run_diagnostics,
        expected: row.expected,
        expectation_review: {
          status: review.status || 'not_evaluated',
          unsupported_claims: review.unsupported_claims || [],
          unlabeled_supported_claims: review.unlabeled_supported_claims || [],
          missing_expected: review.missing_expected || [],
          unassessed_expected: review.unassessed_expected || [],
          verdict_mismatches: review.verdict_mismatches || [],
          state_mismatches: review.state_mismatches || [],
        },
      };
    });
  if (/^\/api\/audit-errors\/[^/]+\/cases$/.test(p)) {
    const params = new URL(url).searchParams;
    const status = params.get('status') || 'open';
    const store = params.get('store') || '';
    const caseItem = {
      id: demoCaseId,
      case_number: selectedActivity?.case_number || 'DEMO-CASE',
      status: 'Open',
      store_id: demoStoreId,
      business_date: '2026-10-01',
      amount: demoExceptionAmount,
      currency: demoCurrency,
      priority: 'High',
      errors: 1,
      transaction_ids: demoTransactionId === 'demo-transaction' ? [] : [demoTransactionId],
      transactions_truncated: false,
    };
    const include = (status === 'open' || status === 'all') && (!store || store === demoStoreId);
    return { items: include ? [caseItem] : [], page: 1, page_size: 25, has_more: false };
  }
  if (specialistConflictFlow && p === `/api/cases/${demoCaseId}`)
    return {
      case: {
        id: demoCaseId,
        case_number: 'DEMO-AGENT-CONFLICT-01',
        status: 'In Review',
        case_type: 'Duplicate sales',
        business_date: '2026-10-01',
        store_id: 'STORE-001',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '40.00',
        total_exposure: '40.00',
        investigation_status: specialistConflictResolved ? 'Ready for Decision' : 'Conflict',
        evidence_completeness: specialistConflictResolved ? 100 : 0,
        assigned_to: 'finance.one',
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      required_evidence: specialistConflictResolved
        ? []
        : ['POS journal', 'Payment authorization', 'Settlement status'],
      exceptions: [
        {
          id: 'exception-duplicate-conflict',
          exception_type: 'DUPLICATE_SALES',
          exception_family: 'Duplicate',
          source_system: 'POS',
          detection_rule_id: 'duplicate-source-identity',
          detection_rule_name: 'Repeated POS transaction identity',
          balance_level: 'Store',
          balance_dimension: 'STORE-001',
          exception_amount: '40.00',
          estimated_exposure: '40.00',
          severity: 'High',
          close_impact: 'Yes',
          status: 'Open',
        },
      ],
      findings: [],
      recommendations: [
        {
          id: 'recommendation-duplicate-review',
          disposition_type: 'Manual Review',
          action_class: 'Manual Review',
          expected_workflow: 'Confirm the original and rerun duplicate validation.',
          financial_impact: '40.00',
          confidence: 'Medium',
          status: 'Proposed',
        },
      ],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
  if (/^\/api\/cases\/[^/]+$/.test(p))
    return {
      case: {
        id: demoCaseId,
        case_number: process.env.UI_AUDIT_VERIFY_AGENT_TURN_LIMIT
          ? 'CASE-TURN-LIMIT'
          : selectedActivity?.case_number || 'DEMO-CASE',
        status: isExactDuplicateResolvedDemo || correctedDetailReviewSubmission ? 'Closed' : 'Open',
        case_type: displayCaseType,
        business_date: selectedSource?.business_date || '2026-10-01',
        store_id: demoStoreId,
        currency: demoCurrency,
        amount_needs_review: false,
        total_exception_amount: demoExceptionAmount,
        total_exposure: demoExceptionExposure,
        investigation_status: correctedDetailReviewSubmission
          ? 'Resolved'
          : process.env.UI_AUDIT_VERIFY_AGENT_GATE
            ? 'Awaiting Evidence'
            : selectedActivity?.investigation_status || 'Awaiting Evidence',
        evidence_completeness: demoEvidenceCompleteness(),
        assigned_to: null,
        priority: returnWithoutLocatedSale || returnReferenceRequired ? 'Medium' : 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: selectedActivity?.events?.[0]?.created_at || '2026-12-01T13:25:52Z',
      },
      required_evidence: demoRequiredEvidence(),
      exceptions: [
        {
          id: 'demo-exception',
          exception_type: selectedExceptionType,
          exception_family: selectedException?.family || selectedExceptionType.split('_')[0],
          source_system:
            selectedException?.source_system ||
            selectedTransaction?.source_system ||
            selectedTransaction?.source ||
            'POS',
          detection_rule_id: selectedException?.rule_id || `DEMO-${selectedExceptionType}`,
          detection_rule_name: selectedException?.rule_name || selectedExceptionType,
          balance_level: selectedException?.balance_level || 'Store',
          balance_dimension: selectedException?.balance_dimension || demoStoreId,
          exception_amount: demoExceptionAmount,
          estimated_exposure: demoExceptionExposure,
          severity: selectedException?.severity || 'High',
          close_impact: selectedException?.close_impact || 'Yes',
          status: isExactDuplicateResolvedDemo
            ? 'Resolved'
            : correctedDetailReviewSubmission
              ? 'Resolved'
              : 'Open',
        },
      ],
      findings: demoFindings,
      recommendations: [
        {
          id: 'demo-recommendation',
          investigation_id: latestDemoInvestigationId,
          disposition_type: demoDispositionByAction[demoRecommendationAction] || 'Escalation',
          action_class: demoRecommendationAction,
          expected_workflow: demoExpectedWorkflow,
          financial_impact: demoExceptionExposure,
          confidence:
            selectedActivity?.actual_recommendation_action === 'Manual Review' ? 'Medium' : 'Low',
          status: manualReviewStatus,
        },
      ],
      decisions: decisionSubmission
        ? [
            {
              id: 'ui-audit-decision',
              decision: decisionSubmission.decision,
              decision_type: decisionSubmission.decision_type,
              actor: process.env.UI_AUDIT_USER || 'finance.reviewer@example.test',
              authority_check: 'Passed',
              override_reason: decisionSubmission.rationale,
              created_at: '2026-12-04T10:30:00Z',
            },
          ]
        : [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
  if (/^\/api\/cases\/[^/]+\/evidence$/.test(p)) {
    const requiredEvidence = new Set(demoRequiredEvidence());
    const catalogEvidenceId =
      selectedSource?.catalog_snapshots?.find((snapshot) => snapshot.event_id)?.event_id ?? null;
    const availableEvidence = [
      {
        id: 'demo-transaction-evidence',
        evidence_type: 'Transaction detail',
        status: selectedTransaction ? 'Complete' : 'Unavailable',
        source_system: selectedTransaction?.source || 'Unavailable',
        retrieved_at: selectedTransaction?.received_at || '2026-12-01T13:30:00Z',
        source_record_ids: selectedTransaction ? [selectedTransaction.source_record_id] : [],
        source_details: [],
      },
      {
        id: 'demo-source-evidence',
        evidence_type: 'Source record',
        status: demoFallbackSourceRecordIds.length > 0 ? 'Complete' : 'Unavailable',
        source_system:
          selectedTransaction?.source ||
          (demoFallbackSourceRecordIds.length > 0 ? 'POS' : 'Unavailable'),
        retrieved_at: selectedTransaction?.received_at || '2026-12-01T13:30:00Z',
        source_record_ids: demoFallbackSourceRecordIds,
        source_details: [],
        findings: demoEvidenceFindings.filter((finding) =>
          finding.cited_ids.some((id) => demoFallbackSourceRecordIds.includes(id))
        ),
      },
      ...(selectedExceptionType === 'TENDER_MISSING'
        ? [
            {
              id: 'demo-pos-journal-evidence',
              evidence_type: 'POS journal',
              status: selectedSource?.transactions?.length ? 'Complete' : 'Unavailable',
              source_system: selectedSource?.transactions?.length ? 'POS' : 'Unavailable',
              retrieved_at: selectedTransaction?.received_at || '2026-10-01T10:00:00Z',
              source_record_ids: selectedSource?.transactions?.length
                ? selectedSource.transactions.map((transaction) => transaction.source_record_id)
                : [],
              source_details: [],
              reason: selectedSource?.transactions?.length
                ? 'The receipt is available; it contains no tender rows.'
                : 'No POS receipt or journal record is available for this transaction.',
            },
            {
              id: 'demo-tender-payment-evidence',
              evidence_type: 'Tender/payment evidence',
              status: 'Unavailable',
              source_system: 'Unavailable',
              retrieved_at: selectedTransaction?.received_at || '2026-10-01T10:00:00Z',
              source_record_ids: [],
              source_details: [],
              reason: 'No tender rows or independent payment record were returned for this sale.',
              next_action:
                'Await the matching payment record from source synchronization, then revalidate the transaction.',
            },
          ]
        : []),
      ...(selectedExceptionType === 'TENDER_NOT_FOUND'
        ? [
            {
              id: 'demo-tender-reference-evidence',
              evidence_type: 'Tender reference lookup',
              status: tenderReferenceUpdatedAfterDetection ? 'Complete' : 'Unavailable',
              source_system: tenderReferenceUpdatedAfterDetection
                ? 'Foundation Data'
                : 'Unavailable',
              retrieved_at:
                selectedTenderReference?.updated_at ||
                selectedTransaction?.received_at ||
                '2026-10-02T10:00:00Z',
              source_record_ids: [
                'tender-reference-0',
                `tender-row-${selectedTenderCode}`,
                selectedTransaction?.transaction_id,
                selectedTransaction?.source_record_id,
              ].filter(Boolean),
              source_details: [],
              findings: demoEvidenceFindings.filter(
                (finding) =>
                  tenderReferenceUpdatedAfterDetection &&
                  finding.cause === 'Tender reference updated after case detection'
              ),
            },
          ]
        : []),
      ...(selectedExceptionType === 'SKU_NOT_FOUND'
        ? [
            ...(process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1'
              ? [
                  {
                    id: 'ui-audit-receipt-line-evidence',
                    evidence_type: 'Receipt line detail',
                    status: 'Complete',
                    source_system: 'POS receipt',
                    retrieved_at: selectedTransaction?.received_at || '2026-10-01T10:00:00Z',
                    source_record_ids: ['POS-RECEIPT-LINE-17'].filter(Boolean),
                    source_details: [
                      {
                        source_record_id: 'POS-RECEIPT-LINE-17',
                        transaction_id: selectedTransaction?.transaction_id,
                        source_type: 'POS receipt',
                      },
                    ],
                    findings: demoEvidenceFindings.filter(
                      (finding) =>
                        finding.cause ===
                        'Receipt identifies SKU-REPLACEMENT-17 as the sold Product'
                    ),
                  },
                ]
              : []),
            {
              id: 'demo-item-master-evidence',
              evidence_type: 'Product table lookup',
              status: catalogEvidenceId ? 'Complete' : 'Unavailable',
              source_system: catalogEvidenceId ? 'Product table' : 'Unavailable',
              retrieved_at: '2026-12-01T20:17:10Z',
              source_record_ids: catalogEvidenceId ? [catalogEvidenceId] : [],
              source_details: [],
              findings: demoEvidenceFindings.filter(
                (finding) => catalogEvidenceId && finding.cited_ids.includes(catalogEvidenceId)
              ),
            },
          ]
        : []),
      ...(process.env.UI_AUDIT_POS_SUPPRESSED_EVIDENCE && selectedExceptionType === 'SKU_NOT_FOUND'
        ? [
            {
              id: 'ui-audit-recovered-pos-code',
              evidence_type: 'Recovered POS Product code',
              status: 'Partial',
              source_system: 'POS',
              retrieved_at: '2026-12-05T10:15:00Z',
              source_record_ids: demoFallbackSourceRecordIds.slice(0, 1),
              reason: 'The linked source record confirms the Product code was suppressed.',
              next_action:
                'Request a POS status or mapping correction, then refresh the source record and revalidate.',
            },
          ]
        : []),
      ...(selectedExceptionType === 'DUPLICATE_SALES'
        ? [
            {
              id: 'demo-pos-journal-evidence',
              evidence_type: 'POS journal',
              status:
                specialistConflictFlow || selectedSource?.transactions?.length
                  ? 'Complete'
                  : 'Unavailable',
              source_system:
                specialistConflictFlow || selectedSource?.transactions?.length
                  ? 'POS'
                  : 'Unavailable',
              retrieved_at: '2026-12-01T20:17:10Z',
              source_record_ids: specialistConflictFlow
                ? ['POS-ORIGINAL-4', 'POS-COPY-9']
                : (selectedSource?.transactions || []).map(
                    (transaction) => transaction.source_record_id
                  ),
              source_details: [],
            },
            {
              id: 'demo-payment-authorization-evidence',
              evidence_type: 'Payment authorization',
              status: 'Unavailable',
              source_system: 'Unavailable',
              retrieved_at: '2026-12-01T20:17:10Z',
              source_record_ids: [],
              source_details: [],
            },
            {
              id: 'demo-settlement-status-evidence',
              evidence_type: 'Settlement status',
              status: 'Unavailable',
              source_system: 'Unavailable',
              retrieved_at: '2026-12-01T20:17:10Z',
              source_record_ids: [],
              source_details: [],
            },
          ]
        : []),
    ];
    const baseEvidence = evidenceSnapshotsFor([...requiredEvidence], availableEvidence);
    const seenEvidenceTypes = new Set(baseEvidence.map((item) => item.evidence_type));
    const missingEvidence = (demoAgentRun?.missing_evidence || [])
      .filter((requirement) => !seenEvidenceTypes.has(requirement))
      .map((requirement, index) => ({
        id: `demo-evidence-gap-${index + 1}`,
        evidence_type: requirement,
        status: 'Unavailable',
        source_system: 'Unavailable',
        retrieved_at: '2026-12-01T20:17:10Z',
        source_record_ids: [],
        source_details: [],
      }));
    const correctedDetailEvidence = correctedDetailReviewSubmission
      ? [
          {
            id: 'ui-audit-corrected-detail-recheck',
            evidence_type: 'Corrected detail recheck',
            status: 'Complete',
            source_system: 'Sales Audit',
            retrieved_at: '2026-12-06T10:00:00Z',
            source_record_ids: [selectedTransaction?.source_record_id].filter(Boolean),
            reviewer_rationale: correctedDetailReviewSubmission.rationale,
            reason: correctedDetailReviewSubmission.rationale,
            recheck_summary: {
              all_linked_transactions_passed: true,
              transactions_checked: selectedTransaction ? 1 : 0,
              error_code: selectedExceptionType,
              product_codes_checked: [
                correctionSubmission?.proposed_values?.item ||
                  selectedTransaction?.lines?.[0]?.item_code,
              ].filter(Boolean),
              store_day_audit_version: currentDemoAuditVersion(),
            },
          },
        ]
      : [];
    // The case page keeps the first snapshot per evidence type, matching the API's newest-first
    // ordering. Put the just-created Finance recheck ahead of older requirement placeholders.
    return [...correctedDetailEvidence, ...baseEvidence, ...missingEvidence];
  }
  if (/^\/api\/cases\/[^/]+\/reconciliation$/.test(p))
    return {
      case_id: demoCaseId,
      linked: true,
      message: 'Records recorded by the reconciliation run that created this case.',
      sources: specialistConflictFlow
        ? ['POS']
        : [
            ...new Set(
              (selectedSource?.transactions || []).map((transaction) => transaction.source)
            ),
          ],
      has_more: false,
      next_cursor: null,
      records: specialistConflictFlow
        ? [
            {
              transaction_id: 'TXN-DUP-ORIGINAL-4',
              source_system: 'POS',
              source_record_id: 'POS-ORIGINAL-4',
              source_record_key: 'POS-ORIGINAL-4',
              source_store_id: 'STORE-001',
              register_id: 'REG-01',
              cashier_id: 'CASHIER-14',
              source_register_id: 'REG-01',
              source_cashier_id: 'CASHIER-14',
              transaction_type: 'Sale',
              business_date: '2026-10-01',
              event_timestamp: '2026-10-01T09:42:00Z',
              amount: '40.00',
              currency: 'USD',
              payment_reference: null,
              settlement_reference: null,
              settlement_date: '',
              reconciliation_status: 'Exception',
              source_lineage: 'POS',
              lines: [
                {
                  line_no: 1,
                  item_code: 'PRODUCT-COFFEE-04',
                  description: 'Espresso machine',
                  quantity: '1',
                  unit_price: '40.00',
                  gross_amount: '40.00',
                  tax_amount: '0.00',
                },
              ],
              tenders: [{ tender_type: 'Card', amount: '40.00', reference: null }],
            },
            {
              transaction_id: 'TXN-DUP-COPY-9',
              source_system: 'POS',
              source_record_id: 'POS-COPY-9',
              source_record_key: 'POS-COPY-9',
              source_store_id: 'STORE-001',
              register_id: 'REG-01',
              cashier_id: 'CASHIER-14',
              source_register_id: 'REG-01',
              source_cashier_id: 'CASHIER-14',
              transaction_type: 'Sale',
              business_date: '2026-10-01',
              event_timestamp: '2026-10-01T09:42:03Z',
              amount: '40.00',
              currency: 'USD',
              payment_reference: null,
              settlement_reference: null,
              settlement_date: '',
              reconciliation_status: 'Exception',
              source_lineage: 'POS',
              lines: [
                {
                  line_no: 1,
                  item_code: 'PRODUCT-MUG-20',
                  description: 'Ceramic mugs',
                  quantity: '2',
                  unit_price: '20.00',
                  gross_amount: '40.00',
                  tax_amount: '0.00',
                },
              ],
              tenders: [{ tender_type: 'Card', amount: '40.00', reference: null }],
            },
          ]
        : (selectedSource?.transactions || []).map((transaction) => ({
            transaction_id: transaction.transaction_id,
            source_system: transaction.source,
            source_record_id: transaction.source_record_id,
            source_record_key: transaction.source_record_id,
            source_store_id:
              transaction.source_payload?.store_id ||
              transaction.source_payload?.store_code ||
              null,
            register_id: transaction.register_id || null,
            cashier_id: transaction.cashier_id || null,
            source_register_id:
              transaction.source_payload?.register_id ||
              transaction.source_payload?.registerId ||
              transaction.source_payload?.terminal_id ||
              transaction.source_payload?.terminalId ||
              null,
            source_cashier_id:
              transaction.source_payload?.cashier_id ||
              transaction.source_payload?.cashierId ||
              transaction.source_payload?.operator_id ||
              transaction.source_payload?.operatorId ||
              null,
            transaction_type: transaction.type,
            business_date: selectedSource.business_date,
            event_timestamp: transaction.event_time || transaction.received_at,
            processing_timestamp: transaction.received_at,
            amount: transaction.amount,
            currency: transaction.currency,
            payment_reference: transaction.payment_reference,
            original_reference: transaction.original_reference,
            settlement_reference: transaction.settlement_reference || null,
            settlement_date:
              transaction.source_payload?.next_cycle_settlement_at?.slice(0, 10) ||
              transaction.settlement_date ||
              '',
            reconciliation_status:
              transaction.reconciliation_status ||
              (productAuditRefreshed ? 'Matched' : 'Exception'),
            source_lineage: sourceLineageFor(transaction),
            lines: transaction.lines || [],
            tenders: (transaction.tenders || []).map((tender) => ({
              tender_type: tender.type,
              amount: tender.amount,
              reference: tender.reference,
            })),
          })),
    };
  if (/^\/api\/cases\/[^/]+\/related$/.test(p))
    return {
      linked: specialistConflictFlow || (selectedSource?.transactions?.length || 0) > 0,
      items: [],
      has_more: false,
    };
  if (specialistConflictFlow && p === `/api/cases/${demoCaseId}/evidence-conflicts`)
    return [
      {
        id: demoSpecialistConflictId,
        investigation_id: 'investigation-duplicate-conflict',
        requirement: 'POS journal',
        conflict_type: 'agent_source',
        cause: 'POS retransmission',
        left_evidence: {
          producer: 'duplicate_identity',
          verdict: 'supported',
          observation: 'The source identity matches the duplicate sale.',
          cited_ids: ['POS-COPY-9'],
        },
        right_evidence: {
          producer: 'pos_oms_integrity',
          verdict: 'contradicted',
          observation: 'The original and copy IDs identify separate sales.',
          cited_ids: ['POS-ORIGINAL-4'],
        },
        status: specialistConflictResolved ? 'Resolved' : 'Open',
        selected_side: specialistConflictResolution?.side || null,
        resolution_reason: specialistConflictResolution?.rationale || null,
        resolved_by: specialistConflictResolved ? 'manager.one' : null,
        resolved_at: specialistConflictResolved ? '2026-10-01T10:03:00Z' : null,
        created_at: '2026-10-01T10:02:00Z',
      },
    ];
  if (/^\/api\/cases\/[^/]+\/timeline$/.test(p))
    return reassignmentFlow && assignmentRequest
      ? [
          {
            id: 'sa039-assignment-event',
            seq: 2,
            event_type: 'CASE_UPDATED',
            actor: activeUiAuditUser,
            description: `Assign case ${bulkCaseNumber}`,
            action_detail: {
              kind: 'assignment_change',
              previous_owner: 'alice@example.test',
              new_owner: assignmentRequest.params?.assignee ?? null,
            },
            created_at: '2026-12-12T10:00:00Z',
          },
        ]
      : specialistConflictFlow
        ? [
            {
              id: 'duplicate-routing-plan',
              seq: 100,
              event_type: 'SPECIALIST_ROUTING_PLAN',
              actor: 'specialist-orchestrator',
              description: 'Duplicate specialists selected',
              created_at: '2026-10-01T10:00:00Z',
              specialist_activity: {
                kind: 'routing_plan',
                selected: [
                  {
                    specialist: 'duplicate_identity',
                    exception_types: ['DUPLICATE_SALES'],
                    status: 'Completed',
                  },
                  {
                    specialist: 'pos_oms_integrity',
                    exception_types: ['DUPLICATE_SALES'],
                    status: 'Completed',
                  },
                ],
                deferred_exception_types: [],
                deferred_specialist_reviews: [],
              },
            },
            ...[
              {
                id: 'duplicate-review-copy',
                seq: 110,
                specialist: 'duplicate_identity',
                verdict: 'supported',
                evidence_id: 'POS-COPY-9',
                reasoning: 'The source identity matches, but the item fingerprints differ.',
              },
              {
                id: 'duplicate-review-original',
                seq: 111,
                specialist: 'pos_oms_integrity',
                verdict: 'contradicted',
                evidence_id: 'POS-ORIGINAL-4',
                reasoning:
                  'The source records have different identifiers and represent separate sales.',
              },
            ].map((review) => ({
              id: review.id,
              seq: review.seq,
              event_type: 'SPECIALIST_AGENT_RUN',
              actor: `specialist:${review.specialist}`,
              description: 'Specialist review completed',
              created_at: '2026-10-01T10:01:00Z',
              specialist_activity: {
                kind: 'specialist_run',
                specialist: review.specialist,
                exception_types: ['DUPLICATE_SALES'],
                status: 'Completed',
                summary: `${review.specialist} reviewed the candidate pair.`,
                hypotheses: [
                  {
                    cause: 'POS retransmission',
                    verdict: review.verdict,
                    reasoning: review.reasoning,
                    cited_ids: [review.evidence_id],
                  },
                ],
                contradictions: [],
                missing_evidence: [],
              },
            })),
          ]
        : isExactDuplicateResolvedDemo
          ? [
              {
                id: 'demo-duplicate-exclusion-event',
                seq: 2,
                event_type: 'DUPLICATE_SALE_EXCLUDED',
                actor: 'store-day-agent',
                description: `Synthetic demo: exact copy of transaction ${selectedSource.transactions[1].transaction_id} excluded from totals after a fingerprint match; case closed`,
                action_detail: {
                  kind: 'duplicate_exclusion',
                  excluded_transaction_id: selectedSource.transactions[0].transaction_id,
                  retained_transaction_id: selectedSource.transactions[1].transaction_id,
                  match_basis: [
                    'transaction type',
                    'balanced transaction detail',
                    'customer identity',
                    'currency and amount',
                    'tender type and cashier',
                    'item codes, quantities, prices, overrides, and tax detail',
                    'discount type, code, scope, and amount',
                    'tax code, rate, taxable amount, and tax amount',
                    'tender lines',
                  ],
                },
                created_at: '2026-10-01T10:02:00Z',
              },
            ]
          : investigationRunRecorded
            ? demoRerunTimeline()
            : [...demoTimeline].sort((left, right) => right.seq - left.seq);
  if (/^\/api\/cases\/[^/]+\/evidence$/.test(p)) return [];
  if (/^\/api\/cases\/[^/]+\/collaboration$/.test(p)) {
    if (process.env.UI_AUDIT_NO_REQUEST_EVIDENCE) {
      return {
        notes: [],
        evidence_requests: [
          {
            id: 'legacy-evidence-follow-up',
            requirement: 'Legacy evidence follow-up record',
            requested_from: 'Store operations',
            status: 'Open',
            created_at: '2026-12-01T13:30:00Z',
          },
        ],
      };
    }
    if (caseNoteSubmission) {
      return {
        notes: [
          {
            id: 'ui-audit-case-note',
            author: activeUiAuditUser,
            body: caseNoteSubmission.body,
            created_at: '2026-12-06T10:00:00Z',
          },
        ],
        evidence_requests: [],
      };
    }
    return { notes: [], evidence_requests: [] };
  }
  if (p === '/api/workflows' || p === '/api/validations' || p === '/api/policy-evaluations')
    return [];
  if (p === '/api/agent/eligible')
    return process.env.UI_AUDIT_AGENT_PROPOSALS === '1' &&
      agentProposalApprovalSubmission?.action !== 'approve'
      ? {
          count: 1,
          truncated: false,
          cases: [
            {
              case_id: selectedActivity?.case_id || demoCaseId,
              case_number: selectedActivity?.case_number || 'DEMO-AGENT-APPROVAL',
              case_type: selectedExceptionType || 'Tender out of balance',
              amount: String(selectedActivity?.amount || demoExceptionAmount),
              currency: demoCurrency,
              disposition: 'Timing',
              confidence: 'High',
              finding: agentProposalFinding,
              evidence_ids: agentProposalEvidenceIds,
            },
          ],
        }
      : { count: 0, truncated: false, cases: [] };
  if (p.startsWith('/api/vouchers/transactions/')) return { items: [], truncated: false };
  if (p === '/api/batch/status')
    return multiStoreImportFlow
      ? { freshness: 'never', data_as_of: null, last_failed: false }
      : { status: 'idle', running: false };
  if (failedBatchRetryFlow && p === '/api/batch/runs/history')
    return {
      items: [batchRetryRun, failedBatchRun].filter(Boolean),
      page: 1,
      page_size: 50,
      has_more: false,
    };
  if (failedBatchRetryFlow && p === `/api/batch/runs/${failedBatchRun.id}`) return failedBatchRun;
  if (failedBatchRetryFlow && p === '/api/batch/runs/ui-audit-retry-run')
    return batchRetryRun ?? failedBatchRun;
  if (p === '/api/ach/adjustments') return { items: [], has_more: false };
  if (p === '/api/ach/transfer-configuration') return { enabled: false, revision: 0, banks: [] };
  if (p === '/api/ach/settlement-summary') return { settlement_date: '2026-12-02', items: [] };
  if (p === '/api/ach/transfer-readiness')
    return {
      settlement_date: '2026-12-02',
      transfer_file_created: false,
      file_blockers: [],
      items: [],
    };
  if (p === '/api/audit/page' && process.env.UI_AUDIT_VERIFY_AUDIT_TRAIL) {
    const query = new URL(url).searchParams;
    const resolved = {
      id: 'audit-event-202',
      seq: 202,
      created_at: '2026-12-06T10:15:00Z',
      event_type: 'CASE_RESOLVED',
      actor: 'finance.reviewer@example.test',
      object_type: 'Case',
      object_id: demoCaseId,
      case_id: demoCaseId,
      description: 'Finance closed Product case after corrected detail passed recheck',
      hash: 'a'.repeat(64),
      prev_hash: 'b'.repeat(64),
    };
    const created = {
      id: 'audit-event-201',
      seq: 201,
      created_at: '2026-12-06T09:00:00Z',
      event_type: 'CASE_CREATED',
      actor: 'sales.auditor@example.test',
      object_type: 'Case',
      object_id: demoCaseId,
      case_id: demoCaseId,
      description: 'Product-not-found case created from POS transaction',
      hash: 'c'.repeat(64),
      prev_hash: 'd'.repeat(64),
    };
    const filtered = query.get('event_type') === 'CASE_CREATED' ? [created] : [resolved, created];
    const selected = query.get('page') === '2' ? [created] : [filtered[0]];
    return {
      items: selected,
      total: query.get('event_type') ? 1 : 2,
      pages: query.get('event_type') ? 1 : 2,
      event_types: ['CASE_CREATED', 'CASE_RESOLVED'],
    };
  }
  if (p === '/api/audit/page') return { ...page, event_types: [] };
  if (p === '/api/audit/verify' && process.env.UI_AUDIT_VERIFY_AUDIT_TRAIL)
    return {
      checked: 2,
      intact: true,
      broken_events: 0,
      first_broken_seq: null,
      head_hash: 'a'.repeat(64),
      head_seq: 202,
    };
  if (p === '/api/audit/verify')
    return {
      checked: 0,
      intact: true,
      broken_events: 0,
      first_broken_seq: null,
      head_hash: '',
      head_seq: 0,
    };
  if (p === '/api/cash-controls/over-short')
    return process.env.UI_AUDIT_CASH_OFFICE_FLOW
      ? {
          has_more: false,
          page: 1,
          page_size: 50,
          rows: [
            {
              store_id: 'USD-STORE',
              currency: 'USD',
              declarations: 1,
              out_of_balance: 1,
              short: '12.00',
              over: '0.00',
              net_short: '12.00',
            },
            {
              store_id: 'EUR-STORE',
              currency: 'EUR',
              declarations: 1,
              out_of_balance: 1,
              short: '0.00',
              over: '7.50',
              net_short: '-7.50',
            },
            {
              store_id: 'MIXED-STORE',
              currency: null,
              declarations: 2,
              out_of_balance: 2,
              short: null,
              over: null,
              net_short: null,
            },
          ],
          totals: {
            declarations: 4,
            by_currency: [
              { currency: null, declarations: 2, short: null, over: null },
              { currency: 'EUR', declarations: 1, short: '0.00', over: '7.50' },
              { currency: 'USD', declarations: 1, short: '12.00', over: '0.00' },
            ],
          },
        }
      : {
          has_more: false,
          page: 1,
          page_size: 50,
          rows: [],
          totals: { declarations: 0, by_currency: [] },
        };
  if (p === '/api/transaction-adjustments')
    return { ...page, status_counts: { Proposed: 0, Approved: 0, Rejected: 0 } };
  if (p === '/api/register-events/detail-corrections')
    return { ...page, status_counts: { Proposed: 0, Approved: 0, Rejected: 0 } };
  if (p === '/api/transaction-adjustments/transactions/facets')
    return { tenders: [], transaction_types: [], stores: [], sources: [], currencies: [] };
  if (
    p === '/api/transaction-adjustments/items/search' &&
    (process.env.UI_AUDIT_PRODUCT_CORRECTION_FLOW || process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE)
  )
    return {
      items: [{ code: 'SKU-REPLACEMENT-17', name: 'Confirmed Product', active: true }],
    };
  if (
    tenderAmountCorrectionFlow &&
    selectedTransaction &&
    p === `/api/transaction-adjustments/transactions/${selectedTransaction.transaction_id}`
  )
    return {
      id: selectedTransaction.transaction_id,
      business_date: selectedSource.business_date,
      transaction_type: selectedTransaction.type,
      signed_amount: selectedTransaction.amount,
      currency: selectedTransaction.currency,
      store_id: demoStoreId,
      tender_type: selectedTransaction.tenders?.[0]?.tender_type || null,
      payment_reference: selectedTransaction.payment_reference || null,
      customer_id: null,
      customer_identification_type: null,
      customer_details: null,
      customer_attributes: null,
      user_references: null,
      cashier_id: null,
      salesperson_id: null,
      reconciliation_status: 'Exception',
    };
  if (
    process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE &&
    selectedTransaction &&
    p === `/api/transaction-adjustments/transactions/${selectedTransaction.transaction_id}`
  )
    return {
      id: selectedTransaction.transaction_id,
      business_date: selectedSource.business_date,
      transaction_type: selectedTransaction.type,
      signed_amount: selectedTransaction.amount,
      currency: selectedTransaction.currency,
      store_id: demoStoreId,
      tender_type: null,
      payment_reference: selectedTransaction.payment_reference || null,
      customer_id: null,
      customer_identification_type: null,
      customer_details: null,
      customer_attributes: null,
      user_references: null,
      cashier_id: null,
      salesperson_id: null,
      reconciliation_status: 'Exception',
    };
  if (
    process.env.UI_AUDIT_ITEM_ADDITION_PREVIEW &&
    selectedTransaction &&
    p === `/api/transaction-adjustments/transactions/${selectedTransaction.transaction_id}`
  )
    return {
      id: selectedTransaction.transaction_id,
      business_date: selectedSource.business_date,
      transaction_type: selectedTransaction.type,
      signed_amount: selectedTransaction.amount,
      currency: selectedTransaction.currency,
      store_id: demoStoreId,
      tender_type: selectedTransaction.tenders?.[0]?.tender_type || null,
      payment_reference: selectedTransaction.payment_reference || null,
      customer_id: null,
      customer_identification_type: null,
      customer_details: null,
      customer_attributes: null,
      user_references: null,
      cashier_id: null,
      salesperson_id: null,
      reconciliation_status: 'Exception',
    };
  if (
    (process.env.UI_AUDIT_PRODUCT_CORRECTION_FLOW || process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) &&
    selectedTransaction &&
    p === `/api/transaction-adjustments/transactions/${selectedTransaction.transaction_id}`
  )
    return {
      id: selectedTransaction.transaction_id,
      business_date: selectedSource.business_date,
      transaction_type: selectedTransaction.type,
      signed_amount: selectedTransaction.amount,
      currency: selectedTransaction.currency,
      store_id: demoStoreId,
      tender_type: selectedTransaction.tenders?.[0]?.tender_type || null,
      payment_reference: selectedTransaction.payment_reference || null,
      customer_id: null,
      customer_identification_type: null,
      customer_details: null,
      customer_attributes: null,
      user_references: null,
      cashier_id: null,
      salesperson_id: null,
      reconciliation_status: 'Exception',
    };
  if (p === '/api/tender-types')
    return process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE
      ? {
          items: [
            {
              code: 'CASH',
              name: 'Cash',
              active: true,
              tender_group: 'Cash',
              requires_reference: false,
            },
          ],
        }
      : { items: [] };
  if (p === '/api/system-options/default-chain') return { chain_id: null };
  if (p === '/api/diagnostics/health') {
    const checks = [
      { name: 'Database', status: 'ok', detail: 'Answered a query in 12 ms', value: 12 },
      { name: 'Database schema', status: 'ok', detail: 'At the expected revision', value: 'demo' },
      {
        name: 'User authentication',
        status: 'ok',
        detail: 'Users sign in through the identity service',
      },
      {
        name: 'Approved audit rules',
        status: healthReadinessBlocked ? 'critical' : 'ok',
        detail: healthReadinessBlocked
          ? 'No approved Sales Audit rule release is loaded; audit and Store Day re-total actions are unavailable'
          : 'An approved Sales Audit rule release is in use',
      },
      {
        name: 'Daily batch',
        status: 'ok',
        detail: 'Last succeeded 1 hour ago; data through 2026-12-11',
        value: 'fresh',
      },
      { name: 'Data feeds', status: 'ok', detail: 'Every feed has sent data recently', value: 0 },
      {
        name: 'Quarantined records',
        status: 'ok',
        detail: 'Nothing set aside in the last 24 hours',
        value: 0,
      },
      {
        name: 'Reconciliation backlog',
        status: 'ok',
        detail: 'No transaction is waiting more than two days to be matched',
        value: 0,
      },
      {
        name: 'Out-of-date totals',
        status: 'ok',
        detail: "Every store day's totals are current",
        value: 0,
      },
      {
        name: 'Cases past their due time',
        status: 'ok',
        detail: 'No open case is overdue',
        value: 0,
      },
      { name: 'Failed exports', status: 'ok', detail: 'No export has failed', value: 0 },
      {
        name: 'Unacknowledged exports',
        status: 'ok',
        detail: 'Every sent export has been acknowledged or is recent',
        value: 0,
      },
      {
        name: 'Audit job queue',
        status: auditWorkersMissing ? 'warning' : 'ok',
        detail: auditWorkersMissing
          ? 'The oldest waiting job has waited 300 minutes'
          : 'Audit jobs are being picked up',
        value: auditWorkersMissing ? 18000 : 0,
      },
      {
        name: 'Audit workers',
        status: auditWorkersMissing ? 'warning' : 'ok',
        detail: auditWorkersMissing
          ? '1 waiting job(s) have no active audit worker'
          : '1 worker(s) active',
        value: auditWorkersMissing ? 0 : 1,
      },
      {
        name: 'Database partitions',
        status: 'ok',
        detail: 'Monthly partitions exist for the next 3 months',
        value: 0,
      },
      { name: 'Failed audit jobs', status: 'ok', detail: 'No audit job has failed', value: 0 },
    ];
    return {
      status: healthReadinessBlocked ? 'critical' : auditWorkersMissing ? 'warning' : 'ok',
      checked_at: new Date().toISOString(),
      checks,
    };
  }
  if (p === '/api/diagnostics/audit-jobs')
    return {
      default_partition_rows: {},
      missing_partitions: [],
      queue_by_kind: auditWorkersMissing ? { audit: 1 } : {},
      oldest_pending_seconds: auditWorkersMissing ? 18000 : null,
      running: 0,
      workers_alive: auditWorkersMissing ? 0 : 1,
      failed: 0,
      found_by_sweep: 0,
      degraded_reasons: auditWorkersMissing ? ['audit_queue_stalled', 'audit_workers_missing'] : [],
      latency: [],
      targets: { fast_minutes: 60, all_minutes: 120, share_fast: 0.95 },
      checked_at: new Date().toISOString(),
    };
  if (p === '/api/diagnostics/activity')
    return { window: { events: 0 }, by_actor: [], by_type: [], sensitive: [] };
  if (p === '/api/diagnostics/feeds')
    return { stale_after_hours: 48, feeds: [], quarantine_reasons_7d: [] };
  if (p === '/api/exports/tracking')
    return {
      kind: 'records',
      summary: { delivered: 0, in_batch: 0, waiting: 0, not_eligible: 0, waiting_backposts: 0 },
      items: [],
      total: 0,
      page: 1,
      pages: 1,
    };
  if (p === '/api/exports/batches/history') return { ...page, has_more: false };
  if (p === '/api/foundation' && storeReferenceFallbackFlow) {
    const query = requestUrl.searchParams.get('q')?.trim().toLocaleLowerCase() ?? '';
    const reference = {
      id: 'ui-audit-existing-store-reference',
      category: 'Store',
      code: 'STORE-OTHER',
      name: 'Other store',
      active: true,
      attributes: { source: 'ERP', effective_from: '2026-01-01' },
    };
    const matches =
      !query || `${reference.code} ${reference.name}`.toLocaleLowerCase().includes(query);
    return {
      items: matches ? [reference] : [],
      total: matches ? 1 : 0,
      category_counts: { Store: 1 },
    };
  }
  if (p === '/api/foundation')
    return productBatchRecord
      ? {
          items: [
            {
              id: 'ui-audit-erp-product',
              category: 'Product',
              ...productBatchRecord,
            },
          ],
          total: 1,
          category_counts: { Product: 1 },
        }
      : { ...page, category_counts: {} };
  if (p === '/api/foundation/import/runs')
    return productBatchSubmission
      ? {
          items: [
            {
              id: productBatchSubmission.run_id,
              process_name: productBatchSubmission.process_name,
              file_name: productBatchSubmission.file_name,
              categories: productBatchSubmission.categories,
              template_name: null,
              status: 'Succeeded',
              rows_total: 1,
              created: 1,
              updated: 0,
              unchanged: 0,
              errors: [],
              error: null,
              uploaded_by: activeUiAuditUser,
              started_at: '2026-12-07T10:00:00Z',
              finished_at: '2026-12-07T10:00:01Z',
            },
          ],
          total: 1,
          offset: 0,
          limit: 30,
        }
      : { ...page };
  if (p === '/api/foundation/manage-data/templates') return { ...page };
  if (p === '/api/foundation/manage-data/templates') return { items: [] };
  if (p === '/api/tender-summary') {
    const tender = selectedTransaction?.tenders?.[0];
    const isRefund = selectedTransaction?.type === 'Return';
    const amount = tender?.amount || selectedTransaction?.amount || '0.00';
    return {
      items: tender
        ? [
            {
              tender_type: tender.type,
              reconciliation_status: 'Exception',
              currency: selectedTransaction.currency,
              tender_count: 1,
              transaction_count: 1,
              received_amount: isRefund ? '0.00' : amount,
              refunded_amount: isRefund ? amount : '0.00',
              net_amount: isRefund ? `-${amount}` : amount,
            },
          ]
        : [],
      total: tender ? 1 : 0,
      page: 1,
      page_size: 50,
      pages: 1,
    };
  }
  if (p === '/api/item-summary') {
    const rows = new Map();
    for (const transaction of selectedSource?.transactions || []) {
      for (const line of transaction.lines || []) {
        const currency = transaction.currency || 'USD';
        const reconciliationStatus = 'Exception';
        const key = `${line.item_code}|${currency}|${reconciliationStatus}`;
        const row = rows.get(key) || {
          item_code: line.item_code,
          reconciliation_status: reconciliationStatus,
          description: line.description || null,
          currency,
          transaction_count: 0,
          sold_quantity: 0,
          returned_quantity: 0,
          net_quantity: 0,
          sold_amount: 0,
          returned_amount: 0,
          net_sales: 0,
          net_tax: 0,
          transaction_ids: new Set(),
        };
        const isReturn = transaction.type === 'Return';
        const quantity = Math.abs(Number(line.quantity || 0));
        const amount = Math.abs(Number(line.gross_amount || 0));
        row.transaction_ids.add(transaction.transaction_id);
        row.transaction_count = row.transaction_ids.size;
        row.sold_quantity += isReturn ? 0 : quantity;
        row.returned_quantity += isReturn ? quantity : 0;
        row.net_quantity += isReturn ? -quantity : quantity;
        row.sold_amount += isReturn ? 0 : amount;
        row.returned_amount += isReturn ? amount : 0;
        row.net_sales += isReturn ? -amount : amount;
        row.net_tax += isReturn ? -Number(line.tax_amount || 0) : Number(line.tax_amount || 0);
        rows.set(key, row);
      }
    }
    const items = [...rows.values()].map(({ transaction_ids, ...row }) => ({
      ...row,
      sold_quantity: row.sold_quantity.toFixed(3),
      returned_quantity: row.returned_quantity.toFixed(3),
      net_quantity: row.net_quantity.toFixed(3),
      sold_amount: row.sold_amount.toFixed(2),
      returned_amount: row.returned_amount.toFixed(2),
      net_sales: row.net_sales.toFixed(2),
      net_tax: row.net_tax.toFixed(2),
    }));
    const totals = new Map();
    for (const row of items) {
      const key = `${row.currency}|${row.reconciliation_status}`;
      const total = totals.get(key) || {
        currency: row.currency,
        reconciliation_status: row.reconciliation_status,
        sold_amount: 0,
        returned_amount: 0,
        net_sales: 0,
        net_tax: 0,
      };
      total.sold_amount += Number(row.sold_amount);
      total.returned_amount += Number(row.returned_amount);
      total.net_sales += Number(row.net_sales);
      total.net_tax += Number(row.net_tax);
      totals.set(key, total);
    }
    const totalsByCurrency = [...totals.values()].map((total) => ({
      ...total,
      sold_amount: total.sold_amount.toFixed(2),
      returned_amount: total.returned_amount.toFixed(2),
      net_sales: total.net_sales.toFixed(2),
      net_tax: total.net_tax.toFixed(2),
    }));
    const query = new URL(url).searchParams;
    const itemFilter = query.get('q')?.toLowerCase();
    const filtered = itemFilter
      ? items.filter((row) =>
          `${row.item_code} ${row.description || ''}`.toLowerCase().includes(itemFilter)
        )
      : items;
    return {
      items: filtered,
      total: filtered.length,
      page: Number(query.get('page') || 1),
      page_size: Number(query.get('page_size') || 50),
      pages: 1,
      totals_by_currency: totalsByCurrency,
    };
  }
  if (p === '/api/register-summary') {
    const query = new URL(url).searchParams;
    const groupBy = query.get('group_by') === 'cashier' ? 'cashier' : 'register';
    const transactions = selectedSource?.transactions || [];
    const registerEvents = selectedSource?.register_events || [];
    const dimension =
      groupBy === 'register'
        ? transactions[0]?.register_id || registerEvents[0]?.register_id || 'R1'
        : transactions[0]?.cashier_id || registerEvents[0]?.cashier_id || 'cashier-01';
    const sales = transactions
      .filter((transaction) => transaction.type !== 'Return')
      .reduce((sum, transaction) => sum + Math.abs(Number(transaction.amount || 0)), 0);
    const returns = transactions
      .filter((transaction) => transaction.type === 'Return')
      .reduce((sum, transaction) => sum + Math.abs(Number(transaction.amount || 0)), 0);
    const net = sales - returns;
    const items = [
      {
        dimension,
        currency: transactions[0]?.currency || demoCurrency,
        transaction_count: transactions.length,
        exception_count: selectedSource?.exceptions?.length || 0,
        unbalanced_count: 0,
        sales_amount: sales.toFixed(2),
        return_amount: returns.toFixed(2),
        net_amount: net.toFixed(2),
        register_event_count: registerEvents.length,
        flagged_event_count: registerEvents.filter((event) => event.audit_code).length,
        cash_declaration_count: 0,
        out_of_balance_count: 0,
        short_amount: '0.00',
        over_amount: '0.00',
      },
    ];
    return {
      store_id: demoStoreId,
      business_date: query.get('business_date') || selectedSource?.business_date || '2026-10-01',
      group_by: groupBy,
      items,
      total: items.length,
      page: Number(query.get('page') || 1),
      page_size: Number(query.get('page_size') || 50),
      pages: 1,
    };
  }
  if (p === '/api/register-events/facets')
    return {
      stores: demoRegisterEvents.length ? [demoStoreId] : [],
      types: [...new Set(demoRegisterEvents.map((event) => event.event_type))],
      date_min: demoRegisterEvent?.business_date ?? null,
      date_max: demoRegisterEvent?.business_date ?? null,
    };
  if (/^\/api\/register-events\/[^/]+\/context$/.test(p) && demoRegisterEvent) {
    const requestedEventId = decodeURIComponent(p.split('/').at(-2) || '');
    const contextEvent =
      demoRegisterEvents.find((event) => event.id === requestedEventId) || demoRegisterEvent;
    const approvedValues =
      registerCorrectionStatus === 'Approved' ? approvedRegisterCorrection() : {};
    const approvedReason = approvedValues.reason_code;
    const current = {
      ...contextEvent,
      reason_code:
        contextEvent.id === demoRegisterEventId
          ? approvedReason || contextEvent.reason_code
          : contextEvent.reason_code,
      audit_code:
        contextEvent.id === demoRegisterEventId &&
        contextEvent.audit_code === 'PAIDOUT_REASON_REQ' &&
        approvedReason
          ? null
          : contextEvent.audit_code,
      details: {
        ...contextEvent.details,
        ...(contextEvent.id === demoRegisterEventId
          ? Object.fromEntries(
              Object.entries(approvedValues).filter(([field]) => field !== 'reason_code')
            )
          : {}),
      },
    };
    const contextEvents = [
      {
        ...contextEvent,
        id: `${contextEvent.id}-open`,
        event_time: `${contextEvent.business_date}T09:59:00Z`,
        event_type: 'open',
        transaction_number: '0',
        amount: null,
        audit_code: null,
        audit_rule_id: null,
        audit_rule_name: null,
        reason_code: null,
        details: {},
      },
      ...demoRegisterEvents.map((event) => (event.id === current.id ? current : event)),
      {
        ...contextEvent,
        id: `${contextEvent.id}-close`,
        event_time: `${contextEvent.business_date}T10:${String(demoRegisterEvents.length + 1).padStart(2, '0')}:00Z`,
        event_type: 'close',
        transaction_number: '0',
        amount: null,
        audit_code: null,
        audit_rule_id: null,
        audit_rule_name: null,
        reason_code: null,
        details: {},
      },
    ];
    return {
      event_id: contextEvent.id,
      store_id: contextEvent.store_id,
      register_id: contextEvent.register_id,
      business_date: contextEvent.business_date,
      earlier_not_shown: false,
      later_not_shown: false,
      events: contextEvents,
    };
  }
  if (/^\/api\/register-events\/[^/]+\/detail-corrections$/.test(p)) {
    const proposedValues = process.env.UI_AUDIT_REGISTER_EVENT_REVIEW
      ? { reason_code: 'PETTY_CASH' }
      : registerCorrectionSubmission?.proposed_values;
    if (!proposedValues) return { items: [] };
    const before = Object.fromEntries(Object.keys(proposedValues).map((key) => [key, null]));
    return {
      items: [
        {
          id: 'ui-audit-register-correction',
          proposed_values: { before, after: proposedValues },
          rationale:
            registerCorrectionSubmission?.rationale || 'Verified against the register journal.',
          status: registerCorrectionStatus,
          proposed_by: process.env.UI_AUDIT_REGISTER_EVENT_REVIEW
            ? 'maker@example.test'
            : process.env.UI_AUDIT_USER || 'ui-audit@example.test',
          reviewed_by: registerCorrectionStatus === 'Approved' ? 'reviewer@example.test' : null,
        },
      ],
    };
  }
  if (p === '/api/register-events') {
    if (!demoRegisterEvent) return { ...page, by_type: {}, flagged: 0 };
    const events = currentRegisterEvents();
    return {
      items: events,
      total: events.length,
      page: 1,
      pages: 1,
      by_type: events.reduce((counts, event) => {
        counts[event.event_type] = (counts[event.event_type] || 0) + 1;
        return counts;
      }, {}),
      flagged: events.filter((event) => event.audit_code).length,
    };
  }
  if (p === '/api/reports/flash-sales-ytd/trend' && process.env.UI_AUDIT_FLASH_TREND)
    return {
      rows: [
        { month: '2026-01', total: 'Net sales', level: 'Store', currency: 'USD', amount: '100.00' },
        { month: '2026-02', total: 'Net sales', level: 'Store', currency: 'USD', amount: '0.00' },
        { month: '2026-01', total: 'Net sales', level: 'Store', currency: 'EUR', amount: '85.00' },
        {
          month: '2026-01',
          total: 'Gross sales',
          level: 'Store',
          currency: 'USD',
          amount: '150.00',
        },
      ],
    };
  if (p === '/api/reports/flash-sales-ytd' && process.env.UI_AUDIT_FLASH_TREND)
    return {
      page: 1,
      page_size: 50,
      columns: ['Store', 'Net sales', 'Currency'],
      rows: [['STORE-014', '100.00', 'USD']],
      has_more: false,
    };
  if (p === '/api/reports/flash-sales-ytd/trend') return { rows: [] };
  if (p.startsWith('/api/reports/'))
    return { page: 1, page_size: 50, columns: ['Store'], rows: [], has_more: false };
  if (p === '/api/access/matrix')
    return {
      roles: Object.entries(ROLE_LABELS).map(([key, label]) => ({ key, label })),
      screens: Object.entries(SCREEN_META).map(([path, [key, label, group, roles]]) => ({
        key,
        path,
        label,
        group,
        roles: [...new Set(['admin', ...roles])],
      })),
      you: 'admin',
    };
  if (p === '/api/access/role-assignments')
    return {
      roles: ['finance', 'it', 'analyst'].map((key) => ({ key, label: ROLE_LABELS[key] })),
      items: [],
      pagination: { page: 1, page_size: 25, total: 0, pages: 1 },
    };
  if (p === '/api/audit/activity/page') {
    const items = (selectedActivity?.events || [])
      .slice()
      .reverse()
      .map((event, index) => {
        const activity = event.activity;
        const after = activity
          ? {
              ...activity,
              tool_calls: activity.step_statuses || [],
              ...(activity.hypotheses
                ? {
                    result: {
                      summary: activity.summary,
                      hypotheses: activity.hypotheses,
                      rejected_citations: activity.rejected_citations || [],
                    },
                  }
                : {}),
            }
          : undefined;
        return {
          id: `${selectedActivity.case_id}-activity-${index + 1}`,
          seq: (selectedActivity.events || []).length - index,
          created_at: event.created_at,
          event_type: event.event_type,
          actor: event.actor,
          object_type: 'Case',
          object_id: selectedActivity.case_id,
          case_id: selectedActivity.case_id,
          description: event.description,
          ...(after ? { after } : {}),
        };
      });
    const query = new URL(url).searchParams;
    const visibleItems =
      query.get('alerts_only') === 'true'
        ? items.filter(
            (item) =>
              /FAIL|ERROR|REJECT|BREACH|QUARANTIN/i.test(item.event_type) ||
              Boolean(item.after?.failure_code || item.after?.failure_summary) ||
              item.after?.tool_calls?.some(
                (call) =>
                  String(call.status ?? '').toLowerCase() === 'failed' || Boolean(call.error)
              ) ||
              Boolean(item.after?.result?.rejected_citations?.length)
          )
        : items;
    return { items: visibleItems, next_before_seq: null, has_more: false };
  }
  if (p === '/api/agent/config')
    return {
      settings: { ...uiAuditAgentSettings },
      options: {
        models: [
          'claude-sonnet-5-5',
          'claude-opus-5-5',
          'claude-fable-5-1',
          'claude-haiku-4-5-20251001',
        ],
        tools: process.env.UI_AUDIT_VERIFY_AGENT_SETTINGS === '1' ? ['list_transactions'] : [],
      },
      prompt_catalog: [],
      llm_key_configured: process.env.UI_AUDIT_AGENT_PROVIDER_FAILURE_TRACE === '1',
      settings_history: uiAuditAgentSettingsHistory,
      agents: [
        {
          actor: 'reconciliation-engine',
          name: 'Reconciliation Engine',
          kind: 'Rules',
          enabled: true,
          role: 'Reconciles sales, source controls, processor activity, and bank deposits.',
          can: ['Compare scoped source records', 'Create cases and exceptions'],
          cannot: ['Change Store Day lifecycle status', 'Approve, correct, or close cases'],
          model: null,
          tools: [],
          limits: {},
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'investigation-agent',
          name: 'Investigation Agent',
          kind: 'Rules + optional narrative',
          enabled: true,
          role: 'Checks candidate causes against evidence linked to the case.',
          can: ['Read scoped case evidence', 'Cite the records supporting a finding'],
          cannot: ['Change data', 'Approve or execute actions'],
          model: null,
          tools: [],
          mode_note: 'AI review is off. Evidence completeness checks still run by rules.',
          limits: { max_turns: 6, max_output_tokens: 1200 },
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'policy-engine',
          name: 'Policy Engine',
          kind: 'Rules',
          enabled: true,
          role: 'Checks source readiness, human approval, and whether policy permits a recommendation.',
          can: ['Mark Awaiting Source Data', 'Require Human', 'Permit by policy'],
          cannot: ['Act on its own result'],
          model: null,
          tools: [],
          limits: {},
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'orchestrator',
          name: 'Orchestrator',
          kind: 'Rules',
          enabled: true,
          role: 'Starts the workflow for an approved recommendation.',
          can: ['Create approved workflows'],
          cannot: ['Approve recommendations'],
          model: null,
          tools: [],
          limits: {},
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'resolution-agent',
          name: 'Resolution Agent',
          kind: 'Rules',
          enabled: true,
          role: 'Records reported completion of an approved action and opens validation.',
          can: ['Record approved action completion', 'Open validation obligations'],
          cannot: ['Execute external actions', 'Close cases without fresh evidence'],
          model: null,
          tools: [],
          limits: {},
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'validation-agent',
          name: 'Validation Agent',
          kind: 'Rules',
          enabled: true,
          role: 'Closes a case only after a supported, type-specific evidence check passes.',
          can: ['Verify supported findings against fresh linked evidence'],
          cannot: ['Close on stale or unrelated evidence', 'Verify unsupported findings'],
          model: null,
          tools: [],
          limits: {},
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
        {
          actor: 'store-day-agent',
          name: 'Store Day Agent',
          kind: 'Rules',
          enabled: true,
          role: 'Opens and totals Store Days; automatic close follows configured source-boundary and total checks.',
          can: ['Open and re-total eligible Store Days'],
          cannot: ['Close before the source boundary', 'Sign off or reopen a Store Day'],
          model: null,
          tools: [],
          limits: {
            'automatic close': 'Off',
            'exact duplicate resolution': uiAuditAgentSettings.act_duplicate_enabled ? 'On' : 'Off',
            ...(uiAuditAgentSettings.act_duplicate_enabled
              ? { 'daily duplicate resolution cap': uiAuditAgentSettings.act_daily_cap }
              : {}),
          },
          events_total: 0,
          events_24h: 0,
          last_active: null,
        },
      ],
      human_in_loop:
        'Financial approvals and corrections require an authorized person. The Store Day Agent closes only days that pass every operational close check.',
      agent_runs: { recent: 0, failed: 0, input_tokens: 0, output_tokens: 0 },
    };
  if (p === '/api/agent/evaluation' && process.env.UI_AUDIT_VERIFY_AGENT_EVALUATION)
    return {
      days: 90,
      recommendations: {
        decisions: 10,
        approved: 4,
        rejected: 6,
        other: 0,
        agreement: 0.4,
        high_confidence_approved: 0.5,
        approved_total: 4,
      },
      by_scenario: [
        {
          exception_type: 'TENDER_MISMATCH',
          decisions: 10,
          approved: 4,
          rejected: 6,
          other: 0,
          agreement: 0.4,
        },
      ],
      by_confidence: [
        { confidence: 'High', decisions: 2, approved: 1, rejected: 1, other: 0, agreement: 0.5 },
        { confidence: 'Low', decisions: 8, approved: 3, rejected: 5, other: 0, agreement: 0.375 },
      ],
      trend: [
        {
          week: '2026-W49',
          decisions: 10,
          approved: 4,
          rejected: 6,
          other: 0,
          agreement: 0.4,
        },
      ],
      needs_attention: [
        {
          exception_type: 'TENDER_MISMATCH',
          decisions: 10,
          approved: 4,
          rejected: 6,
          other: 0,
          agreement: 0.4,
          why: 'People accepted only 40% of recommendations',
        },
      ],
      automation: { handled: 4, undone: 1, undo_rate: 0.25 },
      assistant: { answers: 4, model_answered: 3, fallback_rate: 0.25 },
      learned_rules: { applied: 3, decided: 2, accepted: 2, acceptance: 1 },
      findings: { hypotheses: 5, supported: 4, supported_with_citations: 4, citation_rate: 1 },
    };
  if (p === '/api/agent/observability' && process.env.UI_AUDIT_AGENT_RATE_LIMIT_GUIDANCE === '1') {
    const run = (id, caseNumber, terminalReason) => ({
      id,
      at: '2026-12-12T10:00:00Z',
      case_id: demoCaseId,
      case_number: caseNumber,
      agent: 'investigation-agent',
      run_source: 'automatic_batch',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: false,
      turns: 2,
      tool_calls: 2,
      failed_tool_calls: 1,
      input_tokens: 20,
      output_tokens: 5,
      cost_usd: 0.01,
      terminal_reason: terminalReason,
      prompt_versions: {},
    });
    return {
      days: 14,
      totals: {
        runs: 4,
        failed: 2,
        input_tokens: 80,
        output_tokens: 20,
        cost_usd: 0.04,
        tool_calls: 8,
        failed_tool_calls: 2,
        success_rate: 0.5,
      },
      by_day: [
        {
          date: '2026-12-12',
          runs: 4,
          failed: 2,
          input_tokens: 80,
          output_tokens: 20,
          cost_usd: 0.04,
          tool_calls: 8,
          failed_tool_calls: 2,
        },
      ],
      by_agent: [
        {
          agent: 'investigation-agent',
          runs: 4,
          failed: 2,
          input_tokens: 80,
          output_tokens: 20,
          cost_usd: 0.04,
          tool_calls: 8,
          failed_tool_calls: 2,
        },
      ],
      by_model: [
        {
          model: 'claude-sonnet-5-5',
          runs: 4,
          failed: 2,
          input_tokens: 80,
          output_tokens: 20,
          cost_usd: 0.04,
          tool_calls: 8,
          failed_tool_calls: 2,
        },
      ],
      tools: [{ tool: 'list_transactions', calls: 8, failed: 2 }],
      failure_reasons: [
        { reason: 'provider_rate_limit', count: 1 },
        { reason: 'turn_limit', count: 1 },
      ],
      recent: [
        run('ui-audit-rate-limit-run', 'CASE-RATE-LIMIT', 'provider_rate_limit'),
        run('ui-audit-turn-limit-run', 'CASE-TURN-LIMIT', 'turn_limit'),
      ],
      recent_offset: 0,
      recent_limit: 30,
      recent_has_more: false,
    };
  }
  if (p === '/api/agent/observability' && process.env.UI_AUDIT_VERIFY_AGENT_RUN_HISTORY) {
    const offset = Number(requestUrl.searchParams.get('offset') || 0);
    const run = (id, caseNumber) => ({
      id,
      at: '2026-12-05T10:00:00Z',
      case_id: id === 'ui-audit-earlier-run' ? 'ui-audit-earlier-case' : demoCaseId,
      case_number: caseNumber,
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: true,
      turns: 1,
      tool_calls: 2,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: {},
    });
    return {
      days: 14,
      totals: {
        runs: 2,
        failed: 0,
        input_tokens: 20,
        output_tokens: 10,
        cost_usd: 0.02,
        tool_calls: 4,
        success_rate: 1,
      },
      by_day: [
        {
          date: '2026-12-05',
          runs: 2,
          failed: 0,
          input_tokens: 20,
          output_tokens: 10,
          cost_usd: 0.02,
          tool_calls: 4,
        },
      ],
      by_agent: [
        {
          agent: 'investigation-agent',
          runs: 2,
          failed: 0,
          input_tokens: 20,
          output_tokens: 10,
          cost_usd: 0.02,
          tool_calls: 4,
        },
      ],
      by_model: [
        {
          model: 'claude-sonnet-5-5',
          runs: 2,
          failed: 0,
          input_tokens: 20,
          output_tokens: 10,
          cost_usd: 0.02,
          tool_calls: 4,
        },
      ],
      tools: [
        { tool: 'list_transactions', calls: 2, failed: 0 },
        { tool: 'lookup_item_catalog', calls: 2, failed: 0 },
      ],
      failure_reasons: [],
      recent: [
        offset === 0
          ? run('ui-audit-newest-run', 'DEMO-AGENT-NEWEST')
          : run('ui-audit-earlier-run', 'DEMO-AGENT-EARLIER'),
      ],
      recent_offset: offset,
      recent_limit: 30,
      recent_has_more: offset === 0,
    };
  }
  if (p === '/api/agent/runs/ui-audit-earlier-run' && process.env.UI_AUDIT_VERIFY_AGENT_RUN_HISTORY)
    return {
      id: 'ui-audit-earlier-run',
      at: '2026-12-05T10:00:00Z',
      case_id: 'ui-audit-earlier-case',
      case_number: 'DEMO-AGENT-EARLIER',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: true,
      turns: 1,
      tool_calls: 2,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: {},
      summary: 'The POS line and Product snapshot support a missing Product finding.',
      hypotheses: [
        {
          cause: 'Product is missing from the applied snapshot',
          verdict: 'supported',
          reasoning: 'The linked POS line and Product snapshot support this finding.',
          cited_ids: ['POS-RECORD-1', 'PRODUCT-SNAPSHOT-4'],
        },
      ],
      missing_evidence: [],
      tool_trace: [
        {
          provider: 'messages-api',
          tool: 'list_transactions',
          input_summary: 'Case store and business date; Source system: POS',
          status: 'completed',
          records_returned: 1,
          truncated: false,
        },
        {
          provider: 'messages-api',
          tool: 'lookup_item_catalog',
          input_summary: 'Product code DEMO-ITEM-001; Business date: 2026-10-01',
          status: 'completed',
          records_returned: 1,
          truncated: false,
        },
      ],
      error: null,
    };
  if (p === '/api/agent/observability' && process.env.UI_AUDIT_VERIFY_AGENT_TURN_LIMIT)
    return {
      days: 14,
      totals: {
        runs: 1,
        failed: 1,
        input_tokens: 0,
        output_tokens: 0,
        cost_usd: 0,
        tool_calls: 2,
        success_rate: 0,
      },
      by_day: [
        {
          date: '2026-12-05',
          runs: 1,
          failed: 1,
          input_tokens: 0,
          output_tokens: 0,
          cost_usd: 0,
          tool_calls: 2,
        },
      ],
      by_agent: [
        {
          agent: 'investigation-agent',
          runs: 1,
          failed: 1,
          input_tokens: 0,
          output_tokens: 0,
          cost_usd: 0,
          tool_calls: 2,
        },
      ],
      by_model: [
        {
          model: 'claude-sonnet-5-5',
          runs: 1,
          failed: 1,
          input_tokens: 0,
          output_tokens: 0,
          cost_usd: 0,
          tool_calls: 2,
        },
      ],
      tools: [
        { tool: 'list_transactions', calls: 1 },
        { tool: 'lookup_item_catalog', calls: 1 },
      ],
      failure_reasons: [{ reason: 'investigation_runtime_error', count: 1 }],
      recent: [
        {
          id: 'ui-audit-agent-turn-limit',
          at: '2026-12-05T10:00:00Z',
          case_id: demoCaseId,
          case_number: 'CASE-TURN-LIMIT',
          agent: 'investigation-agent',
          model: 'claude-sonnet-5-5',
          via: 'claude-agent-sdk',
          ok: false,
          turns: null,
          tool_calls: 2,
          input_tokens: 0,
          output_tokens: 0,
          usage_recorded: false,
          cost_usd: null,
          terminal_reason: null,
          prompt_versions: { investigator_system: 2 },
        },
      ],
    };
  if (
    p === '/api/agent/runs/ui-audit-agent-turn-limit' &&
    process.env.UI_AUDIT_VERIFY_AGENT_TURN_LIMIT
  )
    return {
      id: 'ui-audit-agent-turn-limit',
      at: '2026-12-05T10:00:00Z',
      case_id: demoCaseId,
      case_number: 'CASE-TURN-LIMIT',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: false,
      turns: null,
      tool_calls: 2,
      input_tokens: 0,
      output_tokens: 0,
      usage_recorded: false,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: { investigator_system: 2 },
      summary: null,
      hypotheses: [],
      missing_evidence: [],
      error: 'ResultMessage',
      failure_code: 'investigation_runtime_error',
      failure_phase: 'initial_investigation',
      failure_type: 'IntegrityError',
      failure_summary:
        'Automatic investigation stopped before returning findings. The case remains open for review.',
      tool_trace: [
        {
          provider: 'claude-agent-sdk',
          tool: 'list_transactions',
          input_summary: 'Case store and business date; Source system: POS',
          status: 'completed',
          records_returned: 1,
          truncated: false,
        },
        {
          provider: 'claude-agent-sdk',
          tool: 'lookup_item_catalog',
          input_summary: 'Case store and business date; 1 item code selected',
          status: 'completed',
          records_returned: 1,
          truncated: false,
        },
      ],
      provider_attempts: [
        {
          provider: 'claude-agent-sdk',
          result_returned: false,
          tool_calls: 2,
          failure_summary: 'Agent reached its turn limit before submitting findings.',
          terminal_reason: 'max_turns',
        },
      ],
    };
  if (p === '/api/agent/observability' && process.env.UI_AUDIT_VERIFY_AGENT_TRACE)
    return {
      days: 14,
      totals: {
        runs: 1,
        failed: 0,
        input_tokens: 120,
        output_tokens: 40,
        cost_usd: 0.08,
        tool_calls: 3,
        failed_tool_calls: 1,
        success_rate: 1,
      },
      by_day: [
        {
          date: '2026-12-05',
          runs: 1,
          failed: 0,
          input_tokens: 120,
          output_tokens: 40,
          cost_usd: 0.08,
          tool_calls: 3,
          failed_tool_calls: 1,
        },
      ],
      by_agent: [
        {
          agent: 'investigation-agent',
          runs: 1,
          failed: 0,
          input_tokens: 120,
          output_tokens: 40,
          cost_usd: 0.08,
          tool_calls: 3,
          failed_tool_calls: 1,
        },
      ],
      by_model: [
        {
          model: 'claude-sonnet-5-5',
          runs: 1,
          failed: 0,
          input_tokens: 120,
          output_tokens: 40,
          cost_usd: 0.08,
          tool_calls: 3,
          failed_tool_calls: 1,
        },
      ],
      tools: [
        { tool: 'list_transactions', calls: 1, failed: 0 },
        { tool: 'lookup_item_catalog', calls: 1, failed: 0 },
        { tool: 'get_source_record', calls: 1, failed: 1 },
      ],
      failure_reasons: [],
      recent: [
        {
          id: 'ui-audit-agent-run',
          at: '2026-12-05T10:00:00Z',
          case_id: demoCaseId,
          case_number: 'CASE-TRACE',
          agent: 'investigation-agent',
          model: 'claude-sonnet-5-5',
          via: 'messages-api',
          ok: true,
          turns: 3,
          tool_calls: 3,
          failed_tool_calls: 1,
          input_tokens: 120,
          output_tokens: 40,
          cost_usd: 0.08,
          terminal_reason: null,
          prompt_versions: { investigator_system: 2 },
        },
      ],
    };
  if (p === '/api/agent/runs/ui-audit-agent-run' && process.env.UI_AUDIT_VERIFY_AGENT_TRACE)
    return {
      id: 'ui-audit-agent-run',
      at: '2026-12-05T10:00:00Z',
      case_id: demoCaseId,
      case_number: 'CASE-TRACE',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: true,
      turns: 3,
      tool_calls: 3,
      input_tokens: 120,
      output_tokens: 40,
      cost_usd: 0.08,
      terminal_reason: null,
      prompt_versions: { investigator_system: 2 },
      summary:
        'The transaction record and Product lookup were inspected, but the catalog result is partial and POS payload lookup failed.',
      hypotheses: [
        {
          cause: 'Product absence from applied snapshot',
          verdict: 'inconclusive',
          reasoning:
            'The partial catalog result does not establish that the Product code is absent.',
          cited_ids: ['POS-RECEIPT-44', 'catalog-snapshot-7'],
        },
      ],
      missing_evidence: ['Complete POS receipt payload'],
      tool_trace: [
        {
          provider: 'messages-api',
          tool: 'list_transactions',
          input_summary: 'Case store and business date; Source system: POS',
          status: 'completed',
          records_returned: 1,
          truncated: false,
        },
        {
          provider: 'messages-api',
          tool: 'lookup_item_catalog',
          input_summary: 'Case store and business date; 1 item code selected',
          status: 'completed',
          records_returned: 1,
          truncated: true,
        },
        {
          provider: 'messages-api',
          tool: 'get_source_record',
          input_summary: 'Source record ID: POS-RECEIPT-44',
          status: 'failed',
          error: 'timeout',
        },
      ],
      error: null,
      failure_code: null,
      failure_summary: null,
    };
  if (p === '/api/agent/judgment-rules')
    return {
      rules: [],
      totals: { candidate: 0, active: 0, review: 0, retired: 0 },
    };
  if (p === '/api/agent/approval-policies')
    return { bypass_enabled: false, policies: [], offers: [] };
  if (p === '/api/agent/approval-policies/auto-handled') return { uses: [] };
  if (/^\/api\/agent\/case-pack\/[^/]+$/.test(p))
    return {
      rule_checks: [],
      findings: [],
      recommendation: null,
      evidence: { completeness: 0, open_conflicts: [] },
      learned_rules: [],
      approval: null,
      handled_automatically: false,
    };
  if (multiStoreImportFlow && p === '/api/ingest/sources')
    return [
      {
        source_system: 'POS',
        enabled: true,
        in_daily_batch: true,
        manual_sync: true,
        require_day_close: false,
        expected_delivery_count: null,
        pulled: false,
        configured: true,
        last_received_at: null,
        quarantined: 0,
        sync_frequency: null,
        sync_time: null,
        sync_weekday: null,
        sync_timezone: null,
        store_day_cutoff_time: null,
        store_day_cutoff_timezone: null,
        schedule: null,
        last_scheduled_run_at: null,
        last_scheduled_status: null,
        last_scheduled_message: null,
        next_run_at: null,
      },
    ];
  if (p === '/api/ingest/profiles') return [];
  if (p === '/api/ingest/contracts')
    return {
      transaction_columns: ['record_type', 'source_record_id', 'event_time', 'amount', 'store_id'],
      pos_control_columns: ['store_id', 'business_date', 'register_id'],
    };
  if (p === '/api/ingest/quarantine') return { deliveries: [], total: 0, offset: 0, limit: 25 };
  if (p === '/api/ontology/integration/status')
    return {
      configured: false,
      connected: false,
      source: '',
      last_error: null,
      approved_rule_codes: [],
      expected_rule_codes: [],
    };
  if (p === '/api/production-readiness')
    return { ready: false, blockers: [], checks: [], sources: [], next_inputs: [] };
  if (p === '/api/reconciliation/policy') return { rules: [], policies: [] };
  if (p.startsWith('/api/system-options/'))
    return {
      enabled: false,
      value: '',
      max_days: null,
      chain_id: null,
      security_level: '',
      mask_character: '*',
    };
  if (p === '/api/ingest/shopify/status')
    return { configured: false, connected: false, last_sync: null };
  if (p === '/api/periods') return { periods: [], closed_through: null };
  if (p === '/api/variance-tolerances' || p === '/api/total-definitions') return [];
  if (p === '/api/periods/readiness') return { items: [], ready: false };
  if (p === '/api/operations/retention') return [];
  if (p === '/api/operations/retention/runs') return { ...page, pages: 1 };
  if (p === '/api/store-days') {
    if (process.env.UI_AUDIT_MULTI_STORE === '1') {
      const businessDate = selectedSource?.business_date || '2026-10-01';
      const firstStoreId = 'STORE-101';
      return [
        {
          store_id: firstStoreId,
          business_date: businessDate,
          status: 'Open',
          audit_version: 2,
          totals_stale: false,
          readiness: {
            data_status: 'Partially Loaded',
            ingest: {
              state: 'Incomplete',
              transactions: 4,
              detail: 'One source batch is still missing',
            },
            audit: {
              state: 'Needs review',
              open_cases: 1,
              unexplained_variances: 0,
              detail: 'One transaction needs auditor review',
            },
            export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
            ready_to_close: false,
            operational_close_ready: false,
          },
        },
        {
          store_id: 'STORE-202',
          business_date: businessDate,
          status: 'Closed',
          audit_version: 2,
          totals_stale: false,
          readiness: {
            data_status: 'Fully Loaded',
            ingest: { state: 'Complete', transactions: 18, detail: 'All source batches received' },
            audit: {
              state: 'Clean',
              open_cases: 0,
              unexplained_variances: 0,
              detail: 'No open findings',
            },
            export: { state: 'Final', records: 18, pending: 0, acknowledged: 18 },
            ready_to_close: true,
            operational_close_ready: true,
          },
        },
      ];
    }
    return [
      {
        store_id: demoStoreId,
        business_date: selectedSource?.business_date || '2026-10-01',
        status: dayReopened
          ? 'Reopened'
          : closureApproved ||
              automatedCloseFixture ||
              process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
              ((process.env.UI_AUDIT_REOPEN_FLOW ||
                process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
                process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) &&
                !process.env.UI_AUDIT_CLOSURE_APPROVAL)
            ? 'Closed'
            : 'Open',
        audit_version: 1,
        totals_stale: false,
        readiness: {
          data_status: demoDataStatus,
          ingest: {
            state: demoIngestState,
            transactions: demoTransactionCount,
            detail: demoIngestDetail,
            day_close: {
              state: 'Waiting',
              events: 0,
              markers: 0,
              required: true,
              expected_register_ids: ['R1'],
              missing_register_ids: ['R1'],
            },
          },
          source_boundary: process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE
            ? { ready: true, detail: 'POS Day Close event received' }
            : { ready: false, detail: 'Awaiting POS Day Close' },
          audit: {
            state: isUnknownProductScenario ? 'Needs review' : 'Clean',
            audit_status: isUnknownProductScenario ? 'Unaudited' : 'Audited',
            overall_status: isUnknownProductScenario
              ? 'Sales Audit In Progress'
              : 'Sales Audit Complete',
            open_cases: isUnknownProductScenario ? 1 : 0,
            unexplained_variances: 0,
            detail: isUnknownProductScenario ? '1 product code needs review' : 'No open findings',
          },
          export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
          ready_to_close: Boolean(process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE),
          operational_close_ready: Boolean(process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE),
        },
      },
    ];
  }
  if (p === '/api/store-days/summary')
    if (process.env.UI_AUDIT_MULTI_STORE === '1')
      return {
        total: 2,
        by_status: { Open: 1, Closed: 1 },
        totals_stale: 0,
        unsigned_audit_versions: 1,
      };
    else
      return {
        total: 1,
        by_status: { Open: 1 },
        totals_stale: 0,
      };
  if (p === '/api/store-days/attention') {
    const businessDate = selectedSource?.business_date || '2026-10-01';
    const age = Math.max(
      0,
      Math.floor(
        (Date.parse('2026-12-03T00:00:00Z') - Date.parse(`${businessDate}T00:00:00Z`)) / 86400000
      )
    );
    return {
      business_date: '2026-12-02',
      expected_stores: 1,
      late_stores: [],
      late_total: 0,
      late_page: 1,
      late_page_size: 100,
      stuck_after_days: 1,
      stuck_store_days:
        age > 1
          ? [
              {
                store_id: demoStoreId,
                business_date: businessDate,
                status: 'Open',
                audit_version: demoAuditVersion,
                totals_stale: false,
                days_open: age,
                holding_back: ['Open audit cases', 'POS Day Close'],
              },
            ]
          : [],
      stuck_truncated: false,
    };
  }
  if (p === '/api/store-days/status-history')
    return {
      start_date: '',
      end_date: '',
      items: [],
      open_days: 0,
      not_audited_days: 0,
      not_loaded_days: 0,
      partially_loaded_days: 0,
    };
  if (/\/sequence-gaps$/.test(p) && process.env.UI_AUDIT_SEQUENCE_GAP_FLOW) {
    const dismissed = sequenceGapDecision?.decision === 'dismiss';
    return {
      summary: {
        active_gaps: dismissed ? 0 : 1,
        dismissed_gaps: dismissed ? 1 : 0,
        total_gaps: 1,
        observed_registers: 1,
        observed_numbers: 2,
        checked_registers: 1,
        uncheckable_registers: 0,
      },
      registers: [
        {
          register_id: 'R1',
          missing: dismissed ? [] : [51],
          count: dismissed ? 0 : 1,
          dismissed: dismissed
            ? [
                {
                  number: 51,
                  reason: sequenceGapDecision.reason,
                  actor: process.env.UI_AUDIT_USER || 'finance@example.test',
                  decided_at: '2026-12-03T10:00:00Z',
                },
              ]
            : [],
        },
      ],
      pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
    };
  }
  if (/\/sequence-gaps$/.test(p))
    return {
      summary: {
        active_gaps: 0,
        dismissed_gaps: 0,
        total_gaps: 0,
        observed_registers: 0,
        observed_numbers: 0,
        checked_registers: 0,
        uncheckable_registers: 0,
      },
      registers: [],
      pagination: { page: 1, page_size: 100, total: 0, pages: 1 },
    };
  if (/\/io-log$/.test(p))
    return {
      controls: demoControlRecords.map((record) => {
        const payload = record.payload || {};
        return {
          source_system: record.source === 'POSControl' ? 'POS' : record.source,
          source_record_id: record.source_record_id,
          delivery_id: payload.delivery_id || '',
          status: record.status,
          received_at: record.received_at || '2026-10-01T10:00:00Z',
          record_count:
            payload.order_count ?? payload.declared_count ?? payload.expected_count ?? null,
          received_count: payload.received_count ?? null,
          feed_status: payload.poll_status ?? null,
          amount: payload.order_total ?? payload.declared_total ?? null,
          currency: payload.currency || 'USD',
          refund_count: payload.refund_count ?? null,
          refund_amount: payload.refund_total ?? null,
        };
      }),
      imports: [],
      exports: [],
    };
  if (/\/status-history$/.test(p)) {
    const match = p.match(/^\/api\/store-days\/[^/]+\/([^/]+)\/status-history$/);
    const endDate = decodeURIComponent(match?.[1] || selectedSource?.business_date || '2026-10-01');
    const endTimestamp = Date.parse(`${endDate}T00:00:00Z`);
    const startDate = Number.isFinite(endTimestamp)
      ? new Date(endTimestamp - 6 * 86400000).toISOString().slice(0, 10)
      : endDate;
    const auditStatus = process.env.UI_AUDIT_SIGNOFF
      ? 'Audited'
      : demoTransactionCount === 0 || selectedSource?.exceptions?.length
        ? 'Unaudited'
        : 'Totaled';
    const item = {
      business_date: endDate,
      data_status: demoDataStatus,
      data_status_detail: demoIngestDetail,
      audit_status: auditStatus,
      not_loaded: demoDataStatus === 'Ready for Import',
      partially_loaded: demoDataStatus === 'Partially Loaded',
      not_audited: auditStatus !== 'Audited',
    };
    return {
      store_id: demoStoreId,
      business_date: endDate,
      start_date: startDate,
      end_date: endDate,
      items: [item],
      open_days: item.not_loaded ? 1 : 0,
      not_audited_days: item.not_audited ? 1 : 0,
      not_loaded_days: item.not_loaded ? 1 : 0,
      partially_loaded_days: item.partially_loaded ? 1 : 0,
    };
  }
  if (/\/error-history$/.test(p))
    return {
      start_date: '2026-09-25',
      end_date: selectedSource?.business_date || '2026-10-01',
      items: demoStoreDayErrors.map((error) => ({
        business_date: selectedSource?.business_date || '2026-10-01',
        code: error.code,
        occurrences: 1,
      })),
    };
  if (/\/errors$/.test(p))
    return {
      items: demoStoreDayErrors,
      total: demoStoreDayErrors.length,
      page: 1,
      page_size: 50,
      pages: 1,
    };
  if (p.startsWith('/api/store-days/')) {
    const reportedAuditVersion = currentDemoAuditVersion();
    const requestedAuditVersion = Number(new URL(url).searchParams.get('version'));
    const selectedAuditVersion =
      requestedAuditVersion > 0 ? requestedAuditVersion : reportedAuditVersion;
    const selectedVersionIsCurrent = selectedAuditVersion === reportedAuditVersion;
    const newlyOpenedDay =
      process.env.UI_AUDIT_OPEN_STORE_DAY &&
      openStoreDaySubmission &&
      p ===
        `/api/store-days/${openStoreDaySubmission.store_id}/${openStoreDaySubmission.business_date}`;
    if (newlyOpenedDay)
      return {
        store_day: {
          id: 'ui-audit-opened-day',
          store_id: openStoreDaySubmission.store_id,
          business_date: openStoreDaySubmission.business_date,
          status: 'Open',
          audit_version: 1,
          totals_stale: false,
        },
        selected_version: 1,
        versions: [1],
        close_blockers: [],
        closure_requests: [],
        evidence_overrides: [],
        totals: [],
        errors: [],
        cases: [],
        readiness: {
          ingest: { state: 'Awaiting data', transactions: 0, detail: 'No source data received' },
          source_boundary: { ready: false, detail: 'Awaiting source close event' },
          audit: {
            state: 'Not audited',
            overall_status: 'Sales Audit In Progress',
            open_cases: 0,
            unexplained_variances: 0,
            detail: 'Source data must arrive before the day can be audited',
          },
          export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
        },
        ready_to_close: false,
        operational_close_ready: false,
        data_quality: { state: 'Provisional', detail: 'Data completeness unconfirmed (No data)' },
        reopens: [],
        reopen_blocked_by: [],
        history: [],
      };
    const missingTenderLifecycleTotals = process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE
      ? [
          {
            id: 'ui-audit-sales-total',
            name: 'Sales',
            level: 'Store',
            calculated: '10.00',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-cash-total',
            name: 'CASH',
            level: 'Store',
            calculated: retotalCompleted ? '10.00' : '0.00',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-card-total',
            name: 'CARD',
            level: 'Store',
            calculated: '0.00',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
        ]
      : [];
    const retotalLifecycleTotals = process.env.UI_AUDIT_RETOTAL_FLOW
      ? [
          {
            id: 'ui-audit-sales-total',
            name: 'Sales',
            level: 'Store',
            calculated: retotalCompleted && selectedVersionIsCurrent ? '20.00' : '18.00',
            declared: '20.00',
            variance: retotalCompleted && selectedVersionIsCurrent ? '0.00' : '-2.00',
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-cash-total',
            name: 'CASH',
            level: 'Store',
            calculated: '8.00',
            declared: '8.00',
            variance: '0.00',
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-card-total',
            name: 'CARD',
            level: 'Store',
            calculated: retotalCompleted && selectedVersionIsCurrent ? '12.00' : '10.00',
            declared: '12.00',
            variance: retotalCompleted && selectedVersionIsCurrent ? '0.00' : '-2.00',
            currency: demoCurrency,
          },
        ]
      : [];
    const taxCorrectionLifecycleTotals = process.env.UI_AUDIT_TAX_CORRECTION_FLOW
      ? [
          {
            id: 'ui-audit-sales-total',
            name: 'Sales',
            level: 'Store',
            calculated: '107.50',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-tax-total',
            name: 'Tax',
            level: 'Store',
            calculated: retotalCompleted ? '7.50' : '2.50',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
          {
            id: 'ui-audit-net-sales-total',
            name: 'Net Sales',
            level: 'Store',
            calculated: '100.00',
            declared: null,
            variance: null,
            currency: demoCurrency,
          },
        ]
      : [];
    const storeDayTotalSeeds = storeDayAgentTraceFlow
      ? [
          {
            id: 'ui-audit-agent-net-sales',
            name: 'Net Sales',
            level: 'Store',
            calculated: '100.00',
            declared: '100.00',
            variance: '0.00',
            currency: 'USD',
          },
          {
            id: 'ui-audit-agent-transaction-count',
            name: 'Transaction count',
            level: 'Store',
            calculated: '5',
            declared: '5',
            variance: '0',
            currency: 'USD',
          },
        ]
      : (selectedSource?.store_day_totals || []).length
        ? selectedSource.store_day_totals
        : missingTenderLifecycleTotals.length
          ? missingTenderLifecycleTotals
          : taxCorrectionLifecycleTotals.length
            ? taxCorrectionLifecycleTotals
            : process.env.UI_AUDIT_SIGNOFF
              ? [
                  {
                    id: 'ui-audit-net-sales-total',
                    name: 'Net Sales',
                    level: 'Store',
                    calculated: '20.00',
                    declared: '20.00',
                    variance: '0.00',
                    currency: demoCurrency,
                  },
                  {
                    id: 'ui-audit-card-total',
                    name: 'Card',
                    level: 'Store',
                    calculated: '12.00',
                    declared: '12.00',
                    variance: '0.00',
                    currency: demoCurrency,
                  },
                  {
                    id: 'ui-audit-cash-total',
                    name: 'Cash',
                    level: 'Store',
                    calculated: '8.00',
                    declared: '8.00',
                    variance: '0.00',
                    currency: demoCurrency,
                  },
                ]
              : retotalLifecycleTotals;
    return {
      store_day: {
        id: 'demo-day',
        store_id: demoStoreId,
        business_date: '2026-10-01',
        status: storeDayAuditFailedAudit
          ? 'Closed'
          : storeDayAgentTraceFlow
            ? 'Auditing'
            : dayReopened
              ? 'Reopened'
              : closureApproved ||
                  automatedCloseFixture ||
                  process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
                  ((process.env.UI_AUDIT_REOPEN_FLOW ||
                    process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
                    process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
                    process.env.UI_AUDIT_TAX_CORRECTION_FLOW) &&
                    !process.env.UI_AUDIT_CLOSURE_APPROVAL)
                ? 'Closed'
                : 'Open',
        audit_version: reportedAuditVersion,
        totals_stale:
          storeDayAuditFailedAudit ||
          (Boolean(
            process.env.UI_AUDIT_RETOTAL_FLOW ||
            process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
            process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
            process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
            (process.env.UI_AUDIT_TAX_CORRECTION_FLOW && taxCorrectionApproved)
          ) &&
            !retotalCompleted),
      },
      selected_version: selectedAuditVersion,
      versions:
        process.env.UI_AUDIT_RETOTAL_FLOW && retotalCompleted
          ? [reportedAuditVersion - 1, reportedAuditVersion]
          : [reportedAuditVersion],
      close_blockers: [],
      agent_activity: storeDayAgentTraceFlow
        ? [
            {
              id: 'ui-audit-store-day-retotal',
              event_type: 'STORE_DAY_RETOTALED',
              actor: 'store-day-agent',
              step: 'Totals recalculated',
              outcome: 'Completed',
              occurred_at: '2026-10-01T10:02:00Z',
              audit_version: reportedAuditVersion,
              reason: 'Totals were missing or stale.',
              source_boundary: null,
              rule_name: null,
              total_name: null,
              comparison: null,
              threshold: null,
              threshold_currency: null,
              dimensions: [],
            },
            {
              id: 'ui-audit-store-day-rule-net-sales',
              event_type: 'STORE_DAY_RULE_EVALUATION',
              actor: 'store-day-rules',
              step: 'Audit rule: Net Sales',
              outcome: 'WithinThreshold',
              occurred_at: '2026-10-01T10:02:01Z',
              audit_version: reportedAuditVersion,
              reason: null,
              source_boundary: null,
              rule_name: 'Net Sales tolerance',
              total_name: 'Net Sales',
              comparison: 'ABS_GT',
              threshold: '1.00',
              threshold_currency: 'USD',
              dimensions: [{ dimension: 'Store', observed: '100.00', breached: false }],
            },
            {
              id: 'ui-audit-store-day-review',
              event_type: 'STORE_DAY_AGENT_REVIEW_REQUIRED',
              actor: 'store-day-agent',
              step: 'Agent review',
              outcome: 'Awaiting source boundary',
              occurred_at: '2026-10-01T10:02:02Z',
              audit_version: reportedAuditVersion,
              reason: 'Register R2 has not reported its close event.',
              source_boundary: 'Missing POS Day Close from register R2',
              rule_name: null,
              total_name: null,
              comparison: null,
              threshold: null,
              threshold_currency: null,
              dimensions: [],
            },
          ]
        : [],
      closure_requests: automatedCloseFixture
        ? [
            {
              id: 'ui-audit-agent-closure',
              requested_by: 'store-day-agent',
              evidence_basis:
                'Automatic operational close: POS Day Close event received; 1 transaction(s); totals version 1 current',
              status: 'Approved',
              reviewed_by: 'store-day-agent',
              reviewed_at: '2026-12-06T10:00:00Z',
              review_reason: null,
              created_at: '2026-12-06T10:00:00Z',
            },
          ]
        : closureRequestSubmission
          ? [
              {
                id: 'ui-audit-closure-request',
                requested_by:
                  closureRequestor || process.env.UI_AUDIT_USER || 'ui-audit@example.test',
                evidence_basis: closureRequestSubmission.evidence_basis,
                status: closureEverApproved ? 'Approved' : 'Pending',
                reviewed_by: closureEverApproved ? closureApprover : null,
                review_reason: null,
                created_at: '2026-12-03T10:00:00Z',
              },
            ]
          : process.env.UI_AUDIT_CLOSURE_APPROVAL && !process.env.UI_AUDIT_CLOSURE_REQUEST
            ? [
                {
                  id: 'ui-audit-closure-request',
                  requested_by: 'sales-auditor@example.test',
                  evidence_basis: 'POS day close received and current totals reviewed.',
                  status: closureEverApproved ? 'Approved' : 'Pending',
                  reviewed_by: closureEverApproved ? closureApprover : null,
                  review_reason: null,
                  created_at: '2026-12-03T10:00:00Z',
                },
              ]
            : [],
      evidence_overrides: [],
      totals: process.env.UI_AUDIT_SIGNOFF
        ? storeDayTotalSeeds.map((total) => ({
            id: total.id,
            version: retotalCompleted
              ? selectedAuditVersion
              : total.audit_version || demoAuditVersion,
            name: total.name,
            level: total.level || 'Store',
            dimension: total.dimension || null,
            calculated_amount: total.calculated,
            declared_amount: total.calculated,
            variance_amount: '0.00',
            currency: total.currency || demoCurrency,
            outcome: 'Balanced',
            resolved: true,
            tolerance: '0.00',
            explanation: null,
            data_quality: 'Final',
          }))
        : process.env.UI_AUDIT_MIXED_CURRENCY
          ? [
              {
                id: 'usd',
                version: 1,
                name: 'USD variance',
                level: 'Store',
                dimension: null,
                calculated_amount: '100',
                declared_amount: '80',
                variance_amount: '20',
                currency: 'USD',
                outcome: 'Needs reason',
                resolved: false,
                tolerance: null,
                explanation: null,
                data_quality: 'Final',
              },
              {
                id: 'jpy',
                version: 1,
                name: 'JPY variance',
                level: 'Store',
                dimension: null,
                calculated_amount: '5000',
                declared_amount: '4000',
                variance_amount: '1000',
                currency: 'JPY',
                outcome: 'Needs reason',
                resolved: false,
                tolerance: null,
                explanation: null,
                data_quality: 'Final',
              },
            ]
          : storeDayTotalSeeds.map((total) => ({
              id: total.id,
              version: retotalCompleted
                ? selectedAuditVersion
                : total.audit_version || demoAuditVersion,
              name: total.name,
              category: total.category || null,
              level: total.level || 'Store',
              dimension: total.dimension || null,
              calculated_amount: total.calculated,
              declared_amount: total.declared,
              variance_amount: total.variance,
              currency: total.currency || demoCurrency,
              outcome:
                varianceExplanationSubmission?.total_id === total.id
                  ? 'Explained'
                  : total.declared == null
                    ? 'Not compared'
                    : Math.abs(Number(total.variance || 0)) > 0.01
                      ? 'Needs reason'
                      : 'Balanced',
              resolved: varianceExplanationSubmission?.total_id === total.id,
              tolerance: null,
              explanation:
                varianceExplanationSubmission?.total_id === total.id
                  ? {
                      id: 'ui-audit-variance-explanation',
                      audit_version: retotalCompleted
                        ? reportedAuditVersion
                        : total.audit_version || demoAuditVersion,
                      variance_amount: total.variance,
                      outcome: 'Explained',
                      reason: varianceExplanationSubmission.reason,
                      case_id: varianceExplanationSubmission.case_id,
                      correction_id: varianceExplanationSubmission.correction_id,
                      explained_by: process.env.UI_AUDIT_USER || 'ui-audit@example.test',
                      created_at: '2026-12-03T10:00:00Z',
                    }
                  : null,
              data_quality: selectedActivity?.scenario?.includes('stale')
                ? 'Stale'
                : demoDataQuality,
            })),
      errors:
        isUnknownProductScenario && !process.env.UI_AUDIT_SIGNOFF ? [demoUnknownProductError] : [],
      cases:
        storeDayAgentTraceFlow || process.env.UI_AUDIT_SIGNOFF
          ? []
          : process.env.UI_AUDIT_MIXED_CURRENCY
            ? [
                {
                  id: 'case-eur',
                  case_number: 'CASE-EUR',
                  case_type: 'Variance',
                  status: 'Open',
                  exposure: '12.00',
                  currency: 'EUR',
                },
                {
                  id: 'case-unknown',
                  case_number: 'CASE-UNKNOWN',
                  case_type: 'Variance',
                  status: 'Open',
                  exposure: '3.00',
                  currency: null,
                },
              ]
            : selectedSource?.exceptions?.length
              ? [demoScenarioCase]
              : [],
      readiness: {
        ingest: storeDayAgentTraceFlow
          ? {
              state: 'Complete',
              transactions: 5,
              detail: 'All five POS transactions match the $100.00 control total.',
            }
          : {
              state: demoIngestState,
              transactions: demoTransactionCount,
              detail: demoIngestDetail,
            },
        source_boundary: process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE
          ? { ready: true, detail: 'POS Day Close event received' }
          : storeDayAgentTraceFlow
            ? { ready: false, detail: 'Missing POS Day Close from register R2' }
            : demoSourceBoundaryReady
              ? { ready: true, detail: 'POS Day Close event received' }
              : { ready: false, detail: 'Awaiting source close event' },
        audit: storeDayAuditFailedAudit
          ? {
              state: 'Needs review',
              audit_status: 'Audit Failed',
              audit_failed: true,
              overall_status: 'Audit Failed',
              open_cases: 1,
              unexplained_variances: 0,
              detail:
                'An audit job failed; Audit job failed (AuditRulesUnavailable); 1 open case(s)',
            }
          : storeDayAgentTraceFlow
            ? {
                state: 'Clean',
                audit_status: 'Audited',
                overall_status: 'Sales Audit Complete',
                open_cases: 0,
                unexplained_variances: 0,
                audited: true,
                detail: 'No open errors or unexplained variances',
              }
            : process.env.UI_AUDIT_SIGNOFF
              ? {
                  state: 'Clean',
                  audit_status: 'Audited',
                  overall_status: 'Sales Audit Complete',
                  open_cases: 0,
                  unexplained_variances: 0,
                  audited: true,
                  detail: 'No open errors or unexplained variances',
                }
              : process.env.UI_AUDIT_MIXED_CURRENCY
                ? {
                    state: 'Needs review',
                    open_cases: 2,
                    unexplained_variances: 2,
                    detail: '2 variances need an explanation',
                  }
                : isExactDuplicateResolvedDemo
                  ? {
                      state: 'Clean',
                      audit_status: 'Audited',
                      overall_status: 'Sales Audit Complete',
                      open_cases: 0,
                      unexplained_variances: 0,
                      detail:
                        'Exact duplicate copy excluded; retained sale is included in current totals',
                    }
                  : selectedSource?.exceptions?.length
                    ? {
                        state: 'Needs review',
                        audit_status: 'Unaudited',
                        overall_status: 'Sales Audit In Progress',
                        open_cases: selectedSource.exceptions.length,
                        unexplained_variances: 0,
                        detail: isUnknownProductScenario
                          ? '1 product code needs review'
                          : selectedSource.exceptions.length === 1
                            ? '1 case needs review'
                            : `${selectedSource.exceptions.length} cases need review`,
                      }
                    : {
                        state: 'Clean',
                        open_cases: 0,
                        unexplained_variances: 0,
                        detail: 'No open findings',
                      },
        export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
        ready_to_close:
          (process.env.UI_AUDIT_CLOSE_READY === '1' ||
            Boolean(process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE)) &&
          !closureApproved &&
          !automatedCloseFixture,
        operational_close_ready:
          (process.env.UI_AUDIT_CLOSE_READY === '1' ||
            Boolean(process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE)) &&
          !closureApproved &&
          !automatedCloseFixture,
      },
      data_quality: storeDayAgentTraceFlow
        ? {
            state: 'Provisional',
            detail: 'Transaction data is complete; POS Day Close is missing for register R2.',
          }
        : {
            state: demoDataQuality,
            detail:
              demoDataQuality === 'Final'
                ? 'Source controls are reconciled'
                : `Data completeness unconfirmed (${demoIngestState})`,
          },
      reopens: dayReopened
        ? [
            {
              id: 'ui-audit-reopen',
              reopened_by: activeUiAuditUser,
              reopened_at: '2026-12-05T10:30:00Z',
              reason: reopenSubmission?.rationale,
              closed_by: closureApprover || 'finance.original-closer',
              closed_at: '2026-12-05T09:30:00Z',
              audit_version: reportedAuditVersion,
            },
          ]
        : [],
      reopen_blocked_by: [],
      history:
        retotalCompleted && retotalSubmission?.reason
          ? [
              {
                id: 'ui-audit-retotal-event',
                event_type: 'STORE_DAY_RETOTALED',
                actor: process.env.UI_AUDIT_USER || 'ui-audit@example.test',
                description: `Store day ${demoStoreId}/${selectedSource.business_date} re-totaled (version ${reportedAuditVersion}): ${retotalSubmission.reason}`,
                created_at: '2026-12-06T10:00:00Z',
              },
            ]
          : [],
    };
  }
  if (p === '/api/total-history') {
    const query = new URL(url).searchParams;
    const historyTotals =
      process.env.UI_AUDIT_ONE_SOURCE_TOTAL === '1'
        ? [
            {
              name: 'POS Control Declared',
              level: 'Store',
              calculated: '0.00',
              declared: '100.00',
              variance: null,
              comparison_status: 'MISSING_CALCULATED',
              currency: 'USD',
            },
            {
              name: 'Net Sales',
              level: 'Store',
              calculated: '100.00',
              declared: null,
              variance: null,
              comparison_status: 'MISSING_DECLARED',
              currency: 'USD',
            },
          ]
        : totalAuditTrailFlow
          ? [
              {
                name: 'Sales',
                level: 'Store',
                calculated: '100.00',
                declared: '100.00',
                variance: '0.00',
                previous_amount: '90.00',
                change_amount: '10.00',
                currency: 'USD',
                audit_version: 2,
                definition_revision: missingDefinitionRevisionFlow ? null : 3,
                previous_definition_revision: 2,
                recalculated_by: 'Finance Reviewer',
                recalculated_at: '2026-10-01T10:00:01Z',
                recalculation_reason: 'Late source feed was applied',
              },
            ]
          : process.env.UI_AUDIT_RETOTAL_FLOW && retotalCompleted
            ? [
                {
                  name: 'Sales',
                  level: 'Store',
                  calculated: '20.00',
                  declared: '20.00',
                  variance: '0.00',
                  previous_amount: '18.00',
                  change_amount: '2.00',
                  currency: demoCurrency,
                },
                {
                  name: 'CASH',
                  level: 'Store',
                  calculated: '8.00',
                  declared: '8.00',
                  variance: '0.00',
                  previous_amount: '8.00',
                  change_amount: '0.00',
                  currency: demoCurrency,
                },
                {
                  name: 'CARD',
                  level: 'Store',
                  calculated: '12.00',
                  declared: '12.00',
                  variance: '0.00',
                  previous_amount: '10.00',
                  change_amount: '2.00',
                  currency: demoCurrency,
                },
              ]
            : selectedSource?.store_day_totals || [];
    const rows = historyTotals.map((total) => {
      const version = retotalCompleted
        ? currentDemoAuditVersion()
        : Number(total.audit_version) || demoAuditVersion;
      return {
        store_id: demoStoreId,
        business_date: selectedSource.business_date,
        store_day_status: 'Open',
        current_version: version,
        version,
        total_name: total.name,
        reporting_category: total.reporting_category || 'Miscellaneous',
        level: total.level || 'Store',
        dimension: total.dimension || null,
        rollup_key: total.rollup_key || null,
        currency: total.currency || demoCurrency,
        calculated_amount: total.calculated,
        declared_amount: total.declared ?? null,
        variance_amount:
          process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1'
            ? null
            : (total.variance ?? null),
        comparison_status:
          process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1'
            ? 'MISSING_CALCULATED'
            : (total.comparison_status ?? null),
        previous_amount: total.previous_amount ?? null,
        change_amount:
          process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1'
            ? null
            : (total.change_amount ?? null),
        definition_revision:
          total.definition_revision === undefined ? 1 : total.definition_revision,
        previous_definition_revision: total.previous_definition_revision ?? null,
        created_at:
          total.created_at ||
          selectedTransaction?.received_at ||
          `${selectedSource.business_date}T00:00:00Z`,
        recalculated_by: totalAuditTrailFlow
          ? total.recalculated_by
          : retotalCompleted
            ? process.env.UI_AUDIT_USER || 'ui-audit@example.test'
            : null,
        recalculated_at: totalAuditTrailFlow
          ? total.recalculated_at
          : retotalCompleted
            ? '2026-12-06T10:00:00Z'
            : null,
        recalculation_event: totalAuditTrailFlow
          ? 'STORE_DAY_RETOTALED'
          : retotalCompleted
            ? 'STORE_DAY_RETOTALED'
            : null,
        recalculation_description: totalAuditTrailFlow
          ? `Store day ${demoStoreId}/${selectedSource.business_date} re-totaled (version ${version})`
          : retotalCompleted
            ? `Store day ${demoStoreId}/${selectedSource.business_date} re-totaled (version ${version})`
            : null,
        recalculation_reason: totalAuditTrailFlow
          ? total.recalculation_reason
          : retotalCompleted
            ? retotalSubmission?.reason || null
            : null,
      };
    });
    const matching = rows.filter(
      (row) =>
        (!query.get('store_id') || row.store_id === query.get('store_id')) &&
        (!query.get('date_from') || row.business_date >= query.get('date_from')) &&
        (!query.get('date_to') || row.business_date <= query.get('date_to')) &&
        (!query.get('total_name') || row.total_name === query.get('total_name')) &&
        (!query.get('level') || row.level === query.get('level')) &&
        (!query.get('dimension') || row.dimension === query.get('dimension')) &&
        (!query.get('min_version') || row.version >= Number(query.get('min_version')))
    );
    return {
      items: matching,
      total: matching.length,
      pages: 1,
      page: 1,
      page_size: 50,
    };
  }
  if (p === '/api/misc-totals') {
    const urlQuery = new URL(url).searchParams;
    const rows = (selectedSource?.store_day_totals || [])
      .filter((total) => total.category === 'Miscellaneous')
      .map((total) => ({
        store_id: demoStoreId,
        business_date: selectedSource.business_date,
        store_day_status: 'Open',
        totals_stale: Boolean(total.totals_stale),
        version: Number(total.audit_version) || demoAuditVersion,
        total_name: total.name,
        reporting_category: total.reporting_category || 'Miscellaneous',
        level: total.level || 'Store',
        dimension: total.dimension || null,
        rollup_key: total.rollup_key || null,
        currency: total.currency || demoCurrency,
        calculated_amount: total.calculated,
        declared_amount: total.declared ?? null,
        variance_amount: total.variance ?? null,
        definition_revision: total.definition_revision || 1,
      }));
    const matching = rows.filter((row) => {
      const query = (urlQuery.get('q') || '').toLowerCase();
      return (
        (!urlQuery.get('store_id') || row.store_id === urlQuery.get('store_id')) &&
        (!urlQuery.get('date_from') || row.business_date >= urlQuery.get('date_from')) &&
        (!urlQuery.get('date_to') || row.business_date <= urlQuery.get('date_to')) &&
        (!query ||
          `${row.total_name} ${row.reporting_category || ''} ${row.dimension || ''} ${row.rollup_key || ''}`
            .toLowerCase()
            .includes(query))
      );
    });
    return {
      items: matching,
      total: matching.length,
      store_days: matching.length ? 1 : 0,
      stale_store_days: matching.some((row) => row.totals_stale) ? 1 : 0,
      page: 1,
      page_size: 50,
      pages: matching.length ? 1 : 0,
    };
  }
  if (p === '/api/transactions/facets')
    return {
      stores: [],
      sources: [],
      types: [],
      tenders: [],
      statuses: [],
      detail_statuses: [],
      date_min: null,
      date_max: null,
    };
  if (p === '/api/transactions') {
    const transaction = selectedTransaction;
    if (!transaction) return { ...page, by_status: {}, net_amount: '0.00' };
    return {
      items: [
        {
          id: transaction.transaction_id,
          business_date: selectedSource.business_date,
          event_timestamp: transaction.received_at,
          store_id: selectedSource.store_id || selectedSource.storeId || 'STORE-101',
          register_id: 'R1',
          cashier_id: null,
          salesperson_id: null,
          source_system: transaction.source,
          source_record_id: transaction.source_record_id,
          transaction_type: transaction.type,
          tender_type:
            transaction.tenders?.[0]?.tender_type || transaction.tenders?.[0]?.type || null,
          tender_types: [
            ...new Set(
              (transaction.tenders || [])
                .map((tender) => tender.tender_type || tender.type)
                .filter(Boolean)
            ),
          ],
          payment_reference: transaction.payment_reference || null,
          amount: transaction.amount,
          currency: currencyOverride || transaction.currency,
          reconciliation_status:
            process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
            returnLineageFixture ||
            transactionRegisterFlow ||
            giftCardTenderFixture ||
            loyaltyRedemptionFixture
              ? 'Matched'
              : 'Exception',
          item_count: transaction.lines?.length ?? 0,
          detail_status: transaction.lines?.length ? 'Balanced' : 'No detail',
          original_reference:
            transaction.original_reference ||
            transaction.source_payload?.original_reference ||
            null,
        },
      ],
      total: 1,
      page: 1,
      pages: 1,
      by_status:
        process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
        returnLineageFixture ||
        transactionRegisterFlow ||
        giftCardTenderFixture ||
        loyaltyRedemptionFixture
          ? { Matched: 1 }
          : { Exception: 1 },
      net_amount: transaction.amount,
    };
  }
  if (/^\/api\/transactions\/[^/]+\/changes$/.test(p))
    return { currency: 'USD', truncated: false, changes: [] };
  if (
    process.env.UI_AUDIT_INVALID_TAX_AMOUNT &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}/tax-lines`
  ) {
    return {
      items: (selectedTransaction.taxes || []).map((tax, index) => ({
        id: tax.id || `ui-audit-tax-row-${index + 1}`,
        tax_code: tax.tax_code,
        tax_name: tax.tax_name,
        rate: tax.rate,
        taxable_amount: tax.taxable_amount,
        tax_amount: tax.tax_amount,
      })),
    };
  }
  if (
    (process.env.UI_AUDIT_CORRECTION_FLOW ||
      process.env.UI_AUDIT_PRODUCT_CORRECTION_FLOW ||
      process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
      process.env.UI_AUDIT_ITEM_ADDITION_PREVIEW) &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}/item-lines`
  ) {
    return { items: selectedTransaction.lines || [], truncated: false };
  }
  if (
    process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}/tender-lines`
  ) {
    return { items: [], truncated: false };
  }
  if (
    (tenderAmountCorrectionFlow || giftCardTenderFixture || loyaltyRedemptionFixture) &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}/tender-lines`
  ) {
    return {
      items: (selectedTransaction.tenders || []).map((tender, index) => ({
        id: `tender-row-${index + 1}`,
        tender_type: tender.tender_type || tender.type,
        amount: tender.amount,
        reference: tender.reference || null,
        authorization: tender.authorization || null,
      })),
      truncated: false,
    };
  }
  if (
    (process.env.UI_AUDIT_AGENT_PROPOSALS ||
      process.env.UI_AUDIT_CASE_ID ||
      process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
      tenderAmountCorrectionFlow ||
      returnLineageFixture ||
      exchangeComponentsFixture ||
      zeroValueTransactionFixture ||
      negativeSalePriceFixture ||
      itemDiscountOverageFixture ||
      giftCardTenderFixture ||
      loyaltyRedemptionFixture ||
      transactionRegisterFlow) &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}/lines`
  ) {
    const lines = selectedTransaction.lines || [];
    const params = new URL(url).searchParams;
    const offset = Number(params.get('offset') || 0);
    const limit = Number(params.get('limit') || 50);
    return {
      items: lines.slice(offset, offset + limit).map((line) => ({
        line_no: line.line_no,
        item_code: line.item_code,
        description: line.description || null,
        quantity: line.quantity,
        unit_price: line.unit_price,
        original_unit_price: line.original_unit_price || null,
        price_override_reason: null,
        source_attributes: line.source_attributes || null,
        gross_amount: line.gross_amount,
        tax_code: line.tax_code || null,
        tax_rate: line.tax_rate || '0',
        tax_amount: line.tax_amount || '0',
        discount_amount: line.discount_amount || '0',
        return_reason: null,
      })),
      total: lines.length,
      counts: { all: lines.length, discounted: 0, price_override: 0, returned: 0 },
    };
  }
  if (/^\/api\/transactions\/[^/]+\/comments$/.test(p)) return { items: [], has_more: false };
  if (/^\/api\/transactions\/[^/]+\/audit-trail$/.test(p))
    return { items: [], total: 0, page: 1, page_size: 25, pages: 0 };
  if (
    (process.env.UI_AUDIT_AGENT_PROPOSALS ||
      process.env.UI_AUDIT_CASE_ID ||
      process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
      tenderAmountCorrectionFlow ||
      returnLineageFixture ||
      exchangeComponentsFixture ||
      zeroValueTransactionFixture ||
      negativeSalePriceFixture ||
      itemDiscountOverageFixture ||
      giftCardTenderFixture ||
      loyaltyRedemptionFixture ||
      transactionRegisterFlow) &&
    selectedTransaction &&
    p === `/api/transactions/${selectedTransaction.transaction_id}`
  ) {
    const returns = (() => {
      if (selectedTransaction.type !== 'Return') return null;
      const transactions = selectedSource?.transactions || [];
      const selectedIndex = transactions.findIndex(
        (transaction) => transaction.transaction_id === selectedTransaction.transaction_id
      );
      const originalReference =
        selectedTransaction.source_payload?.original_reference ||
        selectedTransaction.original_reference ||
        null;
      const original = transactions.find(
        (transaction) =>
          transaction.type === 'Sale' &&
          (transaction.payment_reference === originalReference ||
            transaction.source_payload?.receipt_id === originalReference)
      );
      const priorReturns = transactions
        .slice(0, selectedIndex)
        .filter((transaction) => transaction.type === 'Return');
      const items = (selectedTransaction.lines || []).map((line) => {
        const soldLine = original?.lines?.find((item) => item.item_code === line.item_code);
        const alreadyReturned = priorReturns
          .flatMap((transaction) => transaction.lines || [])
          .filter((item) => item.item_code === line.item_code)
          .reduce((sum, item) => sum + Math.abs(Number(item.quantity || 0)), 0);
        const returnedNow = Math.abs(Number(line.quantity || 0));
        const soldQuantity = soldLine ? Math.abs(Number(soldLine.quantity || 0)) : null;
        const overReturned =
          soldQuantity !== null && alreadyReturned + returnedNow > soldQuantity + 0.000001;
        return {
          item_code: line.item_code,
          description: line.description || null,
          returned_qty: String(returnedNow),
          sold_qty: soldLine ? String(soldQuantity) : null,
          already_returned_qty: String(alreadyReturned),
          reason: null,
          over_returned: overReturned,
        };
      });
      return {
        is_return: true,
        original_reference: originalReference,
        cross_store_candidates: returnCrossStoreCandidate
          ? [
              {
                id: 'DEMO-TX-CROSS-STORE-SALE-001',
                store_id: 'DEMO-OTHER-STORE-1',
                business_date: '2026-09-30',
                amount: '12.50',
                currency: 'USD',
                source_record_id: 'SALE-CROSS-STORE',
              },
            ]
          : [],
        cross_store_candidates_truncated: false,
        original: original
          ? {
              id: original.transaction_id,
              business_date: original.business_date || selectedSource.business_date,
              amount: original.amount,
              currency: original.currency,
              source_record_id: original.source_record_id,
            }
          : null,
        items,
        items_total: items.length,
        items_truncated: false,
        over_returned: items.some((item) => item.over_returned),
      };
    })();
    const lines = selectedTransaction.lines || [];
    const discounts = selectedTransaction.discounts || [];
    const taxes = selectedTransaction.taxes || [];
    const tenders = selectedTransaction.tenders || [];
    const gross = lines.reduce((sum, line) => sum + Number(line.gross_amount || 0), 0);
    const discountTotal = discounts.reduce(
      (sum, discount) => sum + Number(discount.amount || 0),
      0
    );
    const taxTotal = lines.length
      ? lines.reduce((sum, line) => sum + Number(line.tax_amount || 0), 0)
      : taxes.reduce((sum, tax) => sum + Number(tax.tax_amount || 0), 0);
    const tendered = tenders.reduce((sum, tender) => sum + Number(tender.amount || 0), 0);
    const expectedTotal = gross - discountTotal + taxTotal;
    const totalVariance = lines.length
      ? expectedTotal - Number(selectedTransaction.amount || 0)
      : null;
    const tenderVariance = tenders.length
      ? tendered - Number(selectedTransaction.amount || 0)
      : null;
    const hasDetail = lines.length > 0 || tenders.length > 0;
    const detailStatus = !hasDetail
      ? 'No detail'
      : Math.abs(totalVariance || 0) > 0.01 || Math.abs(tenderVariance || 0) > 0.01
        ? 'Unbalanced'
        : 'Balanced';
    return {
      id: selectedTransaction.transaction_id,
      business_date: selectedSource.business_date,
      store_id: demoStoreId,
      store_day_status:
        process.env.UI_AUDIT_REAUDIT_UNCHANGED ||
        process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW
          ? dayReopened
            ? 'Reopened'
            : 'Closed'
          : 'Open',
      source_system: selectedTransaction.source,
      transaction_type: selectedTransaction.type,
      transaction_number:
        selectedTransaction.transaction_number ||
        selectedTransaction.source_payload?.transaction_number ||
        null,
      amount: selectedTransaction.amount,
      reconciliation_status:
        selectedTransaction.reconciliation_status ||
        (process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE || process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE
          ? productAuditRefreshed
            ? 'Matched'
            : 'Exception'
          : process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
              zeroValueTransactionFixture ||
              giftCardTenderFixture ||
              loyaltyRedemptionFixture ||
              returnLineageFixture ||
              transactionRegisterFlow
            ? 'Matched'
            : 'Exception'),
      payment_reference: selectedTransaction.payment_reference || null,
      cases:
        exchangeComponentsFixture ||
        zeroValueTransactionFixture ||
        giftCardTenderFixture ||
        loyaltyRedemptionFixture ||
        process.env.UI_AUDIT_BALANCED_SPLIT_TENDER ||
        transactionRegisterFlow ||
        (returnLineageFixture && !returnReferenceRequired && !returnWithoutLocatedSale)
          ? []
          : returnReferenceRequired
            ? [
                {
                  id: demoCaseId,
                  case_number: 'DEMO-RETURN-REF-001',
                  case_type: 'Return reference required',
                  status: 'Open',
                  link: 'raised from this transaction',
                },
              ]
            : returnWithoutLocatedSale
              ? [
                  {
                    id: demoCaseId,
                    case_number: 'DEMO-RETURN-LINK-001',
                    case_type: 'Return sale link unresolved',
                    status: 'Open',
                    link: 'raised from this transaction',
                  },
                ]
              : process.env.UI_AUDIT_TRANSACTION_CASE_CONTEXT === '1'
                ? [
                    {
                      id: demoCaseId,
                      case_number: selectedActivity?.case_number || 'DEMO-CASE',
                      case_type: 'Product not found',
                      status: 'Open',
                      link: 'raised from this transaction',
                    },
                    ...Array.from({ length: 15 }, (_, index) => ({
                      id: `${demoCaseId}-day-${index + 1}`,
                      case_number: `DEMO-DAY-${String(index + 1).padStart(3, '0')}`,
                      case_type: 'Store Day audit finding',
                      status: index % 2 ? 'Resolved' : 'Open',
                      link: 'same store and day',
                    })),
                  ]
                : process.env.UI_AUDIT_MULTI_EXCEPTION_TRANSACTION === '1'
                  ? [
                      {
                        id: demoCaseId,
                        case_number: selectedActivity?.case_number || 'DEMO-CASE',
                        case_type: displayCaseType,
                        status: multiExceptionBaseResolved ? 'Resolved' : 'Open',
                        link: 'raised from this transaction',
                      },
                      {
                        id: `${demoCaseId}-tender`,
                        case_number: 'DEMO-TENDER-CASE',
                        case_type: 'Tender not found',
                        status: 'Open',
                        link: 'raised from this transaction',
                      },
                    ]
                  : [
                      {
                        id: demoCaseId,
                        case_number: selectedActivity?.case_number || 'DEMO-CASE',
                        case_type: displayCaseType,
                        status: 'Open',
                        link: 'raised from this transaction',
                      },
                    ],
      cases_truncated: false,
      errors:
        demoTransactionError && process.env.UI_AUDIT_MULTI_EXCEPTION_TRANSACTION === '1'
          ? [
              {
                ...demoTransactionError,
                case_status: multiExceptionBaseResolved ? 'Resolved' : 'Open',
                status: multiExceptionBaseResolved ? 'Resolved' : 'Open',
                close_impact: multiExceptionBaseResolved ? 'No' : 'Yes',
              },
              {
                id: `${demoCaseId}-tender-error`,
                code: 'TENDER_NOT_FOUND',
                family: 'Tender',
                detection_origin: 'Sales audit',
                detection_rule_id: 'DEMO-TENDER_NOT_FOUND',
                detection_rule_name: 'Tender not found',
                severity: 'High',
                confidence: 'High',
                close_impact: 'Yes',
                amount: demoAmount,
                case_id: `${demoCaseId}-tender`,
                case_number: 'DEMO-TENDER-CASE',
                case_status: 'Open',
                status: 'Open',
              },
            ]
          : demoTransactionError
            ? [demoTransactionError]
            : [],
      errors_truncated: false,
      linked_transactions: process.env.UI_AUDIT_BALANCED_SPLIT_TENDER
        ? [
            {
              id: 'DEMO-PROC-SPLIT-001',
              source_system: 'Processor',
              transaction_type: 'Capture',
              amount: '12.00',
              currency: 'USD',
              reconciliation_status: 'Matched',
              business_date: selectedSource.business_date,
            },
          ]
        : [],
      adjustments: [],
      adjustments_truncated: false,
      detail: {
        status: detailStatus,
        line_count: lines.length,
        lines_truncated: false,
        lines: lines.map((line) => ({
          line_no: line.line_no,
          item_code: line.item_code,
          description: line.description || null,
          quantity: Number(line.quantity),
          unit_price: line.unit_price,
          original_unit_price: line.original_unit_price || null,
          price_override_reason: null,
          source_attributes: line.source_attributes || null,
          gross_amount: line.gross_amount,
          tax_code: line.tax_code || null,
          tax_rate: line.tax_rate || '0',
          tax_amount: line.tax_amount || '0',
          discount_amount: line.discount_amount || '0',
          return_reason: null,
        })),
        discount_count: discounts.length,
        discounts_truncated: false,
        discounts: discounts.map((discount) => ({
          id: discount.id || `demo-discount-${discount.line_no || 0}`,
          kind: discount.kind,
          code: discount.code || null,
          description: discount.description || null,
          line_no: discount.line_no ?? null,
          amount: discount.amount,
        })),
        tax_count: taxes.length,
        taxes_truncated: false,
        taxes: taxes.map((tax, index) => ({
          id: tax.id || `demo-tax-${index + 1}`,
          tax_code: tax.tax_code,
          tax_name: tax.tax_name,
          rate: tax.rate,
          taxable_amount: tax.taxable_amount,
          tax_amount: tax.tax_amount,
        })),
        tender_count: tenders.length,
        tenders_truncated: false,
        tenders: tenders.map((tender) => ({
          tender_type: tender.tender_type || tender.type,
          amount: tender.amount,
          reference: tender.reference || null,
          authorization: tender.authorization || null,
          source_attributes: tender.source_attributes || null,
        })),
        totals: hasDetail
          ? {
              gross: gross.toFixed(2),
              discounts: discountTotal.toFixed(2),
              tax: taxTotal.toFixed(2),
              net: (gross - discountTotal).toFixed(2),
              expected_total: expectedTotal.toFixed(2),
              tendered: tendered.toFixed(2),
            }
          : null,
        total_variance: totalVariance?.toFixed(2) ?? null,
        tender_variance: tenderVariance?.toFixed(2) ?? null,
      },
      returns,
      ...(exchangeComponentsFixture
        ? {
            exchange_group: {
              source_transaction_group_id: 'POS-EVENT-EXCHANGE',
              components: selectedSource.transactions
                .filter(
                  (component) =>
                    component.source_payload?.transaction_group_id === 'POS-EVENT-EXCHANGE'
                )
                .map((component) => ({
                  id: component.transaction_id,
                  transaction_type: component.type,
                  amount: component.amount,
                  currency: component.currency,
                  source_record_id: component.source_record_id,
                  tenders: (component.tenders || []).map((tender) => ({
                    type: tender.tender_type || tender.type,
                    amount: tender.amount,
                  })),
                })),
            },
          }
        : {}),
      reference_field_definitions: selectedSource.reference_field_definitions || [],
      customer_attributes: selectedTransaction.customer_attributes || null,
      event_timestamp: selectedTransaction.received_at,
      processing_timestamp: selectedTransaction.received_at,
      register_id: null,
      tender_type: null,
      currency: selectedTransaction.currency,
      settlement_reference: selectedTransaction.settlement_reference || null,
      settlement_date: selectedTransaction.settlement_date || '',
      transaction_subtype: null,
      channel_id: '',
      quantity:
        selectedTransaction.quantity ??
        (lines.length > 0
          ? lines.reduce((sum, line) => sum + Number(line.quantity || 0), 0)
          : null),
      source_lineage: sourceLineageFor(selectedTransaction),
      disposition: selectedTransaction.source_status,
      paid_out_details: {},
      source_record_id: selectedTransaction.source_record_id,
      source: {
        source_system: selectedTransaction.source,
        source_record_id: selectedTransaction.source_record_id,
        source_version: '1',
        delivery_id: 'demo-delivery',
        status: selectedTransaction.source_status,
        received_at: selectedTransaction.received_at,
        source_event_time: selectedTransaction.received_at,
        payload_hash: 'demo-payload-hash',
        quarantine_reason: null,
        payload: {
          text: JSON.stringify(selectedTransaction.source_payload || {}),
          truncated: false,
        },
      },
    };
  }
  if (/^\/api\/transactions\/[^/]+$/.test(p))
    return {
      id: decodeURIComponent(p.split('/').at(-1)),
      business_date: '2026-10-01',
      store_id: demoStoreId,
      source_system: 'POS',
      transaction_type: 'Sale',
      amount: '12.50',
      reconciliation_status: 'Matched',
      payment_reference: 'DEMO-REF',
      cases: [],
      cases_truncated: false,
      errors: [],
      errors_truncated: false,
      linked_transactions: [],
      adjustments: [],
      detail: {
        status: 'No detail',
        line_count: 0,
        lines_truncated: false,
        lines: [],
        discount_count: 0,
        discounts_truncated: false,
        discounts: [],
        tax_count: 0,
        taxes_truncated: false,
        taxes: [],
        tender_count: 0,
        tenders_truncated: false,
        tenders: [],
        totals: null,
        total_variance: null,
        tender_variance: null,
      },
      returns: null,
      reference_field_definitions: [],
      event_timestamp: '2026-10-01T10:00:00Z',
      processing_timestamp: '2026-10-01T10:00:05Z',
      register_id: 'R1',
      tender_type: 'Card',
      currency: 'USD',
      settlement_reference: null,
      settlement_date: '2026-10-01',
      transaction_subtype: null,
      channel_id: '',
      quantity: null,
      source_lineage: '',
      disposition: '',
      paid_out_details: {},
      source_record_id: null,
      source: null,
    };
  if (
    p === '/api/me/saved-views/store_days' ||
    p === '/api/me/saved-views/transactions' ||
    p === '/api/me/saved-views/action_center'
  )
    return { views: [] };
  if (p.endsWith('/summary') || p.endsWith('/status-history')) return {};
  return [];
}

(async () => {
  fs.mkdirSync(path.join(OUTPUT, 'screens'), { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext();
  let apiCalls = [];
  let casePackRetryRequests = 0;
  let casePackRetryEnabled = false;
  let failedAuditJobRetryCount = 0;
  let registerCorrectionRequest = null;
  let unauthenticated = false;
  await context.route('**/api/**', (route) => {
    const requestUrl = new URL(route.request().url());
    apiCalls.push(`${route.request().method()} ${requestUrl.pathname}${requestUrl.search}`);
    if (requestUrl.pathname === '/api/admin/config' && route.request().method() === 'GET') {
      return route.fulfill({ json: adminConfiguration() });
    }
    if (requestUrl.pathname === '/api/admin/config/screens' && route.request().method() === 'PUT') {
      adminVisibilitySubmission = route.request().postDataJSON();
      adminHiddenScreens = [...(adminVisibilitySubmission.hidden || [])];
      return route.fulfill({ json: adminConfiguration() });
    }
    if (
      process.env.UI_AUDIT_CASE_PACK_RETRY === '1' &&
      route.request().method() === 'GET' &&
      requestUrl.pathname === `/api/agent/case-pack/${demoCaseId}`
    ) {
      casePackRetryRequests += 1;
      if (!casePackRetryEnabled) {
        return route.fulfill({
          status: 503,
          json: { detail: 'Agent review summary service is temporarily unavailable.' },
        });
      }
      return route.fulfill({
        json: {
          rule_checks: [
            {
              rule_id: 'sku-not-found',
              rule_name: 'Product exists in the applied catalog',
              amount: '10.00',
              severity: 'High',
            },
          ],
          findings: [{ conclusion: 'Product not found', confidence: 'High' }],
          recommendation: { disposition: 'Manual Review', confidence: 'High' },
          evidence: {
            completeness: 80,
            open_conflicts: [{ requirement: 'Product master', cause: 'Catalog snapshot missing' }],
          },
          learned_rules: [],
          approval: { mode: 'manual', reasons: ['Evidence is incomplete'] },
          handled_automatically: false,
        },
      });
    }
    if (
      failedAuditQueueFlow &&
      route.request().method() === 'GET' &&
      requestUrl.pathname === '/api/audit-jobs/failed'
    ) {
      return route.fulfill({
        json: {
          items: failedAuditJobRetryCount
            ? []
            : [
                {
                  id: 'ui-audit-failed-job',
                  kind: 'audit',
                  store_id: demoStoreId,
                  business_date: '2026-10-01',
                  attempts: 2,
                  error: 'Audit job failed (RuntimeError)',
                  failed_at: '2026-10-02T03:00:00Z',
                },
              ],
        },
      });
    }
    if (
      failedAuditQueueFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/audit-jobs/ui-audit-failed-job/retry'
    ) {
      failedAuditJobRetryCount += 1;
      return route.fulfill({ json: { id: 'ui-audit-failed-job' } });
    }
    if (
      failedBatchRetryFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/batch/run'
    ) {
      const body = route.request().postDataJSON();
      if (body.business_date !== failedBatchRun.business_date)
        return route.fulfill({
          status: 400,
          json: { detail: 'Retry must retain the failed batch business date.' },
        });
      batchRetryCount += 1;
      batchRetryRun = {
        ...failedBatchRun,
        id: 'ui-audit-retry-run',
        status: 'Succeeded',
        started_at: '2026-10-02T01:05:00Z',
        finished_at: '2026-10-02T01:06:00Z',
        transactions_loaded: 14,
        cases_created: 2,
        error: null,
        source_counts: { POS: 14 },
      };
      return route.fulfill({ json: batchRetryRun });
    }
    if (
      multiStoreImportFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/ingest/csv/preview'
    ) {
      const body = route.request().postDataJSON();
      if (
        body.source_system !== 'POS' ||
        !body.csv_data?.includes('2026-10-01T10:00:00Z,12.00,S1') ||
        !body.csv_data?.includes('2026-10-01T10:05:00Z,15.00,S2')
      )
        return route.fulfill({ status: 400, json: { detail: 'Unexpected multi-store preview.' } });
      return route.fulfill({
        json: {
          source_system: 'POS',
          records_received: 2,
          valid: 2,
          quarantined: 0,
          errors: [],
          errors_truncated: false,
          stores: ['S1', 'S2'],
          business_dates: ['2026-10-01'],
        },
      });
    }
    if (
      multiStoreImportFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/ingest/csv'
    ) {
      multiStoreImportCompleted = true;
      return route.fulfill({
        json: {
          source_system: 'POS',
          delivery_id: 'MULTI-STORE-UI-AUDIT',
          received: 2,
          archived: 2,
          duplicates_skipped: 0,
          quarantined: 0,
          canonical_created: 2,
          automatic_audit: {
            enabled: true,
            runs: [
              {
                business_date: '2026-10-01',
                stores: 2,
                store_ids: ['S1', 'S2'],
                transactions_examined: 2,
                cases_created: 1,
                store_days: {
                  opened: 2,
                  totaled: 2,
                  closed: 1,
                  needs_review: 1,
                  failed: 0,
                },
                case_investigation: {
                  enabled: true,
                  new_cases_investigated: 1,
                  new_cases_failed: 0,
                  waiting_cases_resumed: 0,
                },
              },
            ],
          },
        },
      });
    }
    if (
      chatAssistantFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/chat'
    ) {
      chatSubmissions.push(route.request().postDataJSON());
      if (chatSubmissions.length === 2)
        return route.fulfill({ status: 503, json: { detail: 'Assistant service unavailable.' } });
      return route.fulfill({
        json: {
          answer:
            chatSubmissions.length === 1
              ? 'The current evidence does not establish why this Product code is missing. Keep the cause unconfirmed until complete POS source detail and an applied Product snapshot are available; do not propose setup or line correction yet.'
              : 'The case remains unverified. Recheck after source detail and the applied Product snapshot are synchronized; do not infer that the Product table is missing the item.',
          sources: [
            {
              type: 'case',
              label: 'Case evidence',
              href: `/cases/${encodeURIComponent(selectedActivity.case_id)}#records`,
            },
          ],
          followups: ['Review the source mapping'],
          source: 'rules',
        },
      });
    }
    if (
      specialistConflictFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname ===
        `/api/cases/${demoCaseId}/evidence-conflicts/${demoSpecialistConflictId}/resolve`
    ) {
      specialistConflictResolution = route.request().postDataJSON();
      if (
        !['left', 'right'].includes(specialistConflictResolution?.side) ||
        !specialistConflictResolution?.rationale?.trim()
      )
        return route.fulfill({
          status: 422,
          json: { detail: 'Select a finding and provide rationale.' },
        });
      specialistConflictResolved = true;
      return route.fulfill({
        json: {
          id: demoSpecialistConflictId,
          status: 'Resolved',
          selected_side: specialistConflictResolution.side,
          investigation_status: 'Ready for Decision',
        },
      });
    }
    if (
      process.env.UI_AUDIT_VERIFY_AGENT_SETTINGS === '1' &&
      route.request().method() === 'PUT' &&
      requestUrl.pathname === '/api/agent/settings'
    ) {
      agentSettingsSubmission = route.request().postDataJSON();
      for (const [setting, after] of Object.entries(agentSettingsSubmission)) {
        const before = uiAuditAgentSettings[setting];
        uiAuditAgentSettings[setting] = after;
        uiAuditAgentSettingsHistory.unshift({
          at: '2026-12-08T10:00:00Z',
          by: activeUiAuditUser,
          setting,
          before,
          after,
        });
      }
      return route.fulfill({ json: { saved: true } });
    }
    if (
      process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/agent/prompts/investigator_system/proposals'
    ) {
      promptSaveSubmission = route.request().postDataJSON();
      uiAuditPromptProposalSequence += 1;
      uiAuditPromptPending = {
        id: `prompt-proposal-${uiAuditPromptProposalSequence}`,
        name: 'investigator_system',
        label: 'Investigation agent: standing instructions',
        kind: 'edit',
        text: promptSaveSubmission.text,
        preview: promptSaveSubmission.text,
        restore_version: null,
        base_version: uiAuditPromptActiveVersion,
        reason: promptSaveSubmission.reason,
        status: 'Pending',
        proposed_by: activeUiAuditUser,
        proposed_at: '2026-12-08T10:00:00Z',
        decided_by: null,
        decided_at: null,
        decision_note: null,
        resulting_version: null,
      };
      return route.fulfill({ json: uiAuditPromptPending });
    }
    if (
      process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/agent/prompts/investigator_system/proposals/restore'
    ) {
      promptRestoreSubmission = route.request().postDataJSON();
      const restoredVersion = uiAuditPromptHistory.find(
        (item) => item.version === promptRestoreSubmission.version
      );
      uiAuditPromptProposalSequence += 1;
      uiAuditPromptPending = {
        id: `prompt-proposal-${uiAuditPromptProposalSequence}`,
        name: 'investigator_system',
        label: 'Investigation agent: standing instructions',
        kind: 'restore',
        text: restoredVersion?.text ?? '',
        preview: restoredVersion?.text ?? '',
        restore_version: promptRestoreSubmission.version,
        base_version: uiAuditPromptActiveVersion,
        reason: promptRestoreSubmission.reason,
        status: 'Pending',
        proposed_by: activeUiAuditUser,
        proposed_at: '2026-12-08T10:05:00Z',
        decided_by: null,
        decided_at: null,
        decision_note: null,
        resulting_version: null,
      };
      return route.fulfill({ json: uiAuditPromptPending });
    }
    if (
      process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS &&
      route.request().method() === 'POST' &&
      /^\/api\/agent\/prompts\/proposals\/[^/]+\/approve$/.test(requestUrl.pathname)
    ) {
      const body = route.request().postDataJSON();
      uiAuditPromptApprovalActor = activeUiAuditUser;
      if (!uiAuditPromptPending || uiAuditPromptPending.proposed_by === activeUiAuditUser)
        return route.fulfill({
          status: 409,
          json: { detail: 'A different administrator must approve' },
        });
      const nextVersion = Math.max(...uiAuditPromptHistory.map((item) => item.version)) + 1;
      const approved = {
        ...uiAuditPromptPending,
        status: 'Approved',
        decided_by: activeUiAuditUser,
        decided_at: '2026-12-08T10:10:00Z',
        decision_note: body.note || null,
        resulting_version: nextVersion,
      };
      uiAuditPromptHistory = uiAuditPromptHistory
        .map((item) => ({ ...item, active: false }))
        .concat({
          version: nextVersion,
          text: approved.text,
          note:
            approved.kind === 'restore' ? `Restored v${approved.restore_version}` : approved.reason,
          active: true,
          created_by: activeUiAuditUser,
          created_at: '2026-12-08T10:10:00Z',
        });
      uiAuditPromptActiveVersion = nextVersion;
      uiAuditPromptRecent = [approved, ...uiAuditPromptRecent];
      uiAuditPromptPending = null;
      return route.fulfill({ json: approved });
    }
    if (
      process.env.UI_AUDIT_AUDITED_TOTALS_PREVIEW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/exports/run'
    ) {
      auditedTotalsExportSubmission = route.request().postDataJSON();
      if (
        auditedTotalsExportSubmission.dataset !== 'audited_totals' ||
        auditedTotalsExportSubmission.dry_run !== true
      ) {
        return route.fulfill({
          status: 400,
          json: { detail: 'Unexpected export preview request' },
        });
      }
      return route.fulfill({
        json: {
          dry_run: true,
          count: 2,
          sample: [
            {
              store_id: 'S1',
              business_date: '2026-10-01',
              total_name: 'Net Sales',
              calculated_amount: '123.45',
              currency: 'USD',
              audit_version: 3,
            },
          ],
          waiting: { current: 2, backposted: 0, business_dates: [] },
          preview_note: 'Signed-off, versioned Store Day totals for Finance.',
        },
      });
    }
    if (
      process.env.UI_AUDIT_CASH_OFFICE_FLOW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/cash-controls'
    ) {
      cashDeclarationSubmission = route.request().postDataJSON();
      const expected = (selectedSource?.transactions || []).reduce((sum, transaction) => {
        const matchingTenders = (transaction.tenders || []).filter(
          (entry) => (entry.tender_type || entry.type) === cashDeclarationSubmission.tender_type
        );
        return (
          sum + matchingTenders.reduce((subtotal, entry) => subtotal + Number(entry.amount || 0), 0)
        );
      }, 0);
      const accounted =
        Number(cashDeclarationSubmission.declared_cash || 0) +
        Number(cashDeclarationSubmission.paid_out || 0) +
        Number(cashDeclarationSubmission.safe_drop || 0);
      const variance = expected - accounted;
      return route.fulfill({
        json: {
          id: 'ui-audit-cash-control',
          status: variance === 0 ? 'Balanced' : 'Over/Short',
          variance_amount: variance.toFixed(2),
          currency: demoCurrency,
        },
      });
    }
    if (
      process.env.UI_AUDIT_SEQUENCE_GAP_FLOW &&
      route.request().method() === 'POST' &&
      /\/sequence-gaps\/[^/]+\/\d+$/.test(requestUrl.pathname)
    ) {
      sequenceGapDecision = route.request().postDataJSON();
      return route.fulfill({ json: { status: sequenceGapDecision.decision } });
    }
    if (
      process.env.UI_AUDIT_CASH_OFFICE_FLOW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/cash-controls/deposits'
    ) {
      cashDepositSubmission = route.request().postDataJSON();
      const expected =
        Number(cashDeclarationSubmission?.declared_cash || 0) +
        Number(cashDeclarationSubmission?.safe_drop || 0);
      const variance = expected - Number(cashDepositSubmission.deposited_amount || 0);
      return route.fulfill({
        json: {
          id: 'ui-audit-cash-deposit',
          status: variance === 0 ? 'Balanced' : 'Over/Short',
          variance_amount: variance.toFixed(2),
          currency: demoCurrency,
        },
      });
    }
    if (
      process.env.UI_AUDIT_RERUN_INVESTIGATION &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === `/api/cases/${demoCaseId}/investigate`
    ) {
      investigationRunRecorded = true;
      return route.fulfill({ json: { status: 'completed' } });
    }
    if (
      process.env.UI_AUDIT_CASE_NOTE === '1' &&
      route.request().method() === 'POST' &&
      /^\/api\/cases\/[^/]+\/notes$/.test(requestUrl.pathname)
    ) {
      caseNoteSubmission = route.request().postDataJSON();
      return route.fulfill({ json: { id: 'ui-audit-case-note' } });
    }
    if (
      process.env.UI_AUDIT_OPEN_STORE_DAY &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/store-days'
    ) {
      openStoreDaySubmission = route.request().postDataJSON();
      return route.fulfill({ json: openStoreDaySubmission });
    }
    if (
      route.request().method() === 'POST' &&
      /^\/api\/register-events\/[^/]+\/detail-corrections$/.test(requestUrl.pathname)
    ) {
      registerCorrectionRequest = route.request().postDataJSON();
      registerCorrectionSubmission = registerCorrectionRequest;
      return route.fulfill({ json: { id: 'ui-audit-register-correction', status: 'Proposed' } });
    }
    if (
      route.request().method() === 'POST' &&
      /^\/api\/register-events\/detail-corrections\/[^/]+\/approve$/.test(requestUrl.pathname)
    ) {
      registerCorrectionStatus = 'Approved';
      return route.fulfill({ json: { id: 'ui-audit-register-correction', status: 'Approved' } });
    }
    if (
      (process.env.UI_AUDIT_RETOTAL_FLOW ||
        process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW ||
        tenderAmountCorrectionFlow) &&
      route.request().method() === 'POST' &&
      /^\/api\/store-days\/[^/]+\/[^/]+\/retotal$/.test(requestUrl.pathname)
    ) {
      retotalSubmission = route.request().postDataJSON() || {};
      retotalCompleted = true;
      return route.fulfill({ json: { transactions: demoTransactionCount, totals_created: 3 } });
    }
    if (
      route.request().method() === 'POST' &&
      /^\/api\/store-days\/[^/]+\/[^/]+\/variance-explanations$/.test(requestUrl.pathname)
    ) {
      varianceExplanationSubmission = route.request().postDataJSON();
      return route.fulfill({ json: { id: 'ui-audit-variance-explanation', status: 'Explained' } });
    }
    if (
      route.request().method() === 'POST' &&
      /^\/api\/store-days\/[^/]+\/[^/]+\/closure-requests$/.test(requestUrl.pathname)
    ) {
      closureRequestSubmission = route.request().postDataJSON();
      closureRequestor = activeUiAuditUser;
      return route.fulfill({ json: { id: 'ui-audit-closure-request', status: 'Pending' } });
    }
    if (
      process.env.UI_AUDIT_CLOSURE_APPROVAL &&
      route.request().method() === 'POST' &&
      /^\/api\/store-days\/[^/]+\/[^/]+\/close$/.test(requestUrl.pathname)
    ) {
      closureApproved = true;
      closureEverApproved = true;
      closureApprover = activeUiAuditUser;
      return route.fulfill({ json: { status: 'Closed' } });
    }
    if (
      (process.env.UI_AUDIT_REOPEN_FLOW ||
        process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW) &&
      route.request().method() === 'POST' &&
      /^\/api\/store-days\/[^/]+\/[^/]+\/reopen$/.test(requestUrl.pathname)
    ) {
      reopenSubmission = route.request().postDataJSON();
      dayReopened = true;
      closureApproved = false;
      return route.fulfill({ json: { status: 'Reopened' } });
    }
    if (
      process.env.UI_AUDIT_VERIFY_MANUAL_REVIEW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/decisions'
    ) {
      if (manualDecisionConfigFailure && manualDecisionConfigFailureCount === 0) {
        manualDecisionConfigFailureCount += 1;
        return route.fulfill({
          status: 503,
          json: {
            detail:
              'Sales Audit configuration is unavailable: Ontology context refresh failed: HTTPStatusError',
          },
        });
      }
      decisionSubmission = route.request().postDataJSON();
      manualReviewStatus = decisionSubmission.decision;
      return route.fulfill({ json: { id: 'ui-audit-decision', status: 'Recorded' } });
    }
    if (
      tenderAmountCorrectionFlow &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/transaction-adjustments'
    ) {
      correctionSubmission = route.request().postDataJSON();
      correctionProposedBy = activeUiAuditUser;
      return route.fulfill({
        json: { id: 'ui-audit-tender-amount-correction', status: 'Proposed' },
      });
    }
    if (
      process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/transaction-adjustments'
    ) {
      correctionSubmission = route.request().postDataJSON();
      correctionProposedBy = activeUiAuditUser;
      return route.fulfill({
        json: { id: 'ui-audit-missing-tender-correction', status: 'Proposed' },
      });
    }
    if (
      process.env.UI_AUDIT_TAX_CORRECTION_FLOW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/transaction-adjustments'
    ) {
      correctionSubmission = route.request().postDataJSON();
      correctionProposedBy = activeUiAuditUser;
      return route.fulfill({ json: { id: 'ui-audit-tax-correction', status: 'Proposed' } });
    }
    if (
      process.env.UI_AUDIT_CORRECTION_FLOW &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/transaction-adjustments'
    ) {
      correctionSubmission = route.request().postDataJSON();
      return route.fulfill({ json: { id: 'ui-audit-correction', status: 'Proposed' } });
    }
    if (
      (process.env.UI_AUDIT_PRODUCT_CORRECTION_FLOW ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/transaction-adjustments'
    ) {
      correctionSubmission = route.request().postDataJSON();
      return route.fulfill({ json: { id: 'ui-audit-product-correction', status: 'Proposed' } });
    }
    if (
      process.env.UI_AUDIT_VERIFY_CASHIER_REFERENCE_PATH &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/foundation'
    ) {
      operatorReferenceSubmission = route.request().postDataJSON();
      return route.fulfill({
        status: 405,
        json: {
          detail: 'Foundation records are ERP-owned. Submit changes through a reviewed sync batch.',
        },
      });
    }
    if (
      (process.env.UI_AUDIT_PRODUCT_SETUP_FLOW || process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/foundation/import/preview'
    ) {
      productBatchPreviewRequest = route.request().postDataJSON();
      const code = selectedTransaction?.lines?.[0]?.item_code || '';
      const name = 'Approved setup for missing Product';
      const effectiveFrom = selectedSource?.business_date || '';
      if (
        !productBatchPreviewRequest?.categories?.includes('Product') ||
        !productBatchPreviewRequest?.csv_text?.includes(
          `Product,${code},${name},true,${effectiveFrom}`
        )
      ) {
        return route.fulfill({
          status: 422,
          json: { detail: 'The ERP batch did not include the approved Product row.' },
        });
      }
      return route.fulfill({
        json: {
          valid: true,
          run_id: '22222222-2222-4222-8222-222222222222',
          preview_token: 'b'.repeat(64),
          errors: [],
          rows: [
            {
              category: 'Product',
              code,
              name,
              active: true,
              attributes: { effective_from: effectiveFrom },
              action: 'Create',
            },
          ],
          counts: { create: 1, update: 0, unchanged: 0 },
        },
      });
    }
    if (
      (process.env.UI_AUDIT_PRODUCT_SETUP_FLOW || process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/foundation/import'
    ) {
      productBatchSubmission = route.request().postDataJSON();
      if (
        !productBatchPreviewRequest ||
        productBatchSubmission?.preview_token !== 'b'.repeat(64) ||
        productBatchSubmission?.run_id !== '22222222-2222-4222-8222-222222222222' ||
        productBatchSubmission?.csv_text !== productBatchPreviewRequest.csv_text
      ) {
        return route.fulfill({ status: 409, json: { detail: 'The batch preview is stale.' } });
      }
      productBatchRecord = {
        code: selectedTransaction?.lines?.[0]?.item_code || '',
        name: 'Approved setup for missing Product',
        active: true,
        attributes: { effective_from: selectedSource?.business_date },
      };
      return route.fulfill({ json: { created: 1, updated: 0, unchanged: 0 } });
    }
    if (
      (process.env.UI_AUDIT_PRODUCT_SETUP_FLOW || process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/foundation'
    ) {
      productDirectWriteAttempt = true;
      return route.fulfill({
        status: 405,
        json: {
          detail: 'Foundation records are ERP-owned. Submit changes through a reviewed sync batch.',
        },
      });
    }
    if (
      (process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW ||
        process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW_FAIL ||
        process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === `/api/cases/${demoCaseId}/review-corrected-detail`
    ) {
      const reviewBody = route.request().postDataJSON();
      correctedDetailReviewAttempts.push({ rationale: reviewBody?.rationale, retotalCompleted });
      if (
        (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
          process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
          process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
        !retotalCompleted
      ) {
        return route.fulfill({
          status: 409,
          json: {
            detail: process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE
              ? 'Re-total the affected Store Day after the correction before closing this case'
              : 'Re-total the affected Store Day after the Product or POS correction before closing this case',
          },
        });
      }
      if (process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW_FAIL) {
        return route.fulfill({
          status: 409,
          json: { detail: 'The audit error remains' },
        });
      }
      correctedDetailReviewSubmission = reviewBody;
      return route.fulfill({ json: { status: 'Closed' } });
    }
    if (
      (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_CORRECTION_REVIEW ||
        process.env.UI_AUDIT_PRODUCT_CORRECTION_REVIEW ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW ||
        tenderAmountCorrectionFlow) &&
      route.request().method() === 'POST' &&
      /^\/api\/transaction-adjustments\/[^/]+\/(approve|reject)$/.test(requestUrl.pathname)
    ) {
      correctionReviewStatus = requestUrl.pathname.endsWith('/approve') ? 'Approved' : 'Rejected';
      if (
        tenderAmountCorrectionFlow &&
        correctionReviewStatus === 'Approved' &&
        correctionSubmission?.adjustment_type === 'TenderAmount' &&
        selectedTransaction?.tenders?.[0]
      ) {
        selectedTransaction.tenders[0].amount = Number(
          correctionSubmission.proposed_values.amount
        ).toFixed(2);
      }
      if (
        (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE || tenderAmountCorrectionFlow) &&
        correctionReviewStatus === 'Approved' &&
        correctionSubmission?.adjustment_type === 'TenderAddition' &&
        selectedTransaction
      ) {
        selectedTransaction.tenders = [
          ...(selectedTransaction.tenders || []),
          {
            tender_type: correctionSubmission.proposed_values.tender_type,
            type: correctionSubmission.proposed_values.tender_type,
            amount: correctionSubmission.proposed_values.amount,
            reference: correctionSubmission.proposed_values.reference || 'POS-RECEIPT-10',
          },
        ];
      }
      if (
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE &&
        correctionReviewStatus === 'Approved' &&
        correctionSubmission?.adjustment_type === 'Item' &&
        selectedTransaction?.lines?.[0]
      ) {
        selectedTransaction.lines[0].item_code = correctionSubmission.proposed_values.item;
      }
      if (
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW &&
        correctionReviewStatus === 'Approved' &&
        correctionSubmission?.adjustment_type === 'TaxDetail' &&
        selectedTransaction?.taxes?.[0]
      ) {
        selectedTransaction.taxes[0].tax_code = correctionSubmission.proposed_values.tax_code;
        selectedTransaction.taxes[0].tax_name = correctionSubmission.proposed_values.tax_name;
        selectedTransaction.taxes[0].rate = correctionSubmission.proposed_values.rate;
        selectedTransaction.taxes[0].taxable_amount =
          correctionSubmission.proposed_values.taxable_amount;
        selectedTransaction.taxes[0].tax_amount = correctionSubmission.proposed_values.tax_amount;
        taxCorrectionApproved = true;
      }
      return route.fulfill({
        json: { id: 'ui-audit-correction-review', status: correctionReviewStatus },
      });
    }
    if (
      process.env.UI_AUDIT_REAUDIT_UNCHANGED &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/reconcile/refresh-errors'
    ) {
      return route.fulfill({
        json: {
          transactions_examined: 0,
          exception_details_examined: 1,
          cases_created: 0,
          new_exception_detail_cases: 0,
          transactions_not_reaudited_by_status: {},
        },
      });
    }
    if (
      (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
        process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE ||
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW ||
        tenderAmountCorrectionFlow) &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/reconcile/refresh-errors'
    ) {
      missingTenderAuditRefreshed = Boolean(process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE);
      productAuditRefreshed = Boolean(
        process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE || process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE
      );
      if (productAuditRefreshed && selectedTransaction) {
        selectedTransaction.reconciliation_status = 'Matched';
      }
      taxAuditRefreshed = Boolean(
        process.env.UI_AUDIT_TAX_CORRECTION_FLOW && taxCorrectionApproved
      );
      demoTransactionError = null;
      demoStoreDayErrors.splice(0, demoStoreDayErrors.length);
      return route.fulfill({
        json: {
          transactions_examined: 0,
          exception_details_examined: 1,
          cases_created: 0,
          new_exception_detail_cases: 0,
          transactions_not_reaudited_by_status: {},
        },
      });
    }
    if (
      process.env.UI_AUDIT_MANAGER_LOOKUP &&
      requestUrl.pathname === '/api/action-center/assignees'
    ) {
      const query = requestUrl.searchParams.get('q') || '';
      if (query.toLowerCase() === 'fail')
        return route.fulfill({ status: 503, json: { detail: 'Lookup unavailable' } });
      if (query.toLowerCase() === 'mar')
        return new Promise((resolve) => setTimeout(resolve, 700)).then(() =>
          route.fulfill({ json: mockResponse(route.request().url()) })
        );
      const body = mockResponse(route.request().url());
      return route.fulfill({ status: body.__status || 200, json: body });
    }
    if (
      process.env.UI_AUDIT_SUBMIT_AGENT_PROPOSAL_APPROVAL === '1' &&
      route.request().method() === 'POST' &&
      requestUrl.pathname === '/api/action-center/bulk'
    ) {
      agentProposalApprovalSubmission = route.request().postDataJSON();
      return route.fulfill({
        json: {
          action: 'approve',
          ok: 1,
          requested: 1,
          skipped_count: 0,
          skipped: [],
        },
      });
    }
    if (process.env.UI_AUDIT_MANAGER_LOOKUP && requestUrl.pathname === '/api/action-center/bulk') {
      assignmentRequest = route.request().postDataJSON();
      managerAssignmentSubmission = assignmentRequest;
      return route.fulfill({
        json: { action: 'assign', ok: 1, requested: 1, skipped_count: 0, skipped: [] },
      });
    }
    if (snoozeLifecycle && requestUrl.pathname === '/api/action-center/bulk') {
      const request = route.request().postDataJSON();
      snoozeLifecycleRequests.push(request);
      if (!['snooze', 'unsnooze'].includes(request.action) || !request.ids?.includes(snoozeCaseId))
        return route.fulfill({ status: 422, json: { detail: 'Unexpected snooze action request' } });
      snoozeLifecycleState = request.action === 'snooze' ? 'snoozed' : 'open';
      return route.fulfill({
        json: { action: request.action, ok: 1, requested: 1, skipped_count: 0, skipped: [] },
      });
    }
    if (process.env.UI_AUDIT_BULK && requestUrl.pathname === '/api/action-center/bulk') {
      return new Promise((resolve) => setTimeout(resolve, 500)).then(() =>
        route.fulfill({
          json: {
            action: 'investigate',
            ok: 0,
            requested: 1,
            skipped_count: 1,
            skipped: [
              { case_id: demoCaseId, case_number: bulkCaseNumber, reason: 'Evidence unavailable' },
            ],
          },
        })
      );
    }
    if (
      process.env.UI_AUDIT_FAIL_EXPORT &&
      requestUrl.pathname === '/api/action-center/export.csv'
    ) {
      return route.fulfill({
        status: Number(process.env.UI_AUDIT_FAIL_EXPORT) || 503,
        json: { detail: 'Export unavailable' },
      });
    }
    if (unauthenticated && requestUrl.pathname === '/api/me') {
      return route.fulfill({ status: 401, json: { detail: 'Sign in required' } });
    }
    return route.fulfill({ status: 200, json: mockResponse(route.request().url()) });
  });
  const report = [];
  for (const item of routes) {
    // Give each deep link an independent page so delayed cleanup from the prior route cannot be
    // misreported as a hydration or state-update error on the next route.
    const page = await context.newPage();
    let pathErrors = [];
    const consoleArgumentCaptures = [];
    page.on('pageerror', (error) => {
      const nextDevPerformanceWarning =
        error.message.includes("Failed to execute 'measure' on 'Performance'") &&
        error.message.includes('cannot have a negative time stamp');
      if (!nextDevPerformanceWarning) pathErrors.push(`${error.message}\n${error.stack || ''}`);
    });
    page.on('console', (message) => {
      const expectedLogin401 = unauthenticated && message.text().includes('401 (Unauthorized)');
      const expectedAssigneeLookup503 =
        process.env.UI_AUDIT_MANAGER_LOOKUP && message.text().includes('503 (Service Unavailable)');
      const expectedCorrectedDetail409 =
        (process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE ||
          process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW_FAIL ||
          process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
          process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
        message.text().includes('409 (Conflict)');
      const expectedChatFailure =
        chatAssistantFlow && message.text().includes('503 (Service Unavailable)');
      const expectedCasePackRetryFailure =
        process.env.UI_AUDIT_CASE_PACK_RETRY === '1' &&
        message.text().includes('503 (Service Unavailable)');
      const expectedDecisionConfigurationFailure =
        manualDecisionConfigFailure &&
        manualDecisionConfigFailureCount === 1 &&
        message.text().includes('503 (Service Unavailable)');
      const expectedNextDevPerformanceWarning =
        message.text().includes("Failed to execute 'measure' on 'Performance'") &&
        message.text().includes('cannot have a negative time stamp');
      if (
        message.type() === 'error' &&
        !message.text().includes('favicon') &&
        !expectedLogin401 &&
        !expectedAssigneeLookup503 &&
        !expectedCorrectedDetail409 &&
        !expectedChatFailure &&
        !expectedCasePackRetryFailure &&
        !expectedDecisionConfigurationFailure &&
        !expectedNextDevPerformanceWarning
      ) {
        pathErrors.push(`console: ${message.text()}`);
        if (process.env.UI_AUDIT_DEBUG_CONSOLE === '1') {
          consoleArgumentCaptures.push(
            Promise.all(
              message
                .args()
                .map((argument) =>
                  argument.jsonValue().catch(() => '[non-serializable console argument]')
                )
            ).then((args) => pathErrors.push(`console args: ${JSON.stringify(args)}`))
          );
        }
      }
    });
    page.on('requestfailed', (request) => {
      const failure = request.failure()?.errorText || '';
      // Next.js may cancel an RSC prefetch once navigation state changes; that is not a failed screen load.
      if (failure !== 'net::ERR_ABORTED') pathErrors.push(`request: ${request.url()} ${failure}`);
    });
    const entry = { route: item.route, viewports: {} };
    let lastRouteStatus = null;
    apiCalls = [];
    caseNoteSubmission = null;
    closureRequestSubmission = null;
    closureRequestor = null;
    closureApproved = false;
    closureEverApproved = false;
    closureApprover = null;
    dayReopened = false;
    reopenSubmission = null;
    openStoreDaySubmission = null;
    decisionSubmission = null;
    agentProposalApprovalSubmission = null;
    varianceExplanationSubmission = null;
    correctionSubmission = null;
    chatSubmissions = [];
    specialistConflictResolved = false;
    specialistConflictResolution = null;
    correctionReviewStatus = 'Proposed';
    manualReviewStatus = 'Proposed';
    registerCorrectionSubmission = null;
    correctedDetailReviewSubmission = null;
    retotalSubmission = null;
    auditedTotalsExportSubmission = null;
    retotalCompleted = false;
    productAuditRefreshed = false;
    correctedDetailReviewAttempts = [];
    investigationRunRecorded = false;
    managerAssignmentSubmission = null;
    promptSaveSubmission = null;
    promptRestoreSubmission = null;
    uiAuditPromptPending = null;
    uiAuditPromptRecent = [];
    uiAuditPromptProposalSequence = 0;
    uiAuditPromptApprovalActor = null;
    uiAuditPromptHistory = [
      {
        version: 1,
        text: uiAuditPromptText,
        note: 'Built-in default',
        active: true,
        created_by: 'system',
        created_at: '2026-12-01T10:00:00Z',
      },
    ];
    uiAuditPromptActiveVersion = 1;
    activeUiAuditUser = process.env.UI_AUDIT_USER || 'ui-audit@example.test';
    activeUiAuditRole = role;
    registerCorrectionStatus = 'Proposed';
    sequenceGapDecision = null;
    registerCorrectionRequest = null;
    unauthenticated = item.route === '/login';
    for (const viewport of VIEWPORTS) {
      pathErrors = [];
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      let responseStatus = null;
      try {
        const scenarioDate = selectedSource?.business_date || '2026-10-01';
        const defaultScenarioQuery =
          process.env.UI_AUDIT_VERIFY_ITEM_SUMMARY_DRILLDOWN && item.route === '/item-summary'
            ? new URLSearchParams({
                store_id: demoStoreId,
                date_from: scenarioDate,
                date_to: scenarioDate,
              }).toString()
            : process.env.UI_AUDIT_VERIFY_REGISTER_SUMMARY && item.route === '/register-summary'
              ? new URLSearchParams({
                  store_id: demoStoreId,
                  business_date: scenarioDate,
                }).toString()
              : item.route === '/store-days'
                ? new URLSearchParams({
                    date_from: scenarioDate,
                    date_to: scenarioDate,
                  }).toString()
                : '';
        const queryValue = process.env.UI_AUDIT_QUERY || defaultScenarioQuery;
        const query = queryValue
          ? queryValue.startsWith('?')
            ? queryValue
            : `?${queryValue}`
          : '';
        const hash = process.env.UI_AUDIT_HASH ? `#${process.env.UI_AUDIT_HASH}` : '';
        const targetPath = routePathOverride || item.route;
        if (!targetPath.startsWith('/') || targetPath.startsWith('//'))
          throw new Error('UI_AUDIT_PATH must be a local application path');
        const response = await page.goto(`${BASE}${targetPath}${query}${hash}`, {
          waitUntil: 'domcontentloaded',
          timeout: 20000,
        });
        responseStatus =
          response?.status() ??
          (new URL(page.url()).pathname === item.route ? lastRouteStatus : null);
        if (response?.status()) lastRouteStatus = response.status();
        await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
        await page
          .waitForFunction(() => !document.body.innerText.includes('Checking your access'), null, {
            timeout: 5000,
          })
          .catch(() => {});
        if (
          process.env.UI_AUDIT_VERIFY_AUDIT_ERROR_AMOUNTS === '1' &&
          (item.route === `/cases/${demoCaseId}` ||
            item.route === '/audit-errors' ||
            item.route.startsWith('/audit-errors/'))
        ) {
          const expectedExceptionAmount = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoExceptionAmount));
          if (item.route === `/cases/${demoCaseId}`) {
            await page.getByText(expectedExceptionAmount, { exact: true }).first().waitFor();
          } else if (item.route === '/audit-errors') {
            const errorRow = page.getByRole('row').filter({ hasText: 'Product not found' });
            await errorRow.getByText(expectedExceptionAmount, { exact: true }).waitFor();
          } else {
            const openAmountTile = page.locator('.cc-kpi').filter({ hasText: 'Open amount' });
            await openAmountTile.getByText(expectedExceptionAmount, { exact: true }).waitFor();
          }
        }
        if (item.route === '/diagnostics/health') {
          if (healthReadinessBlocked || auditWorkersMissing) {
            const approvedRulesRow = page.getByRole('row', { name: /Approved audit rules/ });
            if (healthReadinessBlocked) {
              await approvedRulesRow
                .getByRole('link', { name: 'Refresh approved policy' })
                .waitFor();
              if (
                (await approvedRulesRow.getByRole('link').getAttribute('href')) !==
                '/settings/integrations'
              )
                throw new Error('The missing policy release did not link to its owner view');
            } else {
              if (await approvedRulesRow.getByRole('link').count())
                throw new Error('A healthy approved rule release showed a recovery link');
              if (!(await approvedRulesRow.innerText()).includes('An approved Sales Audit rule'))
                throw new Error('The isolated worker scenario changed approved rule readiness');
            }
            await page
              .getByText('Jobs are waiting, but no audit worker is active to process them.')
              .waitFor();
            for (const checkName of ['Audit job queue', 'Audit workers']) {
              const checkRow = page.getByRole('row', { name: new RegExp(checkName, 'i') });
              const auditJobsLink = checkRow.getByRole('link', { name: 'View audit jobs' });
              await auditJobsLink.waitFor();
              if ((await auditJobsLink.getAttribute('href')) !== '/diagnostics/health#audit-jobs')
                throw new Error(`${checkName} did not link to the audit job panel`);
            }
            const jobPanel = page.locator('#audit-jobs');
            const metrics = (await jobPanel.locator('.cc-kpi').allInnerTexts()).map((text) =>
              text.replace(/\s+/g, ' ').trim()
            );
            for (const expected of ['Waiting 1', 'Workers alive 0', 'Oldest waiting 300 min']) {
              if (!metrics.some((metric) => metric.includes(expected)))
                throw new Error(`The audit job panel omitted ${expected}: ${metrics.join(' | ')}`);
            }
            await page.getByRole('link', { name: 'View audit jobs' }).first().click();
            await page.waitForFunction(() => window.location.hash === '#audit-jobs');
            await jobPanel.getByRole('heading', { name: 'Audit jobs' }).waitFor();
            if (
              healthReadinessBlocked &&
              !(await approvedRulesRow.innerText()).includes(
                'No approved Sales Audit rule release is loaded'
              )
            )
              throw new Error('The readiness view did not explain the missing policy release');
          } else {
            await page.getByText('All 16 checks pass.').waitFor();
            if (await page.getByRole('link', { name: 'View approved rules' }).count())
              throw new Error('The healthy approved rule release showed a recovery link');
          }
        }
        if (currencyListAudit && ['/cases', '/transactions'].includes(item.route)) {
          const listTable = page.getByRole('table').first();
          const dataRow = listTable.getByRole('row').nth(1);
          await dataRow.waitFor();
          const rowText = await dataRow.innerText();
          if (!rowText.includes(currencyOverride || 'CAD'))
            throw new Error(`${item.route} omitted the ISO currency code from its populated row`);
          if (item.route === '/transactions') {
            const currency = page.getByRole('textbox', { name: 'Currency' });
            if ((await currency.getAttribute('placeholder')) !== 'ISO code')
              throw new Error('The empty Currency filter still suggests a default currency');
            await currency.fill(currencyOverride || 'CAD');
            await page.waitForFunction(
              (expected) => new URL(window.location.href).searchParams.get('currency') === expected,
              currencyOverride || 'CAD'
            );
            const filteredRequest = () =>
              apiCalls.some((call) => {
                if (!call.startsWith('GET /api/transactions?')) return false;
                const requestUrl = new URL(call.slice(4), BASE);
                return requestUrl.searchParams.get('currency') === (currencyOverride || 'CAD');
              });
            const filterDeadline = Date.now() + 5000;
            while (!filteredRequest() && Date.now() < filterDeadline) await page.waitForTimeout(50);
            if (!filteredRequest())
              throw new Error('Selecting Currency did not send the currency filter to the server');
            await page
              .getByText('Select currency to show net', { exact: true })
              .waitFor({ state: 'hidden' });
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'transaction-queue-currency-filter_desktop.png'),
              fullPage: true,
            });
            await currency.clear();
            await page.waitForFunction(
              () => !new URL(window.location.href).searchParams.has('currency')
            );
            await page.getByText('Select currency to show net', { exact: true }).waitFor();
          }
        }
        if (multiStoreImportFlow && item.route === '/imports') {
          const importTabs = page.getByRole('tablist', { name: 'Import sections' });
          for (const label of ['Voucher lifecycle', 'Promotions', 'Demo tools']) {
            await importTabs.getByRole('tab', { name: label, exact: true }).waitFor();
          }
          const importTabBounds = await importTabs.evaluate((list) => {
            const listBounds = list.getBoundingClientRect();
            return [...list.querySelectorAll('[role="tab"]')].map((tab) => {
              const bounds = tab.getBoundingClientRect();
              return {
                label: tab.textContent?.trim(),
                right: bounds.right,
                listRight: listBounds.right,
              };
            });
          });
          const clippedImportTab = importTabBounds.find((tab) => tab.right > tab.listRight + 1);
          if (clippedImportTab) {
            throw new Error(
              `Import section tab is clipped at desktop width: ${clippedImportTab.label}`
            );
          }
          await page.getByRole('tab', { name: /Manual upload/ }).click();
          const input = page.getByLabel('CSV file');
          await input.setInputFiles({
            name: 'same-date-multi-store.csv',
            mimeType: 'text/csv',
            buffer: Buffer.from(
              'record_type,source_record_id,event_time,amount,store_id\nSale,POS-1,2026-10-01T10:00:00Z,12.00,S1\nSale,POS-2,2026-10-01T10:05:00Z,15.00,S2'
            ),
          });
          await page.getByRole('button', { name: 'Review file', exact: true }).click();
          await page.getByText('Review before ingesting', { exact: true }).waitFor();
          await page.getByRole('button', { name: 'Confirm and ingest', exact: true }).click();
          const outcomes = page.getByRole('table', { name: 'Automatic audit outcomes' });
          const row = outcomes.getByRole('row').nth(1);
          await row.waitFor({ state: 'visible' });
          if (!(await row.innerText()).includes('2 stores'))
            throw new Error('The grouped audit outcome did not report both stores');
          await row.getByText('2 transactions checked · 1 case raised', { exact: true }).waitFor();
          await row
            .getByText('2 opened · 2 totaled · 1 closed · 1 needs review · 0 failed', {
              exact: true,
            })
            .waitFor();
          await page.getByText('Data loaded; batch has not run', { exact: true }).waitFor();
          const importStages = page
            .getByRole('list', { name: 'Import stages' })
            .getByRole('listitem');
          for (const [index, expected] of [
            /2\s+Source records/,
            /2\s+Normalized/,
            /0\s+Matched/,
            /1\s+Exceptions/,
          ].entries()) {
            if (!(await importStages.nth(index).innerText()).match(expected))
              throw new Error(`The refreshed import summary did not match stage ${index + 1}`);
          }
          if (apiCalls.filter((call) => call === 'GET /api/ingest/stats').length < 2)
            throw new Error('The upload did not reload import summary counts');
          const caseLink = row.getByRole('link', { name: 'Review cases', exact: true });
          if (process.env.UI_AUDIT_ROLE === 'it') {
            if (await caseLink.count())
              throw new Error('IT Admin must not receive a link to a case screen they cannot open');
            await row
              .getByText('Sales Auditor or Finance must review these cases.', { exact: true })
              .waitFor();
          } else {
            await caseLink.waitFor();
            if (
              (await caseLink.getAttribute('href')) !==
              '/cases?store=S1%2CS2&date_from=2026-10-01&date_to=2026-10-01'
            )
              throw new Error('The multi-store case review link lost its store/date scope');
          }
          if (
            !apiCalls.includes('POST /api/ingest/csv/preview') ||
            !apiCalls.includes('POST /api/ingest/csv')
          )
            throw new Error('The multi-store upload did not complete preview and ingest');
          while (await page.getByRole('button', { name: 'Dismiss' }).count()) {
            await page.getByRole('button', { name: 'Dismiss' }).first().click();
          }
          await outcomes.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'imports-multi-store-audit_desktop.png'),
            fullPage: true,
          });
          if (process.env.UI_AUDIT_ROLE !== 'it') {
            await caseLink.click();
            await page.waitForURL('**/cases?*', { timeout: 5000 });
            const reviewUrl = new URL(page.url());
            if (
              reviewUrl.searchParams.get('store') !== 'S1,S2' ||
              reviewUrl.searchParams.get('date_from') !== '2026-10-01' ||
              reviewUrl.searchParams.get('date_to') !== '2026-10-01'
            )
              throw new Error('Review cases navigation did not preserve both store/date filters');
          }
        }
        if (failedBatchRetryFlow && item.route === '/imports') {
          await page.getByRole('tab', { name: 'Batch runs' }).click();
          const failedRunButton = page.getByRole('button', {
            name: /Open batch run 2026-10-01/,
          });
          await failedRunButton.waitFor({ state: 'visible' });
          await failedRunButton.click();
          await page
            .getByRole('alert')
            .filter({ hasText: 'Batch failed (source timeout)' })
            .waitFor();
          const retryButton = page.getByRole('button', {
            name: 'Retry batch for 2026-10-01',
          });
          await retryButton.waitFor({ state: 'visible' });
          if (!(await retryButton.isEnabled()))
            throw new Error('The failed batch retry action was unexpectedly disabled');
          await retryButton.click();
          await page.getByText('Run ID: ui-audit-retry-run', { exact: true }).waitFor();
          await page.getByText('Business date: 2026-10-01', { exact: true }).waitFor();
          await page.getByText('14 transactions loaded', { exact: true }).waitFor();
          await page.getByText('2 cases created', { exact: true }).waitFor();
          if (
            batchRetryCount !== 1 ||
            !apiCalls.includes('POST /api/batch/run') ||
            !apiCalls.includes('GET /api/batch/runs/ui-audit-retry-run')
          )
            throw new Error('The retry did not post once and load the returned run details');
          const bodyText = await page.locator('main').innerText();
          if (!bodyText.includes('2026-10-01') || !bodyText.includes('Succeeded'))
            throw new Error('The retry result did not retain its business date and success state');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'imports-failed-batch-retry_desktop.png'),
            fullPage: true,
          });
        }
        if (item.route === '/settings/access') {
          for (const roleLabel of ['Finance', 'IT Admin', 'Sales Auditor']) {
            await page.getByRole('columnheader', { name: roleLabel }).waitFor({ timeout: 5000 });
          }
          if (
            await page
              .getByRole('columnheader', {
                name: /Internal Audit|Sales Audit Manager|Finance Approver|IT Support Admin/,
              })
              .count()
          ) {
            throw new Error('Access matrix exposed a retired role or stale role label');
          }
        }
        if (chatAssistantFlow && item.route.startsWith('/cases/')) {
          const openAssistant = page.getByRole('button', { name: 'Open Nimbus Assistant' });
          await openAssistant.click();
          await page
            .getByText(/grounded in DEMO-SC-010A574886ABB579 · Product not found/)
            .waitFor({ timeout: 5000 });
          await page
            .getByText(/summarize the available evidence, explain what remains unverified/)
            .waitFor();
          for (const prompt of [
            'What does the evidence show?',
            'What remains unverified?',
            'What should I do next?',
          ]) {
            await page.getByRole('button', { name: prompt, exact: true }).waitFor();
          }
          if (await page.getByRole('button', { name: 'Why did this happen?', exact: true }).count())
            throw new Error(
              'The assistant prompt implies a cause is established for an inconclusive case'
            );
          const chatMessage = page.getByRole('textbox', { name: 'Message' });
          await chatMessage.fill('Explain this Product finding and the supported next step.');
          await page.getByRole('button', { name: 'Send' }).click();
          await page
            .getByText(/does not establish why this Product code is missing/)
            .waitFor({ timeout: 5000 });
          if (/request (?:the )?(?:receipt|evidence)/i.test(await page.locator('main').innerText()))
            throw new Error('The case assistant asked the auditor to request evidence');
          const caseEvidence = page.getByRole('link', { name: 'Case evidence', exact: true });
          await caseEvidence.waitFor();
          if (
            (await caseEvidence.getAttribute('href')) !==
            `/cases/${selectedActivity.case_id}#records`
          )
            throw new Error('AG-007 answer cited the wrong case evidence destination');
          if (
            chatSubmissions.length !== 1 ||
            chatSubmissions[0]?.case_id !== selectedActivity.case_id ||
            chatSubmissions[0]?.message !==
              'Explain this Product finding and the supported next step.'
          )
            throw new Error(
              `AG-007 sent unexpected case context: ${JSON.stringify(chatSubmissions)}`
            );
          await page
            .getByRole('button', { name: `${selectedActivity.case_number} · Product not found` })
            .waitFor();
          if (
            !(await page
              .getByRole('button', { name: `${selectedActivity.case_number} · Product not found` })
              .isDisabled())
          )
            throw new Error(
              'AG-007 failed to lock the selected case context after the first question'
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'ag-007-case-answer-and-citation_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('button', { name: 'Close' }).click();
          await page.getByRole('button', { name: 'Open Nimbus Assistant' }).click();
          await page.getByText(/does not establish why this Product code is missing/).waitFor();
          await page.getByRole('link', { name: 'Case evidence', exact: true }).waitFor();
          await chatMessage.fill('Retry after the temporary assistant failure.');
          await page.getByRole('button', { name: 'Send' }).click();
          await page.getByText('I could not reach the backend. Try again in a moment.').waitFor();
          await chatMessage.fill('Retry the evidence review.');
          await page.getByRole('button', { name: 'Send' }).click();
          await page.getByText(/The case remains unverified/).waitFor();
          if (
            chatSubmissions.length !== 3 ||
            chatSubmissions.some((request) => request.case_id !== selectedActivity.case_id) ||
            chatSubmissions[2]?.message !== 'Retry the evidence review.'
          )
            throw new Error(`AG-007 retry lost case context: ${JSON.stringify(chatSubmissions)}`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'ag-007-retry-recovery_desktop.png'),
            fullPage: true,
          });
        }
        if (specialistConflictFlow && item.route.startsWith('/cases/')) {
          await page
            .getByText(/Specialists disagree on POS retransmission/)
            .waitFor({ timeout: 5000 });
          if (!(await page.getByText('Evidence completeness', { exact: true }).count()))
            throw new Error('The case summary did not show generic evidence completeness');
          if (
            (await page
              .getByText('Required evidence requests answered', { exact: true })
              .count()) ||
            (await page.getByRole('button', { name: /request evidence/i }).count())
          )
            throw new Error('The case exposed a removed evidence-request label or action');
          const nextStep = page.getByRole('region', { name: 'Next step' });
          const financeApprove = page.getByRole('button', {
            name: 'Approve manual review',
            exact: true,
          });
          if (!(await financeApprove.isDisabled()))
            throw new Error('A recommendation was approvable while specialists disagreed');
          if (!(await nextStep.getByRole('button', { name: 'Escalate', exact: true }).isEnabled()))
            throw new Error('The reviewer could not escalate the unresolved specialist conflict');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'ag-009-conflict-blocks-decision_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('button', { name: /Records & evidence/ }).click();
          await page.getByText('Conflicting evidence needs an analyst decision').waitFor();
          const selectFinding = page.getByRole('button', { name: 'Select this finding' }).first();
          if (!(await selectFinding.isDisabled()))
            throw new Error('Conflict resolution became available before rationale was entered');
          const rationale = 'The register event and original receipt establish separate sales.';
          await page.getByLabel('Resolution rationale').fill(rationale);
          if (!(await selectFinding.isEnabled()))
            throw new Error(
              'A cited specialist finding stayed unavailable after rationale was entered'
            );
          await selectFinding.click();
          await page.getByText('Evidence conflict resolved.').waitFor({ timeout: 5000 });
          if (
            !specialistConflictResolved ||
            specialistConflictResolution?.side !== 'left' ||
            specialistConflictResolution?.rationale !== rationale
          )
            throw new Error(
              `The manager resolution was not recorded: ${JSON.stringify(specialistConflictResolution)}`
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'ag-009-cited-conflict-resolution_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('link', { name: 'Open source transaction POS-COPY-9' }).waitFor();
          await page
            .getByRole('link', { name: 'Open source transaction POS-ORIGINAL-4' })
            .waitFor();
          await page.getByText('Espresso machine', { exact: true }).waitFor();
          await page.getByText('Ceramic mugs', { exact: true }).waitFor();
          for (const transactionId of ['TXN-DUP-ORIGINAL-4', 'TXN-DUP-COPY-9']) {
            await page
              .getByRole('region', { name: `Tender rows for transaction ${transactionId}` })
              .getByRole('row')
              .filter({ hasText: 'Card' })
              .getByText('$40.00', { exact: true })
              .waitFor();
          }
          const posJournalEvidence = page.getByRole('table').filter({ hasText: 'POS journal' });
          const posJournalRow = posJournalEvidence
            .getByRole('row')
            .filter({ hasText: 'POS journal' });
          await posJournalRow.getByText('Complete', { exact: true }).waitFor();
          await posJournalRow
            .getByRole('link', { name: 'Open linked source record POS-ORIGINAL-4' })
            .waitFor();
          await posJournalRow
            .getByRole('link', { name: 'Open linked source record POS-COPY-9' })
            .waitFor();
          const unavailablePayment = page
            .getByRole('row')
            .filter({ hasText: 'Payment authorization' });
          const unavailableSettlement = page
            .getByRole('row')
            .filter({ hasText: 'Settlement status' });
          await unavailablePayment
            .getByRole('cell')
            .nth(1)
            .getByText('Unavailable', { exact: true })
            .waitFor();
          await unavailableSettlement
            .getByRole('cell')
            .nth(1)
            .getByText('Unavailable', { exact: true })
            .waitFor();
          const evidenceReviewText = await page.locator('body').innerText();
          if (!evidenceReviewText.includes('Sales Auditor'))
            throw new Error('AG-009 did not run under the Sales Auditor role');
          if (!evidenceReviewText.includes('Recheck once source data is available.'))
            throw new Error('AG-009 missing evidence does not explain the source-sync next step');
          if (/request evidence|provide evidence|evidence request/i.test(evidenceReviewText))
            throw new Error('AG-009 exposes a removed evidence-request action');
          await page.getByRole('button', { name: /^Overview/ }).click();
          if (
            !(await page
              .getByRole('button', { name: 'Approve manual review', exact: true })
              .isDisabled())
          )
            throw new Error('Manager resolution granted Finance recommendation approval authority');
          await page.getByRole('button', { name: /Activity & notes/ }).click();
          const copiedRecord = page.getByRole('link', { name: 'Open cited record POS-COPY-9' });
          const originalRecord = page.getByRole('link', {
            name: 'Open cited record POS-ORIGINAL-4',
          });
          await copiedRecord.waitFor();
          await originalRecord.waitFor();
          if (
            (await copiedRecord.getAttribute('href')) !==
              '/transactions/TXN-DUP-COPY-9#source-record' ||
            (await originalRecord.getAttribute('href')) !==
              '/transactions/TXN-DUP-ORIGINAL-4#source-record'
          )
            throw new Error('AG-009 cited source IDs did not link to their matching transactions');
          await page.getByText(/different identifiers and represent separate sales/).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'ag-009-specialist-citations_desktop.png'),
            fullPage: true,
          });
        }
        if (totalAuditTrailFlow && item.route === '/totals') {
          const revisionTab = page.getByRole('tab', { name: 'Total audit trail' });
          await revisionTab.waitFor({ state: 'visible' });
          if ((await revisionTab.getAttribute('aria-selected')) !== 'true')
            throw new Error('The Total Audit Trail tab did not open from its deep link');
          const historyTable = page.getByRole('table');
          const salesRow = historyTable.getByRole('row').filter({ hasText: 'Sales' });
          await salesRow.getByText('v2 · current').waitFor();
          if (missingDefinitionRevisionFlow) {
            await salesRow.getByText('Definition revision not recorded').waitFor();
            if (await salesRow.getByText('Definition unavailable', { exact: true }).count())
              throw new Error('Missing definition revision was shown as an unavailable definition');
          } else {
            await salesRow.getByText('Definition r3 · previously r2').waitFor();
          }
          const currentAmountCells = salesRow.getByText('$100.00', { exact: true });
          const expectedCurrentAmountCells =
            process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1' ? 1 : 2;
          if ((await currentAmountCells.count()) !== expectedCurrentAmountCells)
            throw new Error(
              `Expected ${expectedCurrentAmountCells} available current total amount(s)`
            );
          if (process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1') {
            await salesRow.getByText('Missing', { exact: true }).waitFor();
            await salesRow.getByText('Calculated source unavailable', { exact: true }).waitFor();
            await salesRow.getByText(/Current amount unavailable/).waitFor();
          }
          await salesRow.getByText('Prior: $90.00', { exact: true }).waitFor();
          await salesRow.getByText('Re-totaled by Finance Reviewer', { exact: false }).waitFor();
          await salesRow
            .getByText('Reason: Late source feed was applied', { exact: true })
            .waitFor();
          const storeDayLink = salesRow.getByRole('link');
          if (
            (await storeDayLink.getAttribute('href')) !==
            `/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`
          )
            throw new Error('The total history row linked to the wrong Store Day');
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              process.env.UI_AUDIT_TOTAL_HISTORY_MISSING_SOURCE === '1'
                ? 'total-audit-trail-provenance-with-missing-source_desktop.png'
                : 'total-audit-trail-definition-provenance-desktop.png'
            ),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_EXACT_DUPLICATE_RESOLUTION === '1' &&
          item.route.startsWith('/cases/')
        ) {
          if (!isExactDuplicateResolvedDemo || selectedSource?.transactions?.length !== 2)
            throw new Error(
              'Exact duplicate resolution verification requires its two-sale demo fixture'
            );
          const [excludedSale, retainedSale] = selectedSource.transactions;
          const expectedStoreDayPath = `/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`;
          const caseHeading = page.locator('.case-hero h1');
          await caseHeading.waitFor({ state: 'visible' });
          if (!(await caseHeading.innerText()).includes('Closed'))
            throw new Error('The exact duplicate demo case was not shown as closed');
          await page
            .getByText(/Resolved automatically by the store-day agent: the sale was an exact copy/i)
            .waitFor();
          const storeDayLink = page.getByRole('link', { name: 'View Store Day' });
          if ((await storeDayLink.getAttribute('href')) !== expectedStoreDayPath)
            throw new Error('The resolved duplicate case linked to the wrong Store Day');
          const activityTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Activity & notes' });
          await activityTab.click();
          if ((await activityTab.getAttribute('aria-pressed')) !== 'true')
            throw new Error('Activity & notes content opened without selecting its case tab');
          if (!(await activityTab.evaluate((element) => element.classList.contains('on'))))
            throw new Error('Activity & notes tab did not receive the selected visual state');
          const overviewTab = page.locator('.case-tabs button').filter({ hasText: 'Overview' });
          if (
            (await overviewTab.getAttribute('aria-pressed')) !== 'false' ||
            (await overviewTab.evaluate((element) => element.classList.contains('on')))
          )
            throw new Error('The Overview tab remained selected while Activity & notes was shown');
          await page.getByRole('heading', { name: 'Timeline' }).waitFor();
          const exclusion = page.locator('[aria-label="Duplicate resolution evidence"]');
          await exclusion.waitFor({ state: 'visible' });
          await exclusion.getByRole('link', { name: excludedSale.transaction_id }).waitFor();
          await exclusion
            .getByRole('cell', { name: 'Copy excluded from Store Day totals' })
            .waitFor();
          await exclusion.getByRole('link', { name: retainedSale.transaction_id }).waitFor();
          await exclusion.getByRole('cell', { name: 'Original retained' }).waitFor();
          await exclusion.getByText(/Exact match confirmed across 9 fingerprint checks/).waitFor();
          const fingerprintChecks = exclusion.getByRole('table', {
            name: 'Duplicate fingerprint checks',
          });
          if ((await fingerprintChecks.getByRole('row').count()) !== 10)
            throw new Error('The agent did not expose every exact-duplicate fingerprint check');
          await fingerprintChecks
            .getByRole('row', { name: 'discount type, code, scope, and amount Matched' })
            .waitFor();
          await page.getByText(/Store Day Agent · #2/).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'exact-duplicate-resolution-case-desktop.png'),
            fullPage: true,
          });

          const storeDayPage = await context.newPage();
          await storeDayPage.setViewportSize({ width: viewport.width, height: viewport.height });
          await storeDayPage.goto(`${BASE}${expectedStoreDayPath}`, {
            waitUntil: 'domcontentloaded',
          });
          await storeDayPage
            .getByRole('heading', { name: new RegExp(demoStoreId) })
            .waitFor({ state: 'visible' });
          const salesTotalRow = storeDayPage.getByRole('row').filter({ hasText: 'Sales' }).last();
          await salesTotalRow.waitFor({ state: 'visible' });
          if ((await salesTotalRow.getByText('$25.00', { exact: true }).count()) !== 2)
            throw new Error(
              'The Store Day did not show $25.00 as both calculated and declared Sales'
            );
          await salesTotalRow.getByText('Balanced', { exact: true }).waitFor();
          await storeDayPage.getByText('Sales audit complete', { exact: true }).waitFor();
          await storeDayPage.getByText('0 open of 1', { exact: true }).waitFor();
          await storeDayPage.screenshot({
            path: path.join(OUTPUT, 'screens', 'exact-duplicate-resolution-store-day-desktop.png'),
            fullPage: true,
          });
          await storeDayPage.close();
        }
        if (process.env.UI_AUDIT_MULTI_STORE === '1' && item.route === '/store-days') {
          const firstStoreId = 'STORE-101';
          const secondStoreId = 'STORE-202';
          const firstStore = page.getByRole('row').filter({ hasText: firstStoreId });
          const secondStore = page.getByRole('row').filter({ hasText: secondStoreId });
          await firstStore.waitFor({ state: 'visible', timeout: 5000 });
          await secondStore.waitFor({ state: 'visible', timeout: 5000 });
          const [firstRowText, secondRowText] = await Promise.all([
            firstStore.innerText(),
            secondStore.innerText(),
          ]);
          if (!firstRowText.includes('Incomplete') || !firstRowText.includes('Needs review'))
            throw new Error(`First store readiness was not shown in its own row: ${firstRowText}`);
          if (!secondRowText.includes('Complete') || !secondRowText.includes('Clean'))
            throw new Error(
              `Second store readiness was not shown in its own row: ${secondRowText}`
            );
          const firstHref = await page
            .getByRole('link', { name: firstStoreId, exact: true })
            .getAttribute('href');
          const secondHref = await page
            .getByRole('link', { name: secondStoreId, exact: true })
            .getAttribute('href');
          const businessDate = selectedSource?.business_date || '2026-10-01';
          if (firstHref !== `/store-days/${firstStoreId}/${businessDate}`)
            throw new Error(`First Store Day link had the wrong scope: ${firstHref}`);
          if (secondHref !== `/store-days/${secondStoreId}/${businessDate}`)
            throw new Error(`Second Store Day link had the wrong scope: ${secondHref}`);
        }
        if (
          process.env.UI_AUDIT_VERIFY_AGENT_PROPOSAL_ROLE_GATE === '1' &&
          item.route === '/actions'
        ) {
          if (apiCalls.some((call) => call.startsWith('GET /api/agent/eligible')))
            throw new Error('Sales Auditor requested the Finance-only agent proposal endpoint');
          if (await page.getByRole('region', { name: 'Agent-proposed cases' }).count())
            throw new Error('Sales Auditor can see Finance-only agent proposals');
          if (await page.getByRole('button', { name: /Approve .* shown/ }).count())
            throw new Error('Sales Auditor can approve agent-proposed cases');
        } else if (process.env.UI_AUDIT_AGENT_PROPOSALS === '1' && item.route === '/actions') {
          const proposals = page.getByRole('region', { name: 'Agent-proposed cases' });
          await proposals.waitFor({ timeout: 5000 });
          for (const heading of [
            'Case type',
            'Recommendation',
            'Confidence',
            'Grounded finding',
            'Cited records',
            'Financial impact',
          ]) {
            await proposals.getByRole('columnheader', { name: heading, exact: true }).waitFor();
          }
          await proposals.getByText('Timing difference', { exact: true }).waitFor();
          await proposals.getByText(agentProposalFinding, { exact: true }).waitFor();
          await proposals
            .getByLabel(`2 cited records: ${agentProposalEvidenceIds.join(', ')}`, { exact: true })
            .waitFor();
          const evidenceLink = proposals.getByRole('link', {
            name: /Open case evidence/,
          });
          const evidenceHref = await evidenceLink.getAttribute('href');
          if (!evidenceHref?.endsWith('#records'))
            throw new Error('The agent proposal did not link directly to case evidence');
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'finance-agent-proposal-evidence_desktop.png'),
              fullPage: true,
            });
          }
          await page.goto(new URL(evidenceHref, BASE).toString(), { waitUntil: 'networkidle' });
          if (!page.url().endsWith('#records'))
            throw new Error(`Case evidence opened the wrong destination: ${page.url()}`);
          const recordsTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' });
          await recordsTab.waitFor();
          if ((await recordsTab.getAttribute('aria-pressed')) !== 'true')
            throw new Error('Opening case evidence did not select the Records & evidence view');
          const sourceTable = page.locator('.case-source-table');
          for (const [index, transaction] of (selectedSource?.transactions || [])
            .slice(0, 2)
            .entries()) {
            const recordId = agentProposalEvidenceIds[index];
            if (!recordId || recordId !== transaction.source_record_id)
              throw new Error('The proposal citation does not match the source record fixture');
            const row = sourceTable.locator('tbody tr').filter({ hasText: recordId });
            await row.waitFor({ state: 'visible' });
            await row.getByText(transaction.source, { exact: true }).waitFor();
            const displayedAmount = Math.abs(Number(transaction.amount)).toFixed(2);
            await row.getByText(displayedAmount, { exact: false }).waitFor();
            if (transaction.payment_reference)
              await row.getByText(transaction.payment_reference, { exact: true }).waitFor();
            if (transaction.source === 'Processor') {
              const settlementDate = transaction.source_payload?.next_cycle_settlement_at?.slice(
                0,
                10
              );
              if (settlementDate) await row.getByText(settlementDate, { exact: false }).waitFor();
            }
          }
          if ((await sourceTable.locator('tbody tr').count()) < 2)
            throw new Error('The proposal evidence view omitted one of its cited source records');
          const processorTransaction = selectedSource?.transactions?.find(
            (transaction) => transaction.source === 'Processor'
          );
          if (!processorTransaction?.source_payload) {
            throw new Error('The proposal fixture omitted the cited Processor source payload');
          }
          const processorHref = `/transactions/${encodeURIComponent(processorTransaction.transaction_id)}#source-record`;
          const processorLink = sourceTable.getByRole('link', {
            name: `Open source transaction ${processorTransaction.source_record_id}`,
          });
          if ((await processorLink.getAttribute('href')) !== processorHref) {
            throw new Error('The Processor source row did not link to its transaction record');
          }
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'finance-agent-proposal-case-evidence_desktop.png'
              ),
              fullPage: true,
            });
          }
          await page.goto(new URL(processorHref, BASE).toString(), { waitUntil: 'networkidle' });
          const transactionSource = page.locator('#transaction-source-record');
          await transactionSource.waitFor({ state: 'visible' });
          await transactionSource
            .getByText(processorTransaction.source_record_id, { exact: true })
            .waitFor();
          await transactionSource.getByText('Processed', { exact: true }).waitFor();
          await page.getByRole('button', { name: 'View original payload' }).click();
          const sourcePayload = page.getByRole('dialog', { name: 'Original payload as received' });
          await sourcePayload.waitFor();
          for (const field of [
            'Settled next cycle',
            'Cutoff at',
            'Oct 1, 2026, 1:00 PM',
            'Next cycle settlement at',
            'Oct 2, 2026, 9:00 AM',
          ]) {
            await sourcePayload.getByText(field, { exact: false }).waitFor();
          }
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'finance-agent-proposal-original-source-payload_desktop.png'
              ),
              fullPage: true,
            });
          }
          agentProposalFlowExercised = true;
          await page.goto(new URL('/actions', BASE).toString(), { waitUntil: 'networkidle' });
          const refreshedProposals = page.getByRole('region', { name: 'Agent-proposed cases' });
          await refreshedProposals.waitFor();
          await page.getByRole('button', { name: 'Approve 1 shown' }).waitFor();
          if (process.env.UI_AUDIT_SUBMIT_AGENT_PROPOSAL_APPROVAL === '1') {
            await page.getByRole('button', { name: 'Approve 1 shown' }).click();
            const confirmation = page.getByRole('dialog', {
              name: 'Approve agent-proposed cases',
            });
            await confirmation.waitFor();
            await confirmation.getByText('This applies to 1 case.').waitFor();
            await confirmation.getByRole('button', { name: 'Confirm' }).click();
            const approvalResult = page.getByRole('status', { name: 'Bulk action result' });
            await approvalResult
              .getByText(
                'Recommendation approval: 1 of 1 case approved. Approved cases remain open until their action and required validation are complete.'
              )
              .waitFor();
            const expectedCaseId = selectedActivity?.case_id || demoCaseId;
            if (
              agentProposalApprovalSubmission?.action !== 'approve' ||
              JSON.stringify(agentProposalApprovalSubmission?.ids) !==
                JSON.stringify([expectedCaseId])
            ) {
              throw new Error(
                `Agent approval submitted unexpected cases: ${JSON.stringify(agentProposalApprovalSubmission)}`
              );
            }
            if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
              await approvalResult.screenshot({
                path: path.join(
                  OUTPUT,
                  'screens',
                  'finance-agent-proposal-approved-open_desktop.png'
                ),
              });
            }
            agentProposalApprovalFlowExercised = true;
          }
        }
        if (process.env.UI_AUDIT_VERIFY_COMMAND_CENTER_DATE && item.route === '/') {
          const businessDate = page.getByLabel('Business date');
          await businessDate.fill('2026-11-04');
          await page.waitForFunction(
            () => new URLSearchParams(window.location.search).get('business_date') === '2026-11-04'
          );
          await page.waitForFunction(() =>
            window.performance
              .getEntriesByType('resource')
              .some((entry) => entry.name.includes('/api/command-center?business_date=2026-11-04'))
          );
          if (
            !apiCalls.some((call) => call.includes('/api/command-center?business_date=2026-11-04'))
          )
            throw new Error('The selected business date was not sent to the Command Center API');
          await page.getByText('Close for Nov 4', { exact: true }).waitFor();
          if (await page.getByText('No audit panels are available for this date').count())
            throw new Error('The selected date did not replace the empty dashboard state');
        }
        if (process.env.UI_AUDIT_CLICK_TEXT) {
          await page
            .locator('.case-tabs button')
            .filter({ hasText: process.env.UI_AUDIT_CLICK_TEXT })
            .first()
            .click({ timeout: 5000 });
          await page.waitForTimeout(250);
        }
        if (process.env.UI_AUDIT_VERIFY_AUDIT_TRAIL && item.route === '/audit') {
          await page.getByText('Chain intact.').waitFor({ timeout: 5000 });
          const resolvedRow = page
            .locator('tbody tr.ac-row')
            .filter({
              hasText: 'Finance closed Product case after corrected detail passed recheck',
            })
            .first();
          await resolvedRow.waitFor({ state: 'visible', timeout: 5000 });
          await resolvedRow.click();
          await page.getByText('a'.repeat(64), { exact: true }).waitFor({ state: 'visible' });
          await page.getByText('b'.repeat(64), { exact: true }).waitFor({ state: 'visible' });
          const caseLink = resolvedRow.getByRole('link', { name: 'Open' });
          if ((await caseLink.getAttribute('href')) !== `/cases/${demoCaseId}`)
            throw new Error('The audit event does not link to its case');

          await page.getByRole('button', { name: 'Next', exact: true }).click();
          await page.getByText('Page 2 of 2').waitFor();
          await page
            .getByText('Product-not-found case created from POS transaction', { exact: true })
            .waitFor({ state: 'visible' });
          await page.getByLabel('Event type').selectOption('CASE_CREATED');
          await page
            .getByText('Product-not-found case created from POS transaction', { exact: true })
            .waitFor({ state: 'visible' });
          if (
            await page
              .getByText('Finance closed Product case after corrected detail passed recheck', {
                exact: true,
              })
              .count()
          )
            throw new Error('The event-type filter left a nonmatching audit event visible');
          await page.getByRole('tab', { name: 'Integrity', exact: true }).click();
          await page.waitForFunction(() => {
            const query = new URL(window.location.href).searchParams;
            return query.get('tab') === 'integrity' && query.get('event_type') === 'CASE_CREATED';
          });
          await page.getByRole('tab', { name: 'Events', exact: true }).click();
          await page.waitForFunction(() => {
            const query = new URL(window.location.href).searchParams;
            return query.get('tab') === 'events' && query.get('event_type') === 'CASE_CREATED';
          });
          if ((await page.getByLabel('Event type').inputValue()) !== 'CASE_CREATED')
            throw new Error('The Events filter was not restored after switching audit tabs');
          if (
            !apiCalls.some((call) => {
              if (!call.startsWith('GET /api/audit/page?')) return false;
              return new URL(call.slice(4), BASE).searchParams.get('event_type') === 'CASE_CREATED';
            })
          )
            throw new Error('Returning to Events did not reload the selected event filter');
          await page.getByRole('button', { name: '7 days', exact: true }).click();
          const exportRequest = page.waitForEvent('download');
          await page.getByRole('button', { name: 'Export filtered CSV', exact: true }).click();
          const downloadedAudit = await exportRequest;
          if (downloadedAudit.suggestedFilename() !== 'audit-trail.csv')
            throw new Error(
              `Unexpected audit export filename: ${downloadedAudit.suggestedFilename()}`
            );
          if (
            !apiCalls.some(
              (call) =>
                call.startsWith('GET /api/audit/export?') &&
                call.includes('event_type=CASE_CREATED') &&
                call.includes('date_from=') &&
                call.includes('date_to=') &&
                call.includes('format=csv')
            )
          )
            throw new Error('The audit export did not preserve its active filters');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'audit-trail-filtered-export_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_CONFIGURED_RISK_CASE &&
          item.route === `/cases/${configuredRiskCaseId}`
        ) {
          await page
            .getByRole('heading', {
              name: new RegExp(configuredRiskScenario.caseTitle),
              exact: false,
            })
            .waitFor({ state: 'visible' });
          const reviewFocus = page.getByRole('region', { name: 'Review focus' });
          await reviewFocus
            .getByRole('note', {
              name: 'Review signal only; it does not establish fraud or intent.',
            })
            .waitFor({ state: 'visible' });
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              `configured-${configuredRiskScenario.slug}-review-focus_desktop.png`
            ),
            fullPage: true,
          });
          await page.getByRole('button', { name: /Activity & notes/ }).click();
          await page
            .getByText('Current approved transaction-rule context', { exact: true })
            .waitFor({ state: 'visible' });
          await page
            .getByText(
              'The current definition does not establish which rule revision was applied at detection.',
              { exact: true }
            )
            .waitFor({ state: 'visible' });
          await page
            .getByText('Transaction amount is greater than 1000', { exact: true })
            .waitFor({ state: 'visible' });
          if ((await page.locator('body').innerText()).includes('transaction_amount')) {
            throw new Error('The rule condition leaked an internal field name into the case UI.');
          }
          await page
            .getByText(configuredRiskScenario.evidenceSummary, { exact: false })
            .waitFor({ state: 'visible' });
          await page.getByText(/Applied rule revision/).waitFor({ state: 'visible' });
          const ruleContextViewport = await page
            .locator('.case-transaction-rule-table')
            .evaluate((table) => {
              const viewport = table.closest('.table-scroll');
              return viewport
                ? { scrollWidth: viewport.scrollWidth, clientWidth: viewport.clientWidth }
                : null;
            });
          if (
            !ruleContextViewport ||
            ruleContextViewport.scrollWidth > ruleContextViewport.clientWidth + 1
          )
            throw new Error('Configured rule history still requires horizontal scrolling');
          const renderedRiskEvidence = await page.locator('body').innerText();
          if (
            !renderedRiskEvidence.includes(configuredRiskRuleRecordId) ||
            !configuredRiskSourceRecordIds.every((sourceRecordId) =>
              renderedRiskEvidence.includes(sourceRecordId)
            ) ||
            !renderedRiskEvidence.includes(`release-${configuredRiskScenario.slug}-21`)
          )
            throw new Error(
              'The risk review did not show the matching rule and source evidence IDs'
            );
          if (await page.getByRole('heading', { name: /Fraud confirmed/i }).count())
            throw new Error(
              'The risk-pattern review was incorrectly presented as a fraud conclusion'
            );
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              `configured-${configuredRiskScenario.slug}-rule-history_desktop.png`
            ),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_EXPAND_ACTIVITY && item.route === '/audit') {
          await page.getByRole('tab', { name: 'Agent activity' }).click();
          const agentRun = page
            .locator('tbody tr')
            .filter({ hasText: 'Investigation completed' })
            .first();
          await agentRun.waitFor({ state: 'visible', timeout: 5000 });
          if (/Request Evidence|source records for retrieval/i.test(await agentRun.innerText()))
            throw new Error('Agent activity exposed a retired request-evidence recommendation');
          await agentRun.click();
          const toolSteps = page.getByRole('region', { name: 'Agent tool steps' });
          if (await toolSteps.count()) {
            await toolSteps.scrollIntoViewIfNeeded();
          } else {
            const noLookups = page.getByRole('note').filter({
              hasText:
                'No run detail was retained for this event; evidence lookups and findings cannot be verified from this activity record.',
            });
            await noLookups.waitFor({ timeout: 5000 });
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-run-detail_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_UNKNOWN_LOOKUP_STATUS === '1' && item.route === '/audit') {
          await page.getByRole('tab', { name: 'Agent activity' }).click();
          const agentRun = page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Investigation agent run' })
            .first();
          await agentRun.waitFor({ state: 'visible', timeout: 5000 });
          await agentRun.click();
          const toolSteps = page.getByRole('region', { name: 'Agent tool steps' });
          await toolSteps.waitFor({ timeout: 5000 });
          await toolSteps.getByText('Status not recorded', { exact: true }).waitFor();
          if (await toolSteps.getByText('Completed', { exact: true }).count()) {
            throw new Error('An unknown evidence lookup status was shown as Completed');
          }
          await toolSteps
            .getByRole('note')
            .filter({
              hasText:
                'This saved run is missing lookup inputs, status, or result counts, so a reviewer cannot fully verify its checks.',
            })
            .waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-activity-unknown-lookup-status_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_REJECTED_CITATION_TRACE === '1' && item.route === '/audit') {
          await page.getByRole('tab', { name: 'Agent activity' }).click();
          const agentRun = page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Investigation agent run' })
            .first();
          await agentRun.waitFor({ state: 'visible', timeout: 5000 });
          await agentRun.click();
          await page
            .getByText('The product reference is missing; transaction detail lookup failed.', {
              exact: true,
            })
            .waitFor();
          const citations = page.locator('.act-citations').filter({ hasText: 'SOURCE-1' }).first();
          await citations.waitFor();
          if ((await citations.innerText()).includes('GHOST-9')) {
            throw new Error('An unreturned citation was shown as evidence supporting the finding');
          }
          const rejectedCitation = page.getByRole('note').filter({
            hasText:
              'Rejected citations: GHOST-9. These IDs were not returned by the recorded evidence lookups; related claims remain inconclusive.',
          });
          await rejectedCitation.waitFor();
          const toolSteps = page.getByRole('region', { name: 'Agent tool steps' });
          const productLookup = toolSteps
            .getByRole('row')
            .filter({ hasText: 'Product table lookup' });
          await productLookup.waitFor();
          if (!(await productLookup.innerText()).includes('Completed · 0 records')) {
            throw new Error('The Product lookup did not show its completed zero-record result');
          }
          const failedLookup = toolSteps
            .getByRole('row')
            .filter({ hasText: 'List transaction details' });
          const failedLookupText = await failedLookup.innerText();
          if (
            !failedLookupText.includes('Failed') ||
            !failedLookupText.includes('No result returned')
          ) {
            throw new Error(
              'The failed transaction lookup did not show that it returned no result'
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-activity-rejected-citation_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_EXPAND_EVIDENCE_FALLBACK && item.route === '/audit') {
          await page.getByRole('tab', { name: 'Agent activity' }).click();
          const fallbackRow = page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Evidence recheck' })
            .first();
          await fallbackRow.waitFor({ state: 'visible', timeout: 5000 });
          await fallbackRow.click();
          const toolSteps = page.getByRole('region', { name: 'Agent tool steps' });
          await toolSteps.waitFor({ timeout: 5000 });
          if (
            !(await toolSteps.getByText('Case store and business date', { exact: false }).count())
          ) {
            throw new Error('Evidence fallback inputs are not visible in the agent step table');
          }
          if (process.env.UI_AUDIT_ASSERT_RECORD_COUNT_COPY === '1') {
            const stepText = await toolSteps.innerText();
            if (/\b1 records\b/.test(stepText) || !/\b1 record\b/.test(stepText)) {
              throw new Error('Evidence lookup record counts use incorrect singular/plural copy');
            }
          }
          await toolSteps.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-evidence-recheck-detail_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_AGENT_PROVIDER_FAILURE_TRACE === '1' && item.route === '/audit') {
          await page.getByRole('tab', { name: 'Agent activity' }).click();
          const attention = page.getByRole('button', { name: /Needs attention/ });
          await attention.waitFor({ state: 'visible', timeout: 5000 });
          const attentionCount = Number(await attention.locator('b').innerText());
          if (!Number.isFinite(attentionCount) || attentionCount < 1) {
            throw new Error(
              `The saved provider failure was omitted from Needs attention: ${await attention.innerText()}`
            );
          }
          const failureRow = page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Provider unavailable' })
            .first();
          await failureRow.waitFor({ state: 'visible', timeout: 5000 });
          await failureRow.click();
          await page
            .getByText(
              'Run failed: Agent provider returned a service error (HTTP 503); no findings were returned.',
              { exact: true }
            )
            .waitFor({ timeout: 5000 });
          const toolSteps = page.getByRole('region', { name: 'Agent tool steps' });
          await toolSteps.waitFor({ timeout: 5000 });
          await toolSteps.getByText('Product table lookup', { exact: true }).waitFor();
          await toolSteps.getByText('Completed', { exact: true }).waitFor();
          await toolSteps.getByText('0 records', { exact: false }).waitFor();
          await attention.click();
          await page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Provider unavailable' })
            .first()
            .waitFor({ state: 'visible', timeout: 5000 });
          if ((await attention.getAttribute('aria-pressed')) !== 'true') {
            throw new Error('Needs attention did not enable its failure-only filter');
          }
          await page
            .locator('tbody tr.ac-row')
            .filter({ hasText: 'Provider unavailable' })
            .first()
            .click();
          await page
            .getByText(
              'Run failed: Agent provider returned a service error (HTTP 503); no findings were returned.',
              { exact: true }
            )
            .waitFor({ timeout: 5000 });
          if (await page.getByText(/authorization|API key|secret/i).count()) {
            throw new Error('The agent failure trace exposed provider credentials or secrets');
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-provider-failure-trace-desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_CASE_QUEUE_FILTERS === '1' && item.route === '/cases') {
          const caseNumber = selectedActivity?.case_number || 'DEMO-CASE';
          await page
            .getByRole('link', { name: caseNumber, exact: true })
            .waitFor({ state: 'visible' });
          const highPriority = page.getByRole('button', { name: 'High', exact: true });
          await highPriority.click();
          if ((await highPriority.getAttribute('aria-pressed')) !== 'true')
            throw new Error('The High priority filter did not become selected');
          const highPriorityRequest = () =>
            apiCalls.some((call) => {
              if (!call.startsWith('GET /api/action-center/cases?')) return false;
              return new URL(call.slice(4), BASE).searchParams.get('priority') === 'High';
            });
          const filterDeadline = Date.now() + 5000;
          while (!highPriorityRequest() && Date.now() < filterDeadline)
            await page.waitForTimeout(50);
          if (!highPriorityRequest())
            throw new Error('Selecting High priority did not send the filter to the case queue');
          await page
            .getByRole('link', { name: caseNumber, exact: true })
            .waitFor({ state: 'visible' });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'case-queue-high-priority-filter_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('button', { name: 'All priorities', exact: true }).click();
          await page.waitForFunction(
            () => !new URL(window.location.href).searchParams.has('priority')
          );
          await page
            .getByRole('link', { name: caseNumber, exact: true })
            .waitFor({ state: 'visible' });
        }
        if (process.env.UI_AUDIT_OPEN_SAMPLE_CASE && item.route === '/cases') {
          const caseNumber = selectedActivity?.case_number || 'DEMO-CASE';
          const caseLink = page.getByRole('link', { name: caseNumber, exact: true });
          await caseLink.waitFor({ state: 'visible' });
          await caseLink.click();
          await page.waitForURL(`**/cases/${encodeURIComponent(demoCaseId)}`, { timeout: 5000 });
          await page.getByText(caseNumber, { exact: false }).waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'case-queue-opened-case_desktop.png'),
            fullPage: true,
          });
          if (process.env.UI_AUDIT_CASE_TO_STORE_DAY === '1') {
            const businessDate = selectedSource?.business_date || '2026-10-01';
            const storeDayPath = `/store-days/${encodeURIComponent(demoStoreId)}/${encodeURIComponent(
              businessDate
            )}`;
            const storeDayLink = page.getByRole('link', { name: 'View Store Day', exact: true });
            if ((await storeDayLink.getAttribute('href')) !== storeDayPath)
              throw new Error(
                `Case Store Day link did not preserve Store and date: ${await storeDayLink.getAttribute('href')}`
              );
            await storeDayLink.click();
            await page.waitForURL(`**${storeDayPath}`, { timeout: 5000 });
            const storeDayHeadingDate = new Intl.DateTimeFormat('en-US', {
              dateStyle: 'long',
              timeZone: 'UTC',
            }).format(new Date(`${businessDate}T00:00:00Z`));
            await page
              .getByRole('heading', {
                name: `${demoStoreId} · ${storeDayHeadingDate}`,
                exact: false,
              })
              .waitFor({ state: 'visible', timeout: 5000 });
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'case-to-store-day_desktop.png'),
              fullPage: true,
            });
            await page.getByRole('button', { name: 'Review close readiness' }).click();
            const closureTab = page.getByRole('tab', { name: /Closure/ });
            await closureTab.waitFor({ state: 'visible' });
            if ((await closureTab.getAttribute('aria-selected')) !== 'true')
              throw new Error('Review close readiness did not open the Store Day Closure tab');
            await page.getByText('Operational close is not ready.', { exact: true }).waitFor({
              state: 'visible',
            });
            if (await page.getByRole('button', { name: 'Request operational close' }).count())
              throw new Error(
                'The Store Day offered a close request while readiness blockers remain'
              );
            if (await page.getByLabel('Evidence basis').count())
              throw new Error('The blocked Store Day exposed a close-request evidence form');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'case-to-store-day-close-readiness_desktop.png'),
              fullPage: true,
            });
          }
        }
        if (caseSlaAudit && item.route === '/cases') {
          const workload = page.locator('.case-queue-summary');
          const workloadText = await workload.innerText();
          if (
            !/2\s+all cases\s+2\s+not closed\s+1\s+decision or validation\s+0\s+closed/.test(
              workloadText
            )
          ) {
            throw new Error(
              `Case workload summary does not match both visible cases: ${workloadText}`
            );
          }
          const overdueCase = page.getByRole('row', { name: /DEMO-SLA-OVERDUE/ });
          const atRiskCase = page.getByRole('row', { name: /DEMO-SLA-AT-RISK/ });
          await overdueCase.getByText('SLA overdue', { exact: true }).waitFor();
          await overdueCase.getByText('Review recommendation', { exact: true }).waitFor();
          await atRiskCase.getByText('SLA due soon', { exact: true }).waitFor();
          await atRiskCase.getByText('Complete evidence', { exact: true }).waitFor();
          if (await overdueCase.getByText('SLA due soon', { exact: true }).count()) {
            throw new Error('The overdue case displayed the at-risk SLA state');
          }
          if (await atRiskCase.getByText('SLA overdue', { exact: true }).count()) {
            throw new Error('The at-risk case displayed the overdue SLA state');
          }
        }
        if (process.env.UI_AUDIT_TAB && targetPath.startsWith('/cases/')) {
          const caseTab = page
            .locator('.case-tabs button')
            .filter({ hasText: process.env.UI_AUDIT_TAB });
          if (await caseTab.count()) {
            await caseTab.first().click({ timeout: 5000 });
          } else {
            await page
              .getByRole('tab', { name: new RegExp(process.env.UI_AUDIT_TAB, 'i') })
              .first()
              .click({ timeout: 5000 });
          }
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              `case-${process.env.UI_AUDIT_TAB.toLowerCase().replace(/[^a-z0-9]+/g, '-')}-desktop.png`
            ),
            fullPage: true,
          });
          if (process.env.UI_AUDIT_TAB === 'Activity & notes') {
            await page.locator('#main-content').evaluate((element) => {
              element.scrollTop = element.scrollHeight;
            });
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'case-activity-notes-bottom-desktop.png'),
              fullPage: true,
            });
          }
        }
        if (
          process.env.UI_AUDIT_TOTAL_HISTORY_FROM_MISC === '1' &&
          item.route.startsWith('/store-days/')
        ) {
          const miscGroup = page.getByRole('region', { name: 'Miscellaneous' });
          const taxRow = miscGroup.getByRole('row').filter({ hasText: 'Demo tax collected' });
          const salesGroup = page.getByRole('region', { name: 'Sales' });
          await taxRow.waitFor({ state: 'visible', timeout: 5000 });
          if (await salesGroup.getByRole('row').filter({ hasText: 'Demo tax collected' }).count())
            throw new Error('The miscellaneous tax total appeared in the Sales group');
          if (!(await salesGroup.getByRole('row').filter({ hasText: 'Demo store sales' }).count()))
            throw new Error('The configured sales total was not shown in the Sales group');
          await miscGroup.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-miscellaneous-totals-desktop.png'),
          });
          const historyLink = taxRow.getByRole('link', { name: 'Total audit trail' });
          await historyLink.waitFor({ state: 'visible' });
          await historyLink.click();
          await page.waitForURL(
            (url) => url.pathname === '/totals' && url.searchParams.get('tab') === 'trail',
            { timeout: 5000 }
          );
          const historyTab = page.getByRole('tab', { name: 'Total audit trail' });
          await historyTab.waitFor({ state: 'visible' });
          if (
            (await historyTab.getAttribute('aria-selected')) !== 'true' ||
            !(await historyTab.evaluate((element) => element.classList.contains('on')))
          )
            throw new Error('The miscellaneous-total link did not open the Total audit trail tab');
          const historyUrl = new URL(page.url());
          for (const [key, expected] of Object.entries({
            store_id: demoStoreId,
            date_from: selectedSource?.business_date || '2026-10-01',
            date_to: selectedSource?.business_date || '2026-10-01',
            total_name: 'Demo tax collected',
            level: 'Store',
          })) {
            if (historyUrl.searchParams.get(key) !== expected)
              throw new Error(`Total history did not preserve ${key}=${expected}`);
          }
          await page.getByRole('row').filter({ hasText: 'Demo tax collected' }).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'total-audit-trail-from-misc-desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_OPEN_STORE_DAY && item.route === '/store-days') {
          await page.getByRole('button', { name: 'Open Store Day', exact: true }).click();
          await page.getByRole('heading', { name: 'Open a Store Day' }).waitFor();
          const storeSelect = page.getByRole('combobox', { name: 'Store' }).first();
          await storeSelect.click();
          await page.getByRole('option', { name: demoStoreId, exact: true }).click();
          const scenarioDate = selectedSource?.business_date || '2026-10-01';
          await page.getByLabel('Business date').fill(scenarioDate);
          await page.getByRole('button', { name: 'Open Store Day', exact: true }).click();
          await page
            .getByText(
              `Opened ${demoStoreId} · ${scenarioDate}. Re-total it once its data has loaded.`
            )
            .waitFor({ timeout: 5000 });
          await page.waitForURL(`**/store-days/${demoStoreId}/${scenarioDate}`, { timeout: 5000 });
          await page
            .getByRole('heading', {
              name: `${demoStoreId} · ${displayBusinessDate(scenarioDate)}`,
              exact: false,
            })
            .waitFor({ timeout: 5000 });
          if (
            openStoreDaySubmission?.store_id !== demoStoreId ||
            openStoreDaySubmission?.business_date !== scenarioDate
          )
            throw new Error(
              `Unexpected Store Day opening request: ${JSON.stringify(openStoreDaySubmission)}`
            );
        }
        if (process.env.UI_AUDIT_VERIFY_STUCK_STORE_DAY && item.route === '/store-days') {
          const businessDate = selectedSource?.business_date || '2026-10-01';
          const daysOpen = Math.max(
            0,
            Math.floor(
              (Date.parse('2026-12-03T00:00:00Z') - Date.parse(`${businessDate}T00:00:00Z`)) /
                86400000
            )
          );
          await page.getByRole('tab', { name: /Needs review/ }).click();
          const stuckRow = page.getByRole('row').filter({ hasText: demoStoreId });
          await stuckRow.waitFor({ state: 'visible' });
          await stuckRow.getByText(businessDate, { exact: true }).waitFor();
          await stuckRow.getByRole('cell', { name: String(daysOpen), exact: true }).waitFor();
        }
        if (failedAuditQueueFlow && item.route === '/store-days') {
          await page.getByRole('tab', { name: /Failed audits/ }).click();
          const failedJob = page.getByText('Audit job failed (RuntimeError)', { exact: true });
          await failedJob.waitFor({ state: 'visible' });
          await page.getByText('2026-10-01', { exact: true }).waitFor({ state: 'visible' });
          const retryButton = page.getByRole('button', {
            name: `Retry audit job for ${demoStoreId} on 2026-10-01`,
          });
          await retryButton.waitFor({ state: 'visible' });
          if (await page.getByRole('button', { name: /skip|dismiss/i }).count())
            throw new Error('The failed audit queue offered to dismiss rather than retry the job');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'failed-audit-queue_desktop.png'),
            fullPage: true,
          });
          await retryButton.click();
          await page
            .getByText('No audit has failed', { exact: true })
            .waitFor({ state: 'visible' });
          const retryCalls = apiCalls.filter(
            (call) => call === 'POST /api/audit-jobs/ui-audit-failed-job/retry'
          );
          if (retryCalls.length !== 1 || failedAuditJobRetryCount !== 1)
            throw new Error(`Expected one failed-audit retry, observed ${retryCalls.length}`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'failed-audit-queue-recovered_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_STORE_DAY_FILTERS === '1' && item.route === '/store-days') {
          await page.getByRole('button', { name: /More filters/ }).click();
          for (const label of [
            'Data status',
            'Source reconciliation',
            'Overall audit',
            'Audit status',
          ])
            await page.getByLabel(label).waitFor({ state: 'visible' });

          const auditStatus = page.getByLabel('Audit status');
          await auditStatus.selectOption('HQ Errors Pending');
          await page.waitForFunction(() =>
            [...document.querySelectorAll('label.filter-field')].some(
              (label) =>
                label.textContent?.trim().startsWith('Audit status') &&
                label.querySelector('select')?.value === 'HQ Errors Pending'
            )
          );
          const filterRequest = () =>
            apiCalls.some((call) => {
              if (!call.startsWith('GET /api/store-days?')) return false;
              const requestUrl = new URL(call.slice(4), BASE);
              return requestUrl.searchParams.get('audit_status') === 'HQ Errors Pending';
            });
          const filterDeadline = Date.now() + 5000;
          while (!filterRequest() && Date.now() < filterDeadline) await page.waitForTimeout(50);
          if (!filterRequest())
            throw new Error(
              'Selecting Audit status did not send the filter to the Store Day queue'
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-queue-filters_desktop.png'),
            fullPage: true,
          });

          await page.getByRole('button', { name: 'Clear filters' }).click();
          await page.waitForFunction(() =>
            [...document.querySelectorAll('label.filter-field')].some(
              (label) =>
                label.textContent?.trim().startsWith('Audit status') &&
                label.querySelector('select')?.value === ''
            )
          );
        }
        if (process.env.UI_AUDIT_VERIFY_EVIDENCE_PROVENANCE && item.route.startsWith('/cases/')) {
          const recordsTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' });
          await recordsTab.click();
          if ((await recordsTab.getAttribute('aria-pressed')) !== 'true')
            throw new Error('The Records & evidence section did not become the selected case tab');
          for (const transaction of selectedSource?.transactions || []) {
            const productCode =
              transaction.lines?.[0]?.item_code || transaction.source_payload?.item_code;
            for (const [label, value] of [
              ['POS source record ID', transaction.source_record_id],
              ['transaction ID', transaction.transaction_id],
              ['POS Product code', productCode],
            ]) {
              if (!value) continue;
              await page
                .getByText(String(value), { exact: false })
                .first()
                .waitFor({ state: 'visible' });
              if (!(await page.getByText(String(value), { exact: false }).count()))
                throw new Error(`Records & evidence omitted ${label}: ${value}`);
            }
          }
          const productEvidence = page
            .locator('.case-evidence-table tbody tr')
            .filter({ hasText: 'Product table lookup' })
            .first();
          await productEvidence.waitFor({ state: 'visible' });
          const rowText = await productEvidence.innerText();
          const catalogSnapshotIds = (selectedSource?.catalog_snapshots || [])
            .map((snapshot) => snapshot.event_id)
            .filter(Boolean);
          if (catalogSnapshotIds.length > 0) {
            for (const snapshotId of catalogSnapshotIds) {
              if (!rowText.includes(snapshotId))
                throw new Error(`Product table evidence omitted catalog snapshot ${snapshotId}`);
            }
            if (!rowText.includes('Source record; no transaction link.'))
              throw new Error(
                'A catalog snapshot without a transaction link was described incorrectly'
              );
          } else {
            if (!rowText.includes('Unavailable') || !rowText.includes('None linked'))
              throw new Error(`Product table evidence overstated its provenance: ${rowText}`);
            for (const sourceId of (selectedSource?.transactions || []).map(
              (transaction) => transaction.source_record_id
            )) {
              if (sourceId && rowText.includes(sourceId))
                throw new Error(
                  `Product table evidence linked an unrelated transaction source ${sourceId}`
                );
            }
          }
        }
        if (process.env.UI_AUDIT_POS_SUPPRESSED_EVIDENCE && item.route.startsWith('/cases/')) {
          await page.locator('.case-tabs button').filter({ hasText: 'Records & evidence' }).click();
          const row = page
            .locator('.case-evidence-table tbody tr')
            .filter({ hasText: 'Recovered POS Product code' });
          await row.getByText('Partial', { exact: true }).waitFor();
          await row
            .getByText('The linked source record confirms the Product code was suppressed.')
            .waitFor();
          await row
            .getByText(
              'Request a POS status or mapping correction, then refresh the source record and revalidate.'
            )
            .waitFor();
          if (!(await row.innerText()).includes(demoFallbackSourceRecordIds[0]))
            throw new Error(
              'The recovered-code evidence gap did not link to its supporting POS record'
            );
          if (await row.getByRole('button', { name: 'Provide evidence', exact: true }).count())
            throw new Error(
              'A partial POS source-correction requirement offered manual evidence entry'
            );
          await row.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'pos_suppressed_evidence_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_GATE) {
          await page
            .getByText(/Approval is blocked until required source data is available/)
            .waitFor();
          const approve = page.getByRole('button', {
            name: 'Approve manual review',
            exact: true,
          });
          if (!(await approve.isDisabled()))
            throw new Error(
              'Finance could approve an agent recommendation with incomplete evidence'
            );
          if (!(await page.getByRole('button', { name: 'Escalate', exact: true }).isEnabled()))
            throw new Error('The auditor could not escalate a recommendation blocked on evidence');
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'agent-incomplete-evidence-decision-gate_desktop.png'
            ),
            fullPage: true,
          });
          await page.getByRole('button', { name: 'Review evidence', exact: true }).click();
          if (
            (await page
              .locator('.case-tabs button')
              .filter({ hasText: 'Records & evidence' })
              .getAttribute('aria-pressed')) !== 'true'
          )
            throw new Error('Review evidence did not open the evidence tab');
        }
        if (process.env.UI_AUDIT_VERIFY_FINANCE_HANDOFF && item.route.startsWith('/cases/')) {
          await page.getByRole('heading', { name: 'Finance posting reference' }).waitFor();
          await page.getByText('Managed in Finance', { exact: true }).waitFor();
          const totalsLink = page.getByRole('link', { name: 'Open audited totals' });
          await totalsLink.waitFor();
          if ((await totalsLink.getAttribute('href')) !== '/exports?dataset=audited_totals')
            throw new Error('The Finance posting reference did not link to audited totals exports');
          if (await page.getByRole('button', { name: /investigation/i }).count())
            throw new Error('A Finance posting reference exposed an agent investigation action');
          if (await page.locator('.case-tabs').count())
            throw new Error('A Finance posting reference exposed Sales Audit investigation tabs');
        }
        if (process.env.UI_AUDIT_RUN_INVESTIGATION && item.route.startsWith('/cases/')) {
          const run = page.getByRole('button', { name: /^(Run|Re-run) investigation$/ });
          await run.click();
          await page
            .getByText(
              'Investigation run recorded. Check Activity & notes for its result and any evidence gaps.'
            )
            .waitFor({ timeout: 10000 });
          await run.waitFor({ state: 'visible', timeout: 10000 });
          if (await run.isDisabled())
            throw new Error('The investigation action stayed disabled after it finished');
          const investigationCalls = apiCalls.filter(
            (call) => call === `POST /api/cases/${demoCaseId}/investigate`
          );
          if (investigationCalls.length !== 1)
            throw new Error(`Expected one investigation request, got ${investigationCalls.length}`);
        }
        if (process.env.UI_AUDIT_VERIFY_FINDINGS_VISIBLE && item.route.startsWith('/cases/')) {
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const findingsRegions = page.getByRole('region', { name: 'Investigation findings' });
          const regionCount = await findingsRegions.count();
          if (demoFindings.length === 0) {
            await page
              .getByText(
                /could not complete its review\. automated checks found no confirmed cause/i
              )
              .waitFor();
            if (regionCount > 0)
              throw new Error('The case showed findings even though the agent returned none');
          } else if (regionCount === 0) {
            throw new Error('The case has investigation findings but none are shown on the page');
          }
          for (let index = 0; index < regionCount; index += 1) {
            const region = findingsRegions.nth(index);
            await region.getByRole('heading', { name: 'Investigation findings' }).waitFor();
            if (await region.locator('details, summary').count())
              throw new Error('Investigation findings are hidden behind a disclosure control');
            const findings = region.locator('li');
            const findingCount = await findings.count();
            if (findingCount === 0)
              throw new Error('The investigation findings heading has no visible findings');
            for (let findingIndex = 0; findingIndex < findingCount; findingIndex += 1) {
              if (!(await findings.nth(findingIndex).isVisible()))
                throw new Error(`Investigation finding ${findingIndex + 1} is not visible`);
            }
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_PRODUCT_FALLBACK_FINDING &&
          item.route.startsWith('/cases/')
        ) {
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const finding = page
            .getByRole('region', { name: 'Investigation findings' })
            .getByRole('listitem')
            .filter({ hasText: 'Product code absent from applied Product snapshot' });
          await finding.waitFor({ state: 'visible' });
          if (process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1') {
            await finding.getByText(/^Supported finding$/i).waitFor();
          } else {
            await finding.getByText(/^Historical · supported$/i).waitFor();
            await finding.getByText(/Current status: unverified/i).waitFor();
          }
          await page
            .getByText(/Effective-date history is not recorded/i)
            .first()
            .waitFor();
          if (
            await page
              .locator('.case-investigation-findings details, .case-investigation-findings summary')
              .count()
          )
            throw new Error('The grounded Product finding was hidden behind a disclosure control');
          const resolutionPaths = page.getByRole('region', { name: 'Product resolution paths' });
          await resolutionPaths.waitFor({ state: 'visible' });
          const resolutionTable = resolutionPaths.getByRole('table', {
            name: 'Product resolution paths',
          });
          if (process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1') {
            await resolutionTable.getByRole('row', { name: /POS code may be wrong/ }).waitFor();
            await resolutionTable.getByRole('row', { name: /Product may be missing/ }).waitFor();
            const correctionLink = resolutionPaths.getByRole('link', {
              name: 'Propose Product correction',
            });
            if (
              (await correctionLink.getAttribute('href')) !==
              `/corrections/new?kind=Item&transaction_id=${encodeURIComponent(selectedTransaction.transaction_id)}&case_id=${encodeURIComponent(demoCaseId)}`
            )
              throw new Error('The governed Product correction path lost its transaction or case');
            const productLink = resolutionPaths.getByRole('link', {
              name: 'Open Product batch upload',
            });
            const productUrl = new URL((await productLink.getAttribute('href')) || '', BASE);
            if (
              productUrl.pathname !== '/foundation' ||
              productUrl.searchParams.get('tab') !== 'products' ||
              productUrl.searchParams.get('case_id') !== demoCaseId ||
              productUrl.searchParams.get('store_id') !== demoStoreId ||
              productUrl.searchParams.get('business_date') !==
                (selectedSource?.business_date || '2026-10-01') ||
              productUrl.searchParams.get('code') !== selectedTransaction.lines?.[0]?.item_code ||
              productUrl.searchParams.get('transaction_id') !== selectedTransaction.transaction_id
            )
              throw new Error(
                'The Product setup path lost its Product, case, transaction, or date'
              );
          } else {
            await resolutionTable
              .getByRole('row', { name: /Source Product code not verified/ })
              .waitFor();
            if (
              (await resolutionPaths
                .getByRole('link', { name: 'Propose Product correction' })
                .count()) ||
              (await resolutionPaths
                .getByRole('link', { name: 'Open Product batch upload' })
                .count())
            )
              throw new Error(
                'Unverified source Product code exposed a remedy before evidence review'
              );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'product-resolution-paths-desktop.png'),
            fullPage: true,
          });
          const citation = finding.getByRole('link', {
            name: /Open cited evidence Product table lookup/,
          });
          if ((await citation.count()) === 0) {
            const links = await finding.locator('a').evaluateAll((anchors) =>
              anchors.map((anchor) => ({
                text: anchor.textContent?.trim(),
                label: anchor.getAttribute('aria-label'),
                href: anchor.getAttribute('href'),
              }))
            );
            throw new Error(
              `Product finding citations were not labeled as Product table evidence: ${JSON.stringify(links)}`
            );
          }
          await citation.click();
          const recordsTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' });
          if ((await recordsTab.getAttribute('aria-pressed')) !== 'true')
            throw new Error('The Product snapshot citation did not open Records & evidence');
        }
        if (
          process.env.UI_AUDIT_VERIFY_HISTORICAL_PRODUCT_FINDING &&
          item.route.startsWith('/cases/')
        ) {
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const findings = page.getByRole('region', { name: 'Investigation findings' });
          await findings.getByText(/Historical · supported/).waitFor({ state: 'visible' });
          const currentStatus = findings.getByText(
            /The latest review did not compare the linked POS Product code/
          );
          await currentStatus.waitFor({ state: 'visible' });
          const resolutionPaths = page.getByRole('region', { name: 'Product resolution paths' });
          if (
            (await resolutionPaths
              .getByRole('link', { name: 'Propose Product correction' })
              .count()) ||
            (await resolutionPaths.getByRole('link', { name: 'Open Product batch upload' }).count())
          )
            throw new Error(
              'Unverified source Product code exposed a correction or Product-setup action'
            );
          await currentStatus.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'historical-product-finding-overview_desktop.png'),
            fullPage: false,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_PRODUCT_CODE_MISMATCH &&
          selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog' &&
          item.route.startsWith('/cases/')
        ) {
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const paths = page.getByRole('region', { name: 'Product resolution paths' });
          await paths
            .getByText('POS and normalized Product codes differ', { exact: true })
            .waitFor();
          await paths
            .getByText(/POS reports SKU-NEW; the transaction line uses D335774F58F-SKU-NEW/)
            .waitFor();
          await paths
            .getByText(
              /Do not propose Product setup or a correction until the codes are reconciled/
            )
            .waitFor();
          for (const action of ['Propose Product correction', 'Open Product batch upload']) {
            if (await paths.getByRole('link', { name: action, exact: true }).count())
              throw new Error(
                `A source/Product code mismatch exposed ${action} before reconciliation`
              );
          }
          const sourceTable = page.locator('.case-source-table');
          if (await sourceTable.getByRole('link', { name: /Propose Product correction/ }).count())
            throw new Error(
              'The source-record table exposed a Product correction before code reconciliation'
            );
          await page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' })
            .first()
            .click();
          const sourceDetails = page.locator('section[aria-label="POS source Product details"]');
          await sourceDetails.getByText('SKU-NEW', { exact: true }).waitFor();
          await page
            .locator('section[aria-label^="Item lines for transaction"]')
            .getByText('D335774F58F-SKU-NEW', { exact: true })
            .waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'pos-product-code-mismatch_desktop.png'),
            fullPage: false,
          });
        }
        if (process.env.UI_AUDIT_NO_REQUEST_EVIDENCE && item.route.startsWith('/cases/')) {
          for (const [tabName, tabPattern] of [
            ['Overview', /^Overview/],
            ['Records & evidence', /^Records & evidence/],
            ['Activity & notes', /^Activity & notes/],
          ]) {
            await page.getByRole('button', { name: tabPattern }).click();
            for (const action of [
              /^Request evidence$/i,
              /^Request missing evidence$/i,
              /^Provide evidence$/i,
              /^Mark unavailable$/i,
            ]) {
              if (await page.getByRole('button', { name: action }).count())
                throw new Error(`${tabName} still exposes a removed evidence-follow-up action`);
            }
            for (const field of ['Evidence requirement', 'Requested from']) {
              if (await page.getByRole('textbox', { name: field }).count())
                throw new Error(`${tabName} still exposes the ${field} request field`);
            }
            if (await page.getByRole('heading', { name: 'Evidence follow-up history' }).count())
              throw new Error(`${tabName} still exposes legacy evidence follow-up history`);
            if (await page.getByText('Legacy evidence follow-up record', { exact: true }).count())
              throw new Error(`${tabName} displayed a legacy evidence follow-up record`);
          }
          const followUpWrites = apiCalls.filter(
            (call) =>
              call.startsWith(`POST /api/cases/${demoCaseId}/evidence-requests`) ||
              call === `POST /api/cases/${demoCaseId}/evidence/provide`
          );
          if (followUpWrites.length)
            throw new Error(
              `Opening/reviewing a case submitted evidence follow-up writes: ${followUpWrites.join(', ')}`
            );
          await page.getByRole('button', { name: /^Overview/ }).click();
        }
        if (
          process.env.UI_AUDIT_VERIFY_PRODUCT_EVIDENCE &&
          selectedExceptionType === 'SKU_NOT_FOUND' &&
          item.route.startsWith('/cases/')
        ) {
          const gate = page.getByText(
            /Approval is blocked until required source evidence is complete/
          );
          await gate.waitFor({ timeout: 5000 });
          const gateText = await gate.innerText();
          const evidenceGaps = page.locator('.case-summary-evidence-gaps');
          await evidenceGaps.getByText('Missing: Product table lookup', { exact: true }).waitFor();
          if (
            gateText.includes('Settlement status') ||
            (await page.getByText('Settlement status', { exact: true }).count())
          )
            throw new Error('Missing Product case requested unrelated settlement evidence');
          if (
            selectedActivity?.scenario === 'sku_not_found-pos-status-suppressed-code' &&
            (await page.getByRole('link', { name: /Propose Product correction/ }).count())
          )
            throw new Error(
              'POS-suppressed blank Product code still offered a correction before code recovery'
            );
          await page.locator('.case-tabs button').filter({ hasText: 'Records & evidence' }).click();
          const evidence = page.locator('.case-evidence-table');
          await evidence.getByText('Product table lookup', { exact: true }).waitFor();
          if (await evidence.getByText('Settlement status', { exact: true }).count())
            throw new Error('Missing Product evidence table contained unrelated settlement status');
          if (selectedActivity?.scenario === 'sku_not_found-pos-status-suppressed-code') {
            const itemLines = page.locator('section[aria-label^="Item lines for transaction"]');
            await itemLines.getByText('Not provided', { exact: true }).waitFor();
            const sourceDetails = page.locator('section[aria-label="POS source Product details"]');
            await sourceDetails.scrollIntoViewIfNeeded();
            const sourceRow = sourceDetails.locator('tbody tr').first();
            const sourceEvidenceText = await sourceRow.innerText();
            if (
              !/not for sale/i.test(sourceEvidenceText) ||
              !/Product code omitted from the normalized transaction/i.test(sourceEvidenceText)
            )
              throw new Error(
                `POS source evidence did not show the Product status and omission effect: ${sourceEvidenceText}`
              );
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'pos-status-product-evidence_desktop.png'),
              fullPage: false,
            });
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'product-case-relevant-evidence_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_NO_AGENT_RESULT && item.route.startsWith('/cases/')) {
          const diagnostics = selectedActivity?.run_diagnostics;
          const noStructuredResult = diagnostics?.outcome === 'no_structured_result';
          const expectedSummary =
            diagnostics?.error_type === 'TimeoutError'
              ? /investigation timed out before findings were returned/i
              : noStructuredResult
                ? /Agent review unavailable\. Automated checks found no cause\./i
                : /agent run ended before it submitted findings/i;
          await page.getByText(expectedSummary).waitFor({ timeout: 5000 });
          if (noStructuredResult) {
            await page
              .getByText('Agent review unavailable. Automated checks found no cause.', {
                exact: true,
              })
              .waitFor({ timeout: 5000 });
            await page
              .getByText(/Awaiting source data; approval is blocked/)
              .waitFor({ timeout: 5000 });
            const approve = page.getByRole('button', { name: 'Approve', exact: true });
            if (await approve.isEnabled())
              throw new Error('A no-result investigation with missing evidence allowed approval');
          } else {
            await page
              .getByText(/No cause was asserted; the current recommendation remains in effect/)
              .waitFor({ timeout: 5000 });
            await page.getByText(/continue manual review/).waitFor({ timeout: 5000 });
          }
          if (await page.getByText(/ResultError/).count())
            throw new Error('The no-result case exposed a raw provider error name');
          if (await page.getByText(/when the missing data is available/).count())
            throw new Error(
              'No-result guidance assumed a missing-data cause that was not recorded'
            );
          await page.getByRole('button', { name: 'Review agent run', exact: true }).click();
          if (
            (await page
              .locator('.case-tabs button')
              .filter({ hasText: 'Activity & notes' })
              .getAttribute('aria-pressed')) !== 'true'
          )
            throw new Error('Review agent run did not open Activity & notes');
          if (noStructuredResult) {
            const noChecksEvent = page
              .locator('.case-timeline > li')
              .filter({
                hasText:
                  'The specialist returned no checks. Available records were checked; human review is required.',
              })
              .last();
            await noChecksEvent.waitFor({ timeout: 5000 });
            const evidenceChecks = noChecksEvent.locator('table.case-agent-steps');
            await evidenceChecks.waitFor({ timeout: 5000 });
            await noChecksEvent
              .getByText('Lookup scope: Case store and business date', {
                exact: true,
              })
              .waitFor({ timeout: 5000 });
            const checkRows = evidenceChecks.locator('tbody tr');
            if ((await checkRows.count()) !== 7)
              throw new Error('The no-result fallback did not show all seven scoped checks');
            const transactionLookup = checkRows.filter({ hasText: 'List transactions' });
            if (
              !(await transactionLookup.getByText('No records', { exact: true }).count()) ||
              !(await transactionLookup.locator('td').nth(2).innerText()).includes('0')
            )
              throw new Error('The fallback did not show the empty transaction lookup result');
            const skippedDetailLookup = checkRows.filter({ hasText: 'List transaction details' });
            if (
              !(await skippedDetailLookup.getByText('Not applicable', { exact: true }).count()) ||
              !(await skippedDetailLookup
                .getByText('Skipped: no scoped transaction records were returned.', { exact: true })
                .count())
            )
              throw new Error('The fallback did not distinguish a skipped detail lookup');
            const ruleLookup = checkRows.filter({ hasText: 'Check audit rule definitions' });
            await ruleLookup.getByText('Term: product not found', { exact: true }).waitFor();
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'no-agent-evidence-checks_activity_desktop.png'),
              fullPage: true,
            });
            await page
              .getByText(/No conclusion was returned\. The system checked available records/i)
              .waitFor({ timeout: 5000 });
            await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).click();
            if (await page.getByRole('button', { name: /^Request missing evidence$/i }).count())
              throw new Error('A no-result investigation exposed a request-evidence action');
            if (
              (await page.getByRole('textbox', { name: 'Evidence requirement' }).count()) ||
              (await page.getByRole('textbox', { name: 'Requested from' }).count())
            )
              throw new Error('A no-result investigation exposed an evidence-request form');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'no-agent-evidence-gap-overview_desktop.png'),
              fullPage: false,
            });
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_STORE_DAY_SOURCE_INTAKE === '1' &&
          (item.route.startsWith('/store-days/') || routePathOverride?.startsWith('/store-days/'))
        ) {
          const progress = page.getByRole('list', { name: 'Store Day progress' });
          await progress
            .getByText('Waiting for complete source controls', { exact: true })
            .waitFor();
          await progress.getByText('Open', { exact: true }).waitFor();
          const readinessTable = page.getByRole('table', { name: 'Store Day readiness' });
          const closeBoundaryRow = readinessTable.getByRole('row', {
            name: /Operational close boundary Waiting/,
          });
          await closeBoundaryRow
            .getByText('Awaiting source close event', { exact: true })
            .waitFor();
          const ruleChecksRow = readinessTable.getByRole('row', { name: /Rule checks/ });
          await ruleChecksRow.getByText('Provisional', { exact: true }).waitFor();
          await ruleChecksRow
            .getByText('Results are provisional until complete source controls arrive.', {
              exact: true,
            })
            .waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-source-intake-readiness_desktop.png'),
            fullPage: false,
          });
          const sourceControlsRow = page.getByRole('row', {
            name:
              process.env.UI_AUDIT_VERIFY_PARTIAL_CONTROL === '1'
                ? /Source controls Incomplete/
                : /Source controls No data/,
          });
          await sourceControlsRow.waitFor();
          await page
            .getByText('Sales and source reconciliation runs after operational close.', {
              exact: true,
            })
            .waitFor();
          if (
            await progress.getByText('Waiting for source reconciliation', { exact: true }).count()
          ) {
            throw new Error(
              'The audit stage confuses source intake with post-close reconciliation'
            );
          }
          await sourceControlsRow
            .getByRole('button', { name: 'Review source controls', exact: true })
            .click();
          const importExportTab = page.getByRole('tab', { name: /Import \/ Export/ });
          await importExportTab.waitFor();
          if ((await importExportTab.getAttribute('aria-selected')) !== 'true') {
            throw new Error('Review source controls did not open Import / Export');
          }
          const sourceControlHeading = page.getByRole('heading', {
            name: 'Source control totals',
          });
          await sourceControlHeading.waitFor();
          if (process.env.UI_AUDIT_VERIFY_PARTIAL_CONTROL === '1') {
            const partialControl = page.getByRole('row', {
              name: /c24ef236-f93f-4d07-81a3-3133dce3a226/,
            });
            await partialControl.waitFor();
            await page
              .getByText('Manifest reports 10 received of 100 expected', { exact: true })
              .waitFor();
            await partialControl.getByText('Partial feed', { exact: true }).waitFor();
            await page.getByText('USD 10,000', { exact: true }).waitFor();
          } else {
            await page
              .getByText('No source control totals for this day', { exact: true })
              .waitFor();
          }
          await sourceControlHeading.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-source-controls_desktop.png'),
            fullPage: false,
          });
          const analysisTab = page.getByRole('tab', { name: 'Analysis', exact: true });
          await analysisTab.click();
          await analysisTab.waitFor();
          if ((await analysisTab.getAttribute('aria-selected')) !== 'true') {
            throw new Error('The Analysis tab did not open when selected');
          }
          const analysisHeading = page.getByRole('heading', { name: /Store Status History/ });
          await analysisHeading.waitFor();
          const currentDayLink = page.getByRole('link', { name: '10/01/2026', exact: true });
          await currentDayLink.waitFor();
          if ((await currentDayLink.getAttribute('href')) !== (routePathOverride || item.route)) {
            throw new Error('Store Status History did not link to the selected Store Day');
          }
          if (demoTransactionCount === 0) {
            await page
              .getByRole('row')
              .filter({ has: currentDayLink })
              .getByText('Unaudited', { exact: true })
              .waitFor();
          }
          if (
            await page.getByText('No Store Day records exist in this seven day period.').count()
          ) {
            throw new Error('Store Status History omitted the selected Store Day');
          }
          await analysisHeading.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-source-controls-analysis_desktop.png'),
            fullPage: false,
          });
          await page.getByRole('button', { name: 'Review close readiness', exact: true }).click();
          await page.getByRole('heading', { name: 'Close readiness', exact: true }).waitFor();
          await page.getByText('Operational close is not ready.', { exact: true }).waitFor();
          await page
            .getByText('Source boundary: Awaiting source close event', { exact: true })
            .waitFor();
          if (
            (await page
              .getByRole('button', { name: 'Request operational close', exact: true })
              .count()) ||
            (await page.getByRole('textbox', { name: 'Evidence basis' }).count())
          ) {
            throw new Error('The missing-source Store Day exposed an operational close request');
          }
          await page
            .getByRole('heading', { name: 'Close readiness', exact: true })
            .scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-source-intake-close-gate_desktop.png'),
            fullPage: false,
          });
          sourceIntakeFlowExercised = true;
        }
        if (
          process.env.UI_AUDIT_VERIFY_STORE_DAY_SCENARIO &&
          item.route.startsWith('/store-days/')
        ) {
          const sourceControls = page.getByRole('row', { name: /Source controls Incomplete/ });
          await sourceControls.waitFor();
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'store-day-incomplete-delivery-readiness_desktop.png'
            ),
            fullPage: false,
          });
          await sourceControls.getByRole('button', { name: 'Review source controls' }).click();
          await page.getByRole('tab', { name: /Import \/ Export/ }).waitFor({ state: 'visible' });
          const sourceControlHeading = page.getByRole('heading', {
            name: 'Source control totals',
          });
          await sourceControlHeading.waitFor();
          const manifestRow = page.getByRole('row', {
            name: /3197aab8-2ada-4008-a0dd-ba35cf24f9d9/,
          });
          await manifestRow.getByText('3', { exact: true }).waitFor();
          await manifestRow.getByText('Manifest reports 2 received of 3 expected').waitFor();
          await manifestRow.getByText('Partial feed', { exact: true }).waitFor();
          await manifestRow.getByText('USD 30').waitFor();
          await manifestRow.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'store-day-incomplete-delivery-source-controls_desktop.png'
            ),
            fullPage: false,
          });
          await page.getByRole('tab', { name: /Error List/ }).click();

          const ruleChecks = page.getByRole('row', { name: /Rule checks/ });
          await ruleChecks.getByRole('button', { name: 'Review audit cases' }).click();
          if (
            (await page.getByRole('tab', { name: /Cases/ }).getAttribute('aria-selected')) !==
            'true'
          )
            throw new Error('The open-case readiness action did not open Store Day cases');
          await page
            .getByRole('link', { name: selectedActivity?.case_number || 'DEMO-CASE' })
            .waitFor();
          await page.getByRole('tab', { name: /Error List/ }).click();
          const expectedErrorLabel =
            selectedExceptionType === 'SKU_NOT_FOUND'
              ? 'Product not found'
              : selectedExceptionType
                  .toLowerCase()
                  .split('_')
                  .map((word) => word[0].toUpperCase() + word.slice(1))
                  .join(' ');
          await page.getByRole('link', { name: expectedErrorLabel }).waitFor();
          if (selectedTransaction) {
            const transactionLink = page.getByRole('link', {
              name: `Open transaction ${selectedTransaction.transaction_id}`,
            });
            await transactionLink.waitFor();
            if (
              (await transactionLink.getAttribute('href')) !==
              `/transactions/${selectedTransaction.transaction_id}`
            )
              throw new Error('The Store Day error linked to the wrong transaction ID');
          } else {
            const missingTransactionLink = page.getByText('No linked transaction', { exact: true });
            await missingTransactionLink.waitFor();
            await missingTransactionLink.locator('xpath=ancestor::tr').scrollIntoViewIfNeeded();
          }
          if (
            await page.getByText('Scroll horizontally to see all columns', { exact: true }).count()
          )
            throw new Error(
              'The Store Day Error List still requires horizontal scrolling on desktop'
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-exception-drilldown_desktop.png'),
            fullPage: true,
          });
          if (selectedTransaction) {
            await page
              .getByRole('link', {
                name: `Open transaction ${selectedTransaction.transaction_id}`,
              })
              .click();
            await page.waitForURL(
              (url) => url.pathname === `/transactions/${selectedTransaction.transaction_id}`
            );
            await page
              .locator('.tx-title-id')
              .filter({ hasText: selectedTransaction.transaction_id })
              .waitFor();
            if (process.env.UI_AUDIT_CASE_TO_TRANSACTION === '1') {
              await page.goBack();
              await page.waitForURL(
                (url) =>
                  url.pathname ===
                  `/store-days/${encodeURIComponent(selectedSource.store_id)}/${encodeURIComponent(selectedSource.business_date)}`
              );
            }
          }
        }
        if (
          process.env.UI_AUDIT_CASE_TO_TRANSACTION === '1' &&
          item.route.startsWith('/store-days/')
        ) {
          if (!selectedTransaction) {
            throw new Error('Store Day case-to-transaction walkthrough needs a linked transaction');
          }
          await page.getByRole('button', { name: 'Review cases' }).click();
          const caseLink = page.getByRole('link', {
            name: selectedActivity?.case_number || 'DEMO-CASE',
            exact: true,
          });
          await caseLink.waitFor({ state: 'visible', timeout: 5000 });
          await caseLink.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-cases_desktop.png'),
            fullPage: true,
          });
          await caseLink.click();
          await page.waitForURL(`**/cases/${encodeURIComponent(demoCaseId)}`, { timeout: 5000 });
          const storeDayLink = page.getByRole('link', { name: 'View Store Day', exact: true });
          await storeDayLink.waitFor({ state: 'visible', timeout: 5000 });
          const expectedStoreDayHref = `/store-days/${encodeURIComponent(selectedSource.store_id)}/${encodeURIComponent(selectedSource.business_date)}`;
          if ((await storeDayLink.getAttribute('href')) !== expectedStoreDayHref) {
            throw new Error(
              `Case linked to Store Day ${await storeDayLink.getAttribute('href')}, expected ${expectedStoreDayHref}`
            );
          }
          await page.getByRole('button', { name: /Records & evidence/ }).click();
          const sourceLink = page.getByRole('link', {
            name: `Open source transaction ${selectedTransaction.source_record_id || selectedTransaction.transaction_id}`,
          });
          await sourceLink.waitFor({ state: 'visible', timeout: 5000 });
          const sourceHref = await sourceLink.getAttribute('href');
          const expectedSourceHref = `/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}#source-record`;
          if (sourceHref !== expectedSourceHref) {
            throw new Error(
              `Case source record linked to ${sourceHref}, expected ${expectedSourceHref}`
            );
          }
          await sourceLink.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'case-source-records_desktop.png'),
            fullPage: true,
          });
          await sourceLink.click();
          await page.waitForURL(
            (url) =>
              url.pathname ===
                `/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}` &&
              url.hash === '#source-record',
            { timeout: 5000 }
          );
          await page.getByRole('heading', { name: selectedTransaction.transaction_id }).waitFor({
            timeout: 5000,
          });
          await page.locator('#transaction-source-record').waitFor({
            state: 'visible',
            timeout: 5000,
          });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'transaction-source-record_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_SEQUENCE_GAP_FLOW) {
          await page.getByRole('tab', { name: /Missing transactions/ }).click();
          await page.getByRole('cell', { name: '51', exact: true }).waitFor();
          const reason = page.getByLabel('Reason for dismissing R1 transaction 51');
          await reason.scrollIntoViewIfNeeded();
          const reasonWidth = await reason.evaluate((input) => input.getBoundingClientRect().width);
          if (reasonWidth < 300)
            throw new Error(`The sequence-gap reason field is too narrow: ${reasonWidth}px`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sequence-gap-reason-field_desktop.png'),
            fullPage: false,
          });
          const dismiss = page.getByRole('button', { name: 'Mark not a transaction' });
          if (!(await dismiss.isDisabled()))
            throw new Error('A missing transaction gap could be dismissed without an audit reason');
          await reason.fill('The POS sequence skipped this number.');
          await dismiss.click();
          const dismissedNotice = page.getByText('Gap marked as not a transaction.', {
            exact: true,
          });
          await dismissedNotice.waitFor({ timeout: 5000 });
          if (
            !(await dismissedNotice
              .locator('..')
              .evaluate((node) => node.classList.contains('alert-success')))
          )
            throw new Error('The gap decision confirmation is not displayed inline with the table');
          if ((await page.locator('.toast-stack .toast').count()) !== 0)
            throw new Error('A gap decision confirmation is covering the table as a toast');
          await page.getByText('The POS sequence skipped this number.').waitFor();
          await page.getByRole('button', { name: 'Restore to review' }).click();
          const restoredNotice = page.getByText('Gap restored to review.', { exact: true });
          await restoredNotice.waitFor({ timeout: 5000 });
          if (
            !(await restoredNotice
              .locator('..')
              .evaluate((node) => node.classList.contains('alert-success')))
          )
            throw new Error('The restore confirmation is not displayed inline with the table');
          if ((await page.locator('.toast-stack .toast').count()) !== 0)
            throw new Error('A restore confirmation is covering the table as a toast');
          await page.getByRole('cell', { name: '51', exact: true }).waitFor();
          if (
            sequenceGapDecision?.decision !== 'restore' ||
            sequenceGapDecision?.reason !== 'Restored to missing transaction review'
          )
            throw new Error(
              `Unexpected missing-transaction decision: ${JSON.stringify(sequenceGapDecision)}`
            );
        }
        if (process.env.UI_AUDIT_VERIFY_TOTAL_SCENARIO) {
          const total = selectedSource?.store_day_totals?.[0];
          if (!total) throw new Error('The selected scenario has no Store Day total to verify');
          await page.getByRole('tab', { name: /Totals/ }).click();
          const totalRow = page.getByRole('row').filter({ hasText: total.name }).first();
          await totalRow.waitFor({ state: 'visible' });
          await totalRow.scrollIntoViewIfNeeded();
          const rowText = await totalRow.innerText();
          const currency = total.currency || selectedTransaction?.currency || demoCurrency;
          for (const value of [total.calculated, total.declared, total.variance]) {
            const formatted = new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency,
            }).format(Number(value));
            if (!rowText.includes(formatted))
              throw new Error(`The Store Day total row omitted ${formatted}: ${rowText}`);
          }
          if (Math.abs(Number(total.variance || 0)) > 0.01 && !rowText.includes('Needs reason'))
            throw new Error(`The Store Day total did not expose its variance outcome: ${rowText}`);
          const expectedQuality = selectedActivity?.scenario?.includes('stale')
            ? 'Stale'
            : demoDataQuality;
          if (!rowText.includes(expectedQuality))
            throw new Error(
              `The Store Day total showed ${rowText}; expected data quality ${expectedQuality}`
            );
          if (process.env.UI_AUDIT_EXPLAIN_TOTAL) {
            const explain = totalRow.getByRole('button', { name: 'Explain…' });
            await explain.click();
            const correctionFinder = page.getByRole('link', { name: 'Find correction ID' });
            await correctionFinder.waitFor({ timeout: 5000 });
            if (
              (await correctionFinder.getAttribute('href')) !== '/corrections' ||
              (await correctionFinder.getAttribute('target')) !== '_blank'
            )
              throw new Error(
                'The variance form did not preserve its draft while finding a correction ID'
              );
            const reason = page.getByLabel('Reason');
            const save = page.getByRole('button', { name: 'Save explanation' });
            if (!(await save.isDisabled()))
              throw new Error(
                'A total variance explanation was enabled before a reason was entered'
              );
            const varianceReason = `The ${total.name} variance is ${new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency,
            }).format(
              Math.abs(Number(total.variance))
            )}; the available scenario evidence does not establish its cause.`;
            await reason.fill(varianceReason);
            await save.click();
            await page.getByRole('row').filter({ hasText: varianceReason }).waitFor({
              timeout: 5000,
            });
            if (await page.locator('.toast-stack .toast').count())
              throw new Error(
                'A saved variance explanation used an overlay toast instead of its updated row'
              );
            const savedRowText = await totalRow.innerText();
            const formattedVariance = new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency,
            }).format(Number(total.variance));
            if (
              !savedRowText.includes(formattedVariance) ||
              !savedRowText.includes('Explained') ||
              !savedRowText.includes(varianceReason)
            )
              throw new Error(
                `Saving an explanation changed the variance or omitted its state/reason: ${savedRowText}`
              );
            const outOfBalanceTile = page
              .locator('.cc-kpi')
              .filter({ has: page.getByText('Out of balance', { exact: true }) });
            if ((await outOfBalanceTile.locator('b').innerText()) !== '1')
              throw new Error(
                'Explaining the variance incorrectly cleared the Store Day imbalance'
              );
            if (
              varianceExplanationSubmission?.total_id !== total.id ||
              varianceExplanationSubmission?.reason !== varianceReason ||
              varianceExplanationSubmission?.case_id !== null ||
              varianceExplanationSubmission?.correction_id !== null
            )
              throw new Error(
                `Unexpected variance explanation: ${JSON.stringify(varianceExplanationSubmission)}`
              );
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'variance-explanation-saved_desktop.png'),
              fullPage: true,
            });
          }
          if (process.env.UI_AUDIT_TOTAL_HISTORY_DRILLDOWN) {
            const historyLink = totalRow.getByRole('link', { name: 'Total audit trail' });
            const href = await historyLink.getAttribute('href');
            const historyUrl = new URL(href, page.url());
            const expectedFilters = {
              tab: 'trail',
              store_id: demoStoreId,
              date_from: selectedSource.business_date,
              date_to: selectedSource.business_date,
              total_name: total.name,
              level: total.level || 'Store',
            };
            for (const [key, value] of Object.entries(expectedFilters)) {
              if (historyUrl.searchParams.get(key) !== value)
                throw new Error(
                  `Total audit trail link omitted ${key}=${value}: ${historyUrl.toString()}`
                );
            }
            await historyLink.click();
            await page.waitForURL(
              (url) => url.pathname === '/totals' && url.searchParams.get('tab') === 'trail'
            );
            const revisionHistoryTab = page.getByRole('tab', { name: 'Total audit trail' });
            await revisionHistoryTab.waitFor();
            if ((await revisionHistoryTab.getAttribute('aria-selected')) !== 'true')
              throw new Error('The total-history link did not select the Total audit trail tab');
            if (
              (await page.getByLabel('Store').inputValue()) !== demoStoreId ||
              (await page.getByLabel('Total name').inputValue()) !== total.name
            )
              throw new Error('Total audit trail did not retain its Store Day and total filters');
            const historyRow = page.getByRole('row').filter({ hasText: total.name }).first();
            await historyRow.waitFor({ state: 'visible' });
            const historyText = await historyRow.innerText();
            const version = Number(total.audit_version) || demoAuditVersion;
            if (!historyText.includes(`v${version} · current`))
              throw new Error(`Total audit trail omitted the current version: ${historyText}`);
            const priorLabel = version === 1 ? 'First version' : 'No prior value';
            if (!historyText.includes(priorLabel))
              throw new Error(`Total audit trail misstated prior-version context: ${historyText}`);
          }
        }
        if (process.env.UI_AUDIT_VERIFY_TOTAL_HISTORY_STORE_FILTER && item.route === '/totals') {
          const storeId = 'DEMO-1CA96C593B78A06F';
          if (new URL(page.url()).searchParams.get('store_id') !== storeId) {
            throw new Error(
              'The long Store identifier was not preserved from the audit-trail link'
            );
          }
          const storePicker = page.getByRole('combobox', { name: 'Store' });
          await storePicker.waitFor({ state: 'visible' });
          if ((await storePicker.inputValue()) !== storeId) {
            throw new Error('The full Store identifier is not visible in the audit-trail filter');
          }
          const box = await storePicker.boundingBox();
          if (!box || box.width < 280) {
            throw new Error(
              `The Store filter is too narrow to distinguish long IDs: ${box?.width}`
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'total-history-long-store-filter_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_ONE_SOURCE_TOTAL === '1' && item.route === '/totals') {
          const table = page.getByRole('table');
          await table.waitFor({ state: 'visible' });
          const calculatedMissing = table
            .getByRole('row')
            .filter({ hasText: 'POS Control Declared' });
          await calculatedMissing.waitFor();
          const calculatedText = (await calculatedMissing.innerText()).replace(/\s+/g, ' ');
          for (const expected of ['Missing', '$100.00', 'Calculated source unavailable']) {
            if (!calculatedText.includes(expected))
              throw new Error(
                `FT-048 calculated-source row omitted ${expected}: ${calculatedText}`
              );
          }
          const declaredMissing = table.getByRole('row').filter({ hasText: 'Net Sales' });
          await declaredMissing.waitFor();
          const declaredText = (await declaredMissing.innerText()).replace(/\s+/g, ' ');
          for (const expected of ['Missing', '$100.00', 'Declared source unavailable']) {
            if (!declaredText.includes(expected))
              throw new Error(`FT-048 declared-source row omitted ${expected}: ${declaredText}`);
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'total-history-one-source-comparison_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_MISC_SEARCH === '1' && item.route === '/totals') {
          const search = page.getByRole('textbox', {
            name: 'Total, reporting category, or dimension',
          });
          await search.waitFor({ state: 'visible' });
          const placeholder = await search.getAttribute('placeholder');
          const width = await search.evaluate((element) => element.getBoundingClientRect().width);
          if (placeholder !== 'Search totals or categories' || width < 256)
            throw new Error(
              `Miscellaneous total search is not readable: placeholder=${placeholder}, width=${width}`
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'misc-total-search_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_MISC_TOTAL_CATEGORY && item.route === '/totals') {
          await page
            .getByRole('heading', { name: 'Totals Review', exact: true })
            .waitFor({ state: 'visible' });
          const noFilterMessage = page.getByText(
            'Select a store or date range to review its current miscellaneous totals.',
            { exact: true }
          );
          await noFilterMessage.waitFor({ state: 'visible' });
          if (!selectedSource?.business_date)
            throw new Error('The selected source fixture has no business date for totals review');
          const storePicker = page.getByRole('combobox', { name: 'Store' });
          await storePicker.fill(demoStoreId);
          await page.getByRole('option', { name: demoStoreId, exact: true }).click();
          await page
            .getByRole('textbox', { name: 'From', exact: true })
            .fill(selectedSource.business_date);
          await page
            .getByRole('textbox', { name: 'To', exact: true })
            .fill(selectedSource.business_date);
          await page.getByRole('button', { name: 'View totals', exact: true }).click();
          const standardTotals = (selectedSource?.store_day_totals || []).filter(
            (total) => total.category !== 'Miscellaneous'
          );
          for (const total of standardTotals) {
            const rows = page.getByRole('row').filter({ hasText: total.name });
            if (await rows.count())
              throw new Error(
                `A non-Miscellaneous Store Day total appeared in the Miscellaneous view: ${total.name}`
              );
          }
          if (process.env.UI_AUDIT_MISC_TOTAL_FIXTURE === '1') {
            const taxRow = page.getByRole('row').filter({ hasText: 'Demo tax collected' });
            await taxRow.waitFor({ state: 'visible' });
            if (!(await taxRow.getByText('Tax', { exact: true }).count()))
              throw new Error('The Miscellaneous Totals table omitted the reporting category');
            if (await page.getByRole('row').filter({ hasText: 'Demo store sales' }).count())
              throw new Error('A standard sales total appeared in the Miscellaneous Totals table');
            await page.getByLabel('Total, reporting category, or dimension').fill('Tax');
            await page.getByRole('button', { name: 'View totals' }).click();
            await taxRow.waitFor({ state: 'visible' });
            if (new URL(page.url()).searchParams.get('q') !== 'Tax')
              throw new Error(
                'Searching a reporting category did not retain the filter in the URL'
              );
            const historyLink = taxRow.getByRole('link', {
              name: 'View audit trail for Demo tax collected',
            });
            const historyUrl = new URL(await historyLink.getAttribute('href'), page.url());
            for (const [key, value] of Object.entries({
              tab: 'trail',
              store_id: demoStoreId,
              date_from: selectedSource.business_date,
              date_to: selectedSource.business_date,
              total_name: 'Demo tax collected',
              level: 'Store',
            })) {
              if (historyUrl.searchParams.get(key) !== value)
                throw new Error(`Miscellaneous total history link omitted ${key}=${value}`);
            }
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'misc-total-audit-link_desktop.png'),
              fullPage: true,
            });
            await historyLink.click();
            await page.waitForURL(
              (url) => url.pathname === '/totals' && url.searchParams.get('tab') === 'trail',
              { timeout: 5000 }
            );
            const activeHistoryUrl = new URL(page.url());
            for (const [key, value] of Object.entries({
              store_id: demoStoreId,
              date_from: selectedSource.business_date,
              date_to: selectedSource.business_date,
              total_name: 'Demo tax collected',
              level: 'Store',
            })) {
              if (activeHistoryUrl.searchParams.get(key) !== value)
                throw new Error(`Opened total audit trail lost ${key}=${value}`);
            }
            const historyRow = page
              .getByRole('row')
              .filter({ hasText: 'Demo tax collected' })
              .first();
            await historyRow.waitFor();
            if (!(await historyRow.innerText()).includes('v1 · current'))
              throw new Error('Opened total audit trail did not show the current version');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'misc-total-audit-trail_desktop.png'),
              fullPage: true,
            });
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_TRANSACTION_ID &&
          selectedTransaction &&
          targetPath.startsWith('/transactions')
        ) {
          if (targetPath === '/transactions') {
            const transactionLink = page.getByRole('link', {
              name: selectedTransaction.transaction_id,
              exact: true,
            });
            await transactionLink.waitFor();
            const transactionRow = transactionLink.locator('xpath=ancestor::tr');
            const transactionRowText = await transactionRow.innerText();
            for (const expected of [
              selectedTransaction.transaction_id,
              selectedSource.store_id || selectedSource.storeId || 'STORE-101',
              selectedTransaction.type,
              selectedTransaction.amount,
            ]) {
              if (!transactionRowText.includes(expected))
                throw new Error(`Transaction list row omitted ${expected}: ${transactionRowText}`);
            }
            if (
              (await transactionLink.getAttribute('href')) !==
              `/transactions/${selectedTransaction.transaction_id}`
            )
              throw new Error('The transaction ID in the list did not open its transaction');
            if (process.env.UI_AUDIT_SCREENSHOTS !== '0')
              await page.screenshot({
                path: path.join(OUTPUT, 'screens', 'transactions_list_desktop.png'),
                fullPage: true,
              });
            await transactionLink.click();
            await page.waitForURL(
              `**/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}*`,
              { timeout: 5000 }
            );
          }
          await page
            .locator('.tx-title-id')
            .filter({ hasText: selectedTransaction.transaction_id })
            .waitFor();
          await page.getByRole('button', { name: 'Copy transaction ID' }).waitFor();
          const reportedCashierId = selectedTransaction.source_payload?.cashier_id;
          if (!selectedTransaction.cashier_id && typeof reportedCashierId === 'string') {
            await page
              .getByText(`Source-reported cashier ID: ${reportedCashierId}`, { exact: true })
              .waitFor();
          }
          if (
            !(await page.locator('#overview').isVisible()) ||
            !(await page.locator('#details').isVisible())
          )
            throw new Error('Transaction overview and source details were not both visible');
          if (await page.getByRole('tab').count())
            throw new Error('Transaction detail still hides review information behind a tab');
          await page.getByRole('link', { name: 'Details and source' }).waitFor();
          if (process.env.UI_AUDIT_HASH === 'details') {
            const detailsTop = await page
              .locator('#details')
              .evaluate((element) => element.getBoundingClientRect().top);
            if (detailsTop < 60 || detailsTop > 400)
              throw new Error('A #details link did not scroll to the source detail section');
          }
        }
        if (
          process.env.UI_AUDIT_REVIEW_ERROR_CASES === '1' &&
          item.route.startsWith('/audit-errors/')
        ) {
          await page.getByRole('link', { name: 'Review affected cases' }).click();
          await page.waitForFunction(() => window.location.hash === '#audit-error-cases');
          const caseSection = page.locator('#audit-error-cases');
          await caseSection.getByRole('heading', { name: 'Cases' }).waitFor();
          if (selectedTransaction) {
            await caseSection
              .getByRole('link', {
                name: `Open transaction ${selectedTransaction.transaction_id}`,
              })
              .waitFor();
          }
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0')
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'affected_cases_desktop.png'),
              fullPage: false,
            });
        }
        if (
          configuredRiskPatternType === 'EXCESSIVE_DISCOUNTS' &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          await page.getByText('Manager discount', { exact: true }).waitFor({ state: 'visible' });
          await page.getByText('Exception amount', { exact: true }).waitFor({ state: 'visible' });
          const discountTransactionText = await page.locator('body').innerText();
          for (const expectedValue of [
            '$100.00',
            '$25.00',
            '$75.00',
            'MGR-REVIEW',
            'High',
            'Medium',
            'Holds audit completion',
            'Configured transaction rule',
          ]) {
            if (!discountTransactionText.includes(expectedValue))
              throw new Error(`Discount transaction review omitted ${expectedValue}`);
          }
          const managerDiscountRow = page.locator('tr').filter({ hasText: 'MGR-REVIEW' });
          await managerDiscountRow.waitFor({ state: 'visible' });
          for (const expectedValue of ['Manager discount', 'Whole sale', '$25.00']) {
            if (!(await managerDiscountRow.innerText()).includes(expectedValue))
              throw new Error(`Manager discount row omitted ${expectedValue}`);
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'discount-amount-and-item-price_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_NEGATIVE_SALE_PRICE === '1' &&
          negativeSalePriceFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          const findings = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await findings.getByRole('link', { name: 'Negative selling price' }).waitFor();
          const exceptionAmount = page.locator('.tx-flag-amount');
          if (!(await exceptionAmount.innerText()).includes('$5.00'))
            throw new Error('The negative Sale finding did not show its $5.00 exception amount');
          const negativeLine = page.getByRole('row').filter({ hasText: 'SKU-NEG-1' });
          const negativeLineText = await negativeLine.innerText();
          if (!negativeLineText.includes('-$5.00'))
            throw new Error('The negative Sale finding is not linked to its negative line amount');
          const amountCheck = page
            .locator('.tx-sub')
            .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          await amountCheck.getByText('Matches', { exact: true }).first().waitFor();
          const amountCheckText = await amountCheck.innerText();
          if (
            !amountCheckText.includes('Calculated total\n$10.00') ||
            !amountCheckText.includes('Transaction amount\n$10.00') ||
            !amountCheckText.includes('Paid vs amount\nMatches')
          )
            throw new Error('The negative Sale line obscured the balanced $10.00 transaction');
          await page.getByRole('row').filter({ hasText: 'Cash' }).getByText('$10.00').waitFor();
          if (!(await page.getByLabel('Transaction status: Exception').count()))
            throw new Error('A negative-price finding was hidden by balanced transaction amounts');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-023-negative-sale-price_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_ITEM_DISCOUNT_OVERAGE === '1' &&
          itemDiscountOverageFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          const findings = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await findings.getByRole('link', { name: 'Discount exceeds item price' }).waitFor();
          const exceptionAmount = page.locator('.tx-flag-amount');
          if (!(await exceptionAmount.innerText()).includes('$0.01'))
            throw new Error('The item-discount finding did not show its one-cent overage');
          const itemRow = page.getByRole('row').filter({ hasText: 'SKU-DISCOUNT-LIMIT' });
          if (!(await itemRow.innerText()).includes('$10.00'))
            throw new Error('The item discount finding omitted the affected item price');
          const discountTable = page.locator('table[aria-label="Discounts, coupons and vouchers"]');
          const couponRow = discountTable.getByRole('row').filter({ hasText: 'COUPON-OVER-ITEM' });
          const couponText = await couponRow.innerText();
          for (const expectedValue of ['Coupon', '$10.01', 'Line 1']) {
            if (!couponText.includes(expectedValue))
              throw new Error(`The allocated coupon row omitted ${expectedValue}`);
          }
          const amountCheck = page
            .locator('.tx-sub')
            .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          await amountCheck.getByText('Matches', { exact: true }).first().waitFor();
          await page.getByRole('row').filter({ hasText: 'Cash' }).getByText('$9.99').waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-024-item-discount-overage_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_GIFT_CARD_TENDER === '1' &&
          giftCardTenderFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          const tenderTable = page.getByRole('table', { name: 'Paid with' });
          const giftCardRow = tenderTable.getByRole('row', {
            name: /Gift Card GC-2048 AUTH-77 \$100\.00/,
          });
          await giftCardRow.waitFor({ state: 'visible' });
          const amountCheck = page
            .locator('.tx-sub')
            .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          await amountCheck.getByText('Matches', { exact: true }).first().waitFor();
          const visibleText = await page.locator('main').innerText();
          if (/gift card balance was authorized|balance authorization succeeded/i.test(visibleText))
            throw new Error('The transaction UI implied external Gift Card balance authorization');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-026-gift-card-tender_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_LOYALTY_REDEMPTION === '1' &&
          loyaltyRedemptionFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          const visibleText = await page.locator('main').innerText();
          for (const expectedValue of ['Points redeemed 250', 'Loyalty value applied 5.00']) {
            if (!visibleText.includes(expectedValue))
              throw new Error(
                `Transaction detail omitted recorded loyalty attribute: ${expectedValue}`
              );
          }
          const amountCheck = page
            .locator('.tx-sub')
            .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          if (/loyalty balance (?:verified|authorized)/i.test(visibleText))
            throw new Error('The transaction UI implied external loyalty-balance authorization');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-027-loyalty-redemption_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_ZERO_VALUE_TRANSACTION === '1' &&
          zeroValueTransactionFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          await page.getByLabel('Transaction status: Matched').waitFor();
          const amountCheck = page
            .locator('.tx-sub')
            .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          const zeroAmounts = amountCheck.getByText('$0.00', { exact: true });
          if ((await zeroAmounts.count()) < 2)
            throw new Error(
              'The zero-value sale did not show both calculated and transaction totals'
            );
          await zeroAmounts.first().waitFor();
          await amountCheck.getByText('Matches', { exact: true }).first().waitFor();
          await page.getByText('No tenders were sent.', { exact: true }).waitFor();
          const zeroLine = page.getByRole('row').filter({ hasText: 'ZERO-COST' }).first();
          const lineText = await zeroLine.innerText();
          if (!lineText.includes('$10.00'))
            throw new Error('The zero-value sale hid its gross item value');
          const discountTable = page.locator('table[aria-label="Discounts, coupons and vouchers"]');
          const couponRow = discountTable.getByRole('row').filter({ hasText: 'FULL-WAIVER' });
          await couponRow.waitFor({ state: 'visible' });
          const couponText = await couponRow.innerText();
          if (!couponText.includes('FULL-WAIVER') || !couponText.includes('$10.00'))
            throw new Error('The zero-value sale did not show the full coupon code and amount');
          const discountTableOverflow = await discountTable.locator('..').evaluate((element) => ({
            clientWidth: element.clientWidth,
            scrollWidth: element.scrollWidth,
          }));
          if (discountTableOverflow.scrollWidth > discountTableOverflow.clientWidth + 1)
            throw new Error(
              `The zero-value coupon table requires horizontal scrolling on desktop (${discountTableOverflow.scrollWidth}px > ${discountTableOverflow.clientWidth}px)`
            );
          if (await page.getByRole('region', { name: 'Why this transaction is flagged' }).count())
            throw new Error('The balanced zero-value sale received an unrelated audit finding');
          if (await page.getByRole('link', { name: /Open case/ }).count())
            throw new Error('The balanced zero-value sale was incorrectly linked to an open case');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-022-zero-value-sale_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_EXCHANGE_COMPONENTS === '1' &&
          exchangeComponentsFixture &&
          selectedTransaction &&
          item.route === `/transactions/${selectedTransaction.transaction_id}`
        ) {
          const exchangeTable = page.getByRole('table', { name: 'Exchange components' });
          await exchangeTable.waitFor({ state: 'visible' });
          await page.getByText(/Both records came from source transaction/).waitFor();
          for (const [label, href] of [
            [
              'Return · transaction UI-AUDIT-EXCHANGE-RETURN',
              '/transactions/UI-AUDIT-EXCHANGE-RETURN',
            ],
            ['Sale · transaction UI-AUDIT-EXCHANGE-SALE', '/transactions/UI-AUDIT-EXCHANGE-SALE'],
          ]) {
            const link = exchangeTable.getByRole('link', { name: label, exact: true });
            await link.waitFor();
            if ((await link.getAttribute('href')) !== href)
              throw new Error(`Exchange component ${label} opened the wrong transaction`);
          }
          const exchangeText = await exchangeTable.innerText();
          for (const expected of [
            '-$10.00',
            '$15.00',
            'Store Credit -$10.00',
            'Store Credit $10.00, Cash $5.00',
            'POS-EVENT-EXCHANGE-RETURN',
            'POS-EVENT-EXCHANGE-SALE',
          ]) {
            if (!exchangeText.includes(expected))
              throw new Error(`Exchange component table omitted ${expected}`);
          }
          await page.getByLabel('Transaction status: Matched').waitFor();
          await page.getByText('Balanced', { exact: true }).first().waitFor();
          const returnTable = page.locator('table').filter({
            has: page.getByRole('columnheader', { name: 'Returned now' }),
          });
          const returnRow = returnTable
            .getByRole('row')
            .filter({ hasText: 'EXCHANGE-RETURN-ITEM' });
          const returnCells = await returnRow.locator('td').allTextContents();
          if (
            returnCells
              .slice(1)
              .map((cell) => cell.trim())
              .join('|') !== '1|2|0|—'
          )
            throw new Error(
              `The exchange Return lineage should show returned 1, sold 2, prior 0: ${returnCells.join(' | ')}`
            );
          if (await page.getByRole('link', { name: 'DEMO-CASE' }).count())
            throw new Error('A clean exchange transaction was assigned an unrelated audit case');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-021-exchange-components_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_TRANSACTION_REGISTER_FLOW &&
          targetPath === '/transactions' &&
          selectedTransaction
        ) {
          const productCode = selectedTransaction.lines?.find((line) => line.item_code)?.item_code;
          if (!productCode)
            throw new Error('The transaction register scenario has no Product code to filter');
          await page.locator('.ac-tile').filter({ hasText: 'Matched' }).first().click();
          await page.waitForFunction(
            () => new URL(window.location.href).searchParams.get('status') === 'Matched',
            null,
            { timeout: 5000 }
          );
          if (
            !apiCalls.some(
              (call) => call.startsWith('GET /api/transactions?') && call.includes('status=Matched')
            )
          )
            throw new Error('Selecting the Matched status did not reload filtered transactions');
          await page.getByRole('button', { name: /More filters/ }).click();
          await page.getByRole('textbox', { name: 'Product code' }).fill(productCode);
          await page.waitForFunction(
            (code) => new URL(window.location.href).searchParams.get('item_code') === code,
            productCode,
            { timeout: 5000 }
          );
          if (
            !apiCalls.some(
              (call) =>
                call.startsWith('GET /api/transactions?') &&
                call.includes(`item_code=${encodeURIComponent(productCode)}`)
            )
          )
            throw new Error('The Product code filter did not reload the transaction results');
          const transactionLink = page.getByRole('link', {
            name: selectedTransaction.transaction_id,
            exact: true,
          });
          await transactionLink.click();
          await page.waitForURL(
            `**/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}*`,
            { timeout: 5000 }
          );
          await page
            .locator('.tx-title-id')
            .filter({ hasText: selectedTransaction.transaction_id })
            .waitFor({ timeout: 5000 });
          await page.getByRole('heading', { name: 'Amount check' }).waitFor({ timeout: 5000 });
          await page.getByText('Balanced', { exact: true }).first().waitFor();
          await page.getByRole('row').filter({ hasText: 'UX-REGISTER-ITEM-001' }).waitFor();
          await page.getByRole('row').filter({ hasText: 'Cash' }).getByText('$20.00').waitFor();
          if (await page.getByText(/No Store Day record was found/).count()) {
            throw new Error('The matched transaction fixture is missing its linked Store Day');
          }
        }
        if (
          validSaleLifecycleFlow &&
          selectedTransaction &&
          targetPath.startsWith('/transactions') &&
          new URL(page.url()).pathname.startsWith('/transactions/')
        ) {
          const transactionId = selectedTransaction.transaction_id;
          const storeDayHref = `/store-days/${encodeURIComponent(demoStoreId)}/${encodeURIComponent(selectedSource.business_date)}`;
          await page.locator('.tx-title-id').filter({ hasText: transactionId }).waitFor();
          await page.getByLabel('Transaction status: Matched').waitFor();
          const amountCheck = page.locator('.tx-sub').filter({
            has: page.getByRole('heading', { name: 'Amount check' }),
          });
          await amountCheck.getByText('Balanced', { exact: true }).waitFor();
          await amountCheck.getByText('$20.00', { exact: true }).first().waitFor();
          await page.getByRole('row').filter({ hasText: 'Card' }).getByText('$12.00').waitFor();
          await page.getByRole('row').filter({ hasText: 'Cash' }).getByText('$8.00').waitFor();
          if (await page.getByRole('link', { name: /Open case/ }).count())
            throw new Error('A balanced valid sale unexpectedly has an audit case');
          const storeDayLink = page.locator('.tx-facts a[title="Open this store day"]');
          if ((await storeDayLink.getAttribute('href')) !== storeDayHref)
            throw new Error('The valid transaction points to the wrong Store Day');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-001-valid-split-sale_desktop.png'),
            fullPage: true,
          });
          await storeDayLink.click();
          await page.waitForURL(`**${storeDayHref}`);
          if (!new URL(page.url()).pathname.startsWith(storeDayHref))
            throw new Error('The valid sale did not open its matching Store Day');
          const netSalesRow = page.getByRole('row').filter({ hasText: 'Net Sales' });
          await netSalesRow.waitFor({ state: 'visible' });
          if ((await netSalesRow.getByText('$20.00', { exact: true }).count()) !== 2)
            throw new Error('The linked Store Day did not show matching $20.00 Net Sales totals');
          await page.getByText('Sales audit in progress', { exact: true }).waitFor();
          await page.getByText('Waiting for complete source controls', { exact: true }).waitFor();
          await page.getByText('No control total', { exact: true }).waitFor();
          await page.getByText('Awaiting source close event', { exact: true }).waitFor();
          await page
            .getByText(
              'These totals are provisional. Data completeness unconfirmed (No control total).',
              {
                exact: true,
              }
            )
            .waitFor();
          await netSalesRow.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-001-valid-sale-store-day_desktop.png'),
          });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-001-valid-sale-store-day-totals_desktop.png'),
          });
          validSaleLifecycleFlowExercised = true;
        }
        if (
          process.env.UI_AUDIT_BALANCED_SPLIT_TENDER === '1' &&
          selectedTransaction &&
          targetPath.startsWith('/transactions') &&
          new URL(page.url()).pathname.startsWith('/transactions')
        ) {
          if (targetPath === '/transactions' && new URL(page.url()).pathname === '/transactions') {
            await page.getByRole('columnheader', { name: 'Transaction status' }).waitFor();
            const link = page.getByRole('link', {
              name: selectedTransaction.transaction_id,
              exact: true,
            });
            await link.waitFor();
            if (
              (await link.getAttribute('href')) !==
              `/transactions/${selectedTransaction.transaction_id}`
            )
              throw new Error('Balanced split-tender row did not open its transaction ID');
          } else {
            await page
              .locator('.tx-title-id')
              .filter({ hasText: selectedTransaction.transaction_id })
              .waitFor();
            await page.getByLabel('Transaction status: Matched').waitFor();
            await page.getByRole('heading', { name: 'Amount check' }).waitFor();
            const amountCheck = page
              .locator('.tx-sub')
              .filter({ has: page.getByRole('heading', { name: 'Amount check' }) });
            await amountCheck.getByText('Balanced', { exact: true }).waitFor();
            await amountCheck.getByText('$20.00', { exact: true }).first().waitFor();
            const cardRow = page.getByRole('row').filter({ hasText: 'Card' });
            const cashRow = page.getByRole('row').filter({ hasText: 'Cash' });
            await cardRow.getByText('$12.00', { exact: true }).waitFor();
            await cashRow.getByText('$8.00', { exact: true }).waitFor();
            const processorLink = page.getByRole('link', {
              name: 'Processor capture',
              exact: true,
            });
            await processorLink.waitFor();
            await page.locator('.tx-rel-list').getByText('$12.00', { exact: true }).waitFor();
            if ((await page.getByRole('link', { name: /Open case/ }).count()) > 0)
              throw new Error('Clean balanced split tender unexpectedly displayed an audit case');
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_UNKNOWN_ITEM &&
          isUnknownProductScenario &&
          item.route.startsWith('/transactions/')
        ) {
          const transactionId = selectedTransaction?.transaction_id;
          const sourceRecordId = selectedTransaction?.source_record_id;
          const itemCode = selectedTransaction?.lines?.[0]?.item_code;
          const sourceItemCode = selectedTransaction?.source_payload?.item_code;
          if (!transactionId || !sourceRecordId || !itemCode || !sourceItemCode)
            throw new Error(
              'The item-not-found scenario needs transaction lineage and both source and normalized Product codes'
            );
          await page.locator('.tx-title-id').filter({ hasText: transactionId }).waitFor();
          await page.getByText('Product not found', { exact: true }).waitFor();
          await page.getByText(itemCode, { exact: true }).first().waitFor();
          const tender = selectedTransaction.tenders?.[0];
          const tenderLabel = tender?.tender_type || tender?.type;
          if (tenderLabel) await page.getByText(tenderLabel, { exact: true }).first().waitFor();
          else await page.getByText('No tenders were sent.', { exact: true }).waitFor();
          const detailsLink = page.getByRole('link', { name: 'Details and source' });
          if ((await detailsLink.getAttribute('href')) !== '#details')
            throw new Error('The transaction source link did not point to the Details section');
          await detailsLink.click();
          await page.locator('#details').waitFor({ state: 'visible' });
          await page.getByText(sourceRecordId, { exact: true }).waitFor();
          await page.getByRole('button', { name: 'View original payload' }).click();
          const payloadDrawer = page.getByRole('dialog', { name: 'Original payload as received' });
          await payloadDrawer.waitFor({ state: 'visible' });
          await payloadDrawer.getByText(sourceItemCode, { exact: true }).waitFor();
          if (sourceItemCode !== itemCode) {
            await page.getByText(itemCode, { exact: true }).first().waitFor();
            if (await payloadDrawer.getByText(itemCode, { exact: true }).count())
              throw new Error(
                'The original POS payload was rewritten with the normalized Product code'
              );
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_MISSING_TENDER &&
          selectedExceptionType === 'TENDER_MISSING' &&
          selectedTransaction &&
          item.route.startsWith('/transactions/')
        ) {
          if ((selectedTransaction.tenders || []).length > 0)
            throw new Error('The missing-tender fixture unexpectedly includes tender rows');
          await page.getByText('Missing tender detail', { exact: true }).waitFor();
          await page.getByText('Tender detail missing', { exact: true }).waitFor();
          await page.getByText('No tenders were sent.', { exact: true }).waitFor();
          await page.getByText('Items vs amount', { exact: true }).waitFor();
          await page.getByText('Matches', { exact: true }).waitFor();
        }
        if (
          process.env.UI_AUDIT_VERIFY_HEADER_ONLY_DETAIL &&
          selectedExceptionType === 'ITEM_DETAIL_MISSING' &&
          item.route.startsWith('/transactions/')
        ) {
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.getByRole('link', { name: 'Item detail missing', exact: true }).waitFor();
          await flagged.getByRole('link', { name: /Open case/ }).waitFor();
          await page
            .getByText(
              'Tender total matches the transaction amount. Item total is unverified because no item lines were sent.',
              { exact: true }
            )
            .waitFor();
          await page.getByRole('row').filter({ hasText: 'Cash' }).waitFor();
          if (await flagged.getByRole('link', { name: 'Product not found', exact: true }).count())
            throw new Error('Header-only transaction inferred a Product error without item lines');
        }
        if (
          process.env.UI_AUDIT_VERIFY_PARTIAL_ITEM_DETAIL &&
          selectedExceptionType === 'ITEM_DETAIL_MISSING' &&
          selectedTransaction &&
          item.route.startsWith('/transactions/')
        ) {
          if ((selectedTransaction.lines || []).length !== 1)
            throw new Error('The partial-detail fixture must contain exactly one loaded line');
          if (selectedTransaction.source_payload?.expected_line_count !== 2)
            throw new Error('The partial-detail source must explicitly declare two lines');
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.getByRole('link', { name: 'Item detail missing', exact: true }).waitFor();
          await page
            .getByText(
              'POS declares 2 item lines; 1 loaded. Keep line totals unverified until complete source detail is synchronized, then re-audit.',
              { exact: true }
            )
            .waitFor();
          const loadedLineRow = page
            .getByRole('row')
            .filter({ hasText: selectedTransaction.lines[0].item_code });
          await loadedLineRow
            .filter({ hasText: selectedTransaction.lines[0].description || '' })
            .waitFor();
          if (await flagged.getByRole('link', { name: 'Product not found', exact: true }).count())
            throw new Error('Partial item detail inferred a Product error without evidence');
        }
        if (
          process.env.UI_AUDIT_VERIFY_MISSING_TAX &&
          selectedExceptionType === 'TAX_MISMATCH' &&
          selectedTransaction &&
          item.route.startsWith('/transactions/')
        ) {
          const line = selectedTransaction.lines?.[0];
          if (!line || Number(line.tax_rate || 0) <= 0 || Number(line.tax_amount || 0) !== 0)
            throw new Error('The missing-tax fixture needs a positive expected rate and zero tax');
          if ((selectedTransaction.taxes || []).length)
            throw new Error('The missing-tax fixture unexpectedly includes charged tax rows');
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.getByRole('link', { name: 'Tax mismatch', exact: true }).waitFor();
          await flagged.getByRole('link', { name: /Open case/ }).waitFor();
          await page.getByText('No tax was charged.', { exact: true }).waitFor();
          const amountCheck = page.locator('.tx-totals');
          await amountCheck.getByText('Item tax', { exact: true }).waitFor();
          await amountCheck.getByText('+ $0.00', { exact: true }).waitFor();
          await amountCheck.getByText('Items vs amount', { exact: true }).waitFor();
          await amountCheck.getByText('Paid vs amount', { exact: true }).waitFor();
          const matches = amountCheck.getByText('Matches', { exact: true });
          if ((await matches.count()) !== 2)
            throw new Error('The amount and tender checks should remain independently balanced');
        }
        if (
          process.env.UI_AUDIT_VERIFY_TRANSACTION_TAX_RECON &&
          selectedExceptionType === 'TAX_MISMATCH' &&
          targetPath.startsWith('/transactions/')
        ) {
          const itemTax = page.getByText('Item tax', { exact: true });
          await itemTax.waitFor();
          const itemTaxAmount = await itemTax.evaluate((label) =>
            label.nextElementSibling?.textContent?.trim()
          );
          if (!itemTaxAmount?.includes('$0.00')) {
            throw new Error(
              `Item-line tax was not distinguished from transaction tax: ${itemTaxAmount}`
            );
          }
          await page
            .getByRole('heading', { name: 'Transaction tax detail', exact: true })
            .waitFor();
          const transactionTax = page.getByRole('row').filter({ hasText: '7.50%' });
          const transactionTaxText = await transactionTax.innerText();
          if (!transactionTaxText.includes('TX') || !transactionTaxText.includes('$7.50')) {
            throw new Error(
              'The transaction tax detail did not show its tax code and reported amount'
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'transaction-tax-summary-versus-item-tax.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_MISSING_TENDER &&
          selectedExceptionType === 'TENDER_MISSING' &&
          selectedTransaction &&
          item.route.startsWith('/cases/') &&
          item.route !== '/cases'
        ) {
          const summary = page.locator('.case-summary');
          const expectedAmount = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoExceptionAmount));
          const expectedExposure = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoExceptionExposure));
          const summaryText = await summary.innerText();
          if (!summaryText.includes(expectedAmount) || !summaryText.includes(expectedExposure))
            throw new Error(
              `The missing-tender case summary omits the exception amount or exposure: ${summaryText}`
            );
          if (
            !(await summary
              .getByRole('progressbar', { name: 'Evidence completeness' })
              .getAttribute('aria-valuenow')) ||
            (await summary
              .getByRole('progressbar', { name: 'Evidence completeness' })
              .getAttribute('aria-valuenow')) === '100'
          )
            throw new Error('The missing tender was incorrectly presented as fully evidenced');
          await summary
            .getByLabel('Required evidence gaps')
            .getByText(/Tender\/payment evidence/)
            .waitFor({ timeout: 5000 });
          await page.locator('.case-tabs button').filter({ hasText: 'Records & evidence' }).click();
          const sourceRecordId = selectedTransaction.source_record_id;
          const transactionId = selectedTransaction.transaction_id;
          if (!sourceRecordId || !transactionId)
            throw new Error('The missing-tender scenario lacks transaction/source identity');
          const sourceRow = page
            .locator('.case-source-table')
            .getByRole('row')
            .filter({ hasText: sourceRecordId });
          await sourceRow.waitFor({ state: 'visible' });
          if (!(await sourceRow.innerText()).includes(transactionId))
            throw new Error('The source receipt is not linked to its transaction ID');
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).click();
        }
        if (
          process.env.UI_AUDIT_VERIFY_DUPLICATE_CASE &&
          selectedExceptionType === 'DUPLICATE_SALES' &&
          item.route.startsWith('/cases/')
        ) {
          if ((selectedSource?.transactions?.length || 0) < 2)
            throw new Error('The duplicate case fixture must include both candidate sales');
          const caseSummary = await page.locator('.case-summary').innerText();
          if (
            !caseSummary.includes('33%') ||
            !caseSummary.includes('Missing: Payment authorization') ||
            !caseSummary.includes('Missing: Settlement status')
          )
            throw new Error(
              `The duplicate case did not show its outstanding ontology evidence: ${caseSummary}`
            );
          await page
            .getByText('Agent review unavailable. Automated checks found no cause.', {
              exact: true,
            })
            .waitFor();
          const workflow = page.getByText('Confirm which sale belongs in the day total', {
            exact: true,
          });
          await workflow.waitFor();
          const workflowText = await workflow.innerText();
          if (/\b(?:GL|ledger)\b|Reverse the duplicate/i.test(workflowText))
            throw new Error(`Duplicate guidance crosses the Sales Audit boundary: ${workflowText}`);
          await page.locator('.case-tabs button').filter({ hasText: 'Records & evidence' }).click();
          const sourceTable = page.locator('.case-source-table');
          for (const transaction of selectedSource.transactions) {
            if (!transaction.transaction_id || !transaction.source_record_id)
              throw new Error('A duplicate candidate is missing transaction or source identity');
            const row = sourceTable.getByRole('row').filter({
              hasText: transaction.source_record_id,
            });
            await row.waitFor({ state: 'visible' });
            const rowText = await row.innerText();
            if (!rowText.includes(transaction.transaction_id))
              throw new Error(
                `Duplicate source ${transaction.source_record_id} is not linked to transaction ${transaction.transaction_id}`
              );
            const expectedAmount = new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency: transaction.currency || demoCurrency,
            }).format(Number(transaction.amount));
            if (
              !rowText.includes(expectedAmount) ||
              (transaction.payment_reference && !rowText.includes(transaction.payment_reference))
            ) {
              throw new Error(
                `Duplicate source ${transaction.source_record_id} omitted its amount or payment reference: ${rowText}`
              );
            }
          }
          if (
            selectedSource.scenario ===
              'duplicate-shared-payment-reference-different-amounts-ambiguous' &&
            !selectedSource.transactions.every((transaction) => transaction.tenders?.[0]?.reference)
          ) {
            throw new Error(
              'The ambiguous duplicate fixture must retain each tender authorization'
            );
          }
          if (
            selectedSource.scenario ===
            'duplicate-shared-payment-reference-different-amounts-ambiguous'
          ) {
            const sourceTableText = await sourceTable.innerText();
            for (const reference of selectedSource.transactions.map(
              (transaction) => transaction.tenders[0].reference
            )) {
              if (!sourceTableText.includes(reference))
                throw new Error(
                  `The duplicate evidence table omitted tender reference ${reference}`
                );
            }
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'duplicate-candidate-evidence_desktop.png'),
            fullPage: true,
          });
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).click();
          await workflow.waitFor({ state: 'visible' });
          if (await page.getByRole('button', { name: /^Request missing evidence$/i }).count())
            throw new Error('The duplicate case exposed a request-evidence action');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'duplicate-evidence-gap-overview_desktop.png'),
            fullPage: false,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_AMOUNT_MISMATCH_WORKFLOW &&
          selectedExceptionType === 'AMOUNT_MISMATCH' &&
          item.route.startsWith('/cases/')
        ) {
          const workflow = page.getByText(demoExpectedWorkflow, { exact: false }).first();
          await workflow.waitFor({ state: 'visible' });
          const workflowText = await workflow.innerText();
          if (!workflowText.includes('configured tolerance') || !workflowText.includes('Store Day'))
            throw new Error(`Amount-mismatch guidance omitted its audit checks: ${workflowText}`);
          if (/\b(?:GL|ledger)\b/i.test(workflowText))
            throw new Error(`Amount-mismatch guidance crosses into ledger work: ${workflowText}`);
        }
        if (
          process.env.UI_AUDIT_VERIFY_MULTI_TENDER &&
          (selectedTransaction?.tenders?.length || 0) > 1 &&
          item.route.startsWith('/transactions/')
        ) {
          await page.getByRole('heading', { name: /Amount check/ }).waitFor();
          await page.getByText('Balanced', { exact: true }).first().waitFor();
          const total = page.getByText(
            new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency: selectedTransaction.currency || 'USD',
            }).format(Number(selectedTransaction.amount))
          );
          await total.first().waitFor();
          for (const tender of selectedTransaction.tenders) {
            const tenderType = tender.tender_type || tender.type;
            const row = page.getByRole('row').filter({ hasText: tenderType }).first();
            await row.waitFor({ state: 'visible' });
            const expectedAmount = new Intl.NumberFormat('en-US', {
              style: 'currency',
              currency: selectedTransaction.currency || 'USD',
            }).format(Number(tender.amount));
            if (!(await row.innerText()).includes(expectedAmount))
              throw new Error(
                `The ${tenderType} tender did not show ${expectedAmount}: ${await row.innerText()}`
              );
          }
          if (
            selectedExceptionType === 'TENDER_NOT_FOUND' &&
            !(await page.getByText('Tender not found', { exact: true }).count())
          )
            throw new Error(
              'The balanced multi-tender transaction omitted its tender-type finding'
            );
        }
        if (process.env.UI_AUDIT_VERIFY_UNKNOWN_TENDER && item.route.startsWith('/transactions/')) {
          if (
            selectedExceptionType !== 'TENDER_NOT_FOUND' ||
            selectedTransaction?.tenders?.length !== 1
          ) {
            throw new Error('The unknown-tender check requires one TENDER_NOT_FOUND transaction');
          }
          const tender = selectedTransaction.tenders[0];
          const tenderType = tender.tender_type || tender.type;
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.getByRole('link', { name: 'Tender not found', exact: true }).waitFor();
          const tenderRow = page.getByRole('row').filter({ hasText: tenderType }).first();
          await tenderRow.waitFor({ state: 'visible' });
          const tenderRowText = await tenderRow.innerText();
          const expectedAmount = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: selectedTransaction.currency || 'USD',
          }).format(Number(tender.amount));
          if (!tenderRowText.includes(expectedAmount)) {
            throw new Error(`The unknown ${tenderType} tender row omitted ${expectedAmount}`);
          }
          await page.getByRole('heading', { name: 'Amount check' }).waitFor();
          await page.getByText('Tender total matches the transaction amount.').waitFor();
          if (!(await page.getByText('Balanced', { exact: true }).count())) {
            throw new Error('Unknown tender type incorrectly changed the balanced amount check');
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_TENDER_VARIANCE &&
          item.route.startsWith('/transactions/') &&
          (selectedTransaction?.tenders?.length || 0) > 0
        ) {
          const tendered = selectedTransaction.tenders.reduce(
            (sum, tender) => sum + Number(tender.amount || 0),
            0
          );
          const variance = tendered - Number(selectedTransaction.amount || 0);
          if (Math.abs(variance) < 0.01)
            throw new Error('The selected tender-variance scenario is balanced');
          const formattedVariance = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: selectedTransaction.currency || 'USD',
          }).format(Math.abs(variance));
          if (selectedTransaction.lines?.length) {
            await page.getByText('Paid vs amount', { exact: true }).waitFor();
            await page
              .getByText(`${formattedVariance} ${variance < 0 ? 'short' : 'over'}`, {
                exact: false,
              })
              .waitFor();
          } else {
            const expected = `Tenders are ${formattedVariance} ${variance < 0 ? 'short' : 'over'} the transaction amount. Item total is unverified because no item lines were sent.`;
            await page.getByText(expected, { exact: true }).waitFor();
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_RETURN_SCENARIO &&
          item.route.startsWith('/cases/') &&
          item.route !== '/cases'
        ) {
          const summary = page.locator('.case-summary');
          const expectedAmount = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoExceptionAmount));
          const expectedExposure = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoExceptionExposure));
          const summaryText = await summary.innerText();
          if (!summaryText.includes(expectedAmount) || !summaryText.includes(expectedExposure))
            throw new Error(
              `The return case summary does not show the exception amount and exposure (${expectedAmount}, ${expectedExposure}): ${summaryText}`
            );
        }
        if (
          process.env.UI_AUDIT_VERIFY_RETURN_SCENARIO &&
          selectedTransaction?.type === 'Return' &&
          item.route.startsWith('/transactions/')
        ) {
          const original = (selectedSource?.transactions || []).find(
            (transaction) => transaction.type === 'Sale'
          );
          const returnedLine = selectedTransaction.lines?.[0];
          if (!original || !returnedLine)
            throw new Error('The selected return does not include its original sale and item line');
          const saleLink = page.getByRole('link', {
            name: `transaction ${original.transaction_id}`,
            exact: true,
          });
          await saleLink.waitFor();
          if ((await saleLink.getAttribute('href')) !== `/transactions/${original.transaction_id}`)
            throw new Error('The return did not link to its original sale transaction');
          if (original.source_record_id)
            await page
              .getByText(`Source record: ${original.source_record_id}`, { exact: true })
              .waitFor();
          const itemRow = page.getByRole('row').filter({ hasText: returnedLine.item_code }).first();
          const originalLine = original.lines?.find(
            (line) => line.item_code === returnedLine.item_code
          );
          const transactionIndex = selectedSource.transactions.findIndex(
            (transaction) => transaction.transaction_id === selectedTransaction.transaction_id
          );
          const returnedBefore = selectedSource.transactions
            .slice(0, transactionIndex)
            .filter((transaction) => transaction.type === 'Return')
            .flatMap((transaction) => transaction.lines || [])
            .filter((line) => line.item_code === returnedLine.item_code)
            .reduce((sum, line) => sum + Number(line.quantity || 0), 0);
          const expectedQuantities = [
            returnedLine.quantity,
            originalLine?.quantity ?? '—',
            returnedBefore,
          ];
          const quantityCells = await itemRow.locator('td').allTextContents();
          const quantityMismatch = expectedQuantities.some((expected, index) => {
            const actual = quantityCells[index + 1]?.trim() || '';
            if (expected === '—') return actual !== expected;
            const actualNumber = Number(actual);
            const expectedNumber = Number(expected);
            return (
              !Number.isFinite(actualNumber) ||
              !Number.isFinite(expectedNumber) ||
              Math.abs(actualNumber - expectedNumber) > 0.000001
            );
          });
          if (quantityMismatch)
            throw new Error(
              `The return comparison quantities were not current-first, sold, and prior: ${quantityCells.join(' | ')}`
            );
          const shouldOverReturn = (selectedSource.exceptions || []).some(
            (exception) =>
              exception.type === 'RETURN_OVER_SOLD' && Number(exception.amount || 0) > 0
          );
          if (shouldOverReturn) {
            await page.getByText('Returns more than was sold', { exact: true }).waitFor();
            await itemRow.getByText('Over-returned', { exact: true }).waitFor();
          } else if (
            (await page.getByText('Returns more than was sold', { exact: true }).count()) > 0 ||
            (await itemRow.getByText('Over-returned', { exact: true }).count()) > 0
          ) {
            throw new Error('A return that exactly equals sold quantity was incorrectly flagged');
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_RETURN_NO_ORIGINAL === '1' &&
          selectedTransaction?.type === 'Return' &&
          item.route.startsWith('/transactions/')
        ) {
          await page.getByText('SALE-MISSING', { exact: true }).waitFor();
          await page.getByText(/was found for this Store/).waitFor();
          await page.getByText(/Sold quantity cannot be verified/).waitFor();
          await page.getByText(/cross-store return policy/).waitFor();
          if ((await page.getByText('Returns more than was sold', { exact: true }).count()) > 0)
            throw new Error(
              'A return with no located original sale was incorrectly labeled over-returned'
            );
          if ((await page.getByRole('link', { name: /transaction .*original/i }).count()) > 0)
            throw new Error(
              'A return with missing lineage unexpectedly linked an original transaction'
            );
        }
        if (
          process.env.UI_AUDIT_VERIFY_RETURN_NO_REFERENCE === '1' &&
          selectedTransaction?.type === 'Return' &&
          item.route.startsWith('/transactions/')
        ) {
          await page.getByText(/No original sale was referenced/).waitFor();
          await page.getByText(/return without a receipt/).waitFor();
          if ((await page.getByText('SALE-MISSING', { exact: true }).count()) > 0)
            throw new Error('A return without a reference displayed a fabricated sale identifier');
          if ((await page.getByText('Returns more than was sold', { exact: true }).count()) > 0)
            throw new Error(
              'A return with no original reference was incorrectly labeled over-returned'
            );
          if (
            /request evidence|request (?:the )?receipt/i.test(
              await page.locator('main').innerText()
            )
          )
            throw new Error('The return review asked the auditor to request missing evidence');
        }
        if (
          returnLineageFixture &&
          selectedTransaction?.type === 'Return' &&
          item.route.startsWith('/transactions/')
        ) {
          await page.getByText('RET-1001', { exact: true }).waitFor();
          if (returnReferenceRequired) {
            const finding = page.getByRole('region', { name: 'Why this transaction is flagged' });
            const caseLink = finding.getByRole('link', { name: 'Open case DEMO-RETURN-REF-001' });
            await caseLink.waitFor();
            await caseLink.click();
            await page.waitForURL(`**/cases/${encodeURIComponent(demoCaseId)}`);
            await page.getByText('Recover the original-sale reference for this return').waitFor();
            await page.getByText('Original POS record and receipt reference').waitFor();
            await page
              .getByText('Fresh approved-rule result after corrected return detail arrives')
              .waitFor();
            await page.getByText('Awaiting source data', { exact: true }).waitFor();
            await page
              .getByText(
                'Recommendation awaits source data; approval is blocked until the case is rechecked.'
              )
              .waitFor();
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'return-reference-required-case_overview_desktop.png'
              ),
              fullPage: true,
            });
            await page.getByRole('button', { name: /Activity & notes/ }).click();
            await page
              .getByText(
                /Evidence supports No original.sale reference is present in the received POS return/
              )
              .waitFor();
            await page.getByText(/Inconclusive No original sale exists/).waitFor();
            await page.getByText('Checks performed').waitFor();
            await page.getByText('List transaction details').waitFor();
            await page.getByText('Get source record').waitFor();
            await page.getByText('POS-RETURN-RECEIPT-DEMO-001').first().waitFor();
            await page.getByText('Scope: Return reference required', { exact: false }).waitFor();
            if (await page.getByRole('button', { name: /^Prepare evidence request:/i }).count())
              throw new Error('The return case exposed a request-evidence action');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'return-reference-required-case_desktop.png'),
              fullPage: true,
            });
            await page.goBack();
            await page.waitForURL(
              `**/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}`
            );
          } else if (returnWithoutLocatedSale) {
            const finding = page.getByRole('region', { name: 'Why this transaction is flagged' });
            const caseLink = finding.getByRole('link', { name: 'Open case DEMO-RETURN-LINK-001' });
            await caseLink.waitFor();
            await caseLink.click();
            await page.waitForURL(`**/cases/${encodeURIComponent(demoCaseId)}`);
            await page.getByText('Resolve the original-sale link', { exact: true }).waitFor();
            await page
              .getByText(/Fresh link and audit result after source data is synchronized/)
              .waitFor();
            await page.getByText('Awaiting source data', { exact: true }).waitFor();
            await page
              .getByText(
                'Recommendation awaits source data; approval is blocked until the case is rechecked.'
              )
              .waitFor();
            const evidenceGaps = page.getByLabel('Required evidence gaps');
            await evidenceGaps
              .getByText('Missing: POS Sale record with exact reference SALE-MISSING', {
                exact: true,
              })
              .waitFor();
            const approvalButtons = page.getByRole('button', {
              name: /^(Approve|Approve manual review)$/i,
            });
            const approvalEnabled = await approvalButtons.evaluateAll((buttons) =>
              buttons.some(
                (button) => !button.disabled && button.getAttribute('aria-disabled') !== 'true'
              )
            );
            if (approvalEnabled)
              throw new Error('The unresolved Return exposed an enabled Finance approval action');
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'return-link-unresolved-case_overview_desktop.png'
              ),
              fullPage: true,
            });
            await page.getByRole('button', { name: /Activity & notes/ }).click();
            await page
              .getByText(/Supported The Return supplied original-sale reference SALE-MISSING:/i)
              .waitFor();
            await page.getByText('Inconclusive', { exact: true }).first().waitFor();
            await page.getByText(/No original sale exists/, { exact: false }).waitFor();
            await page.getByText('List transaction details').waitFor();
            await page.getByText('Get source record').waitFor();
            await page.getByText('List transactions').waitFor();
            await page.getByText('POS-RETURN-RECEIPT-DEMO-001').first().waitFor();
            if (await page.getByRole('button', { name: /request evidence/i }).count())
              throw new Error('The unresolved Return case exposed an evidence-request action');
            if (await page.getByRole('button', { name: /^Prepare evidence request:/i }).count())
              throw new Error('The unresolved Return case exposed a prepared evidence request');
            if (await page.getByRole('link', { name: /transaction .*SALE-MISSING/i }).count())
              throw new Error('The unresolved Return case linked to a guessed Sale');
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'return-link-unresolved-agent_activity_desktop.png'
              ),
              fullPage: true,
            });
            await page.getByRole('button', { name: /Records & evidence/ }).click();
            await page.getByRole('columnheader', { name: 'Requirement' }).waitFor();
            const returnSourceRow = page
              .getByRole('row')
              .filter({ hasText: 'POS-RETURN-RECEIPT-DEMO-001' });
            await returnSourceRow
              .getByText('Original Sale SALE-MISSING', { exact: true })
              .waitFor();
            if (await returnSourceRow.getByText('No reference', { exact: true }).count())
              throw new Error('The source evidence row omitted the Return original-sale reference');
            if (await page.getByRole('heading', { name: 'POS source Product details' }).count())
              throw new Error('A Return-only source record was misclassified as Product evidence');
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'return-link-unresolved-case_evidence_desktop.png'
              ),
              fullPage: true,
            });
            const evidenceHeading = page.getByRole('heading', {
              name: 'Evidence',
              exact: true,
            });
            await evidenceHeading.evaluate((element) =>
              element.scrollIntoView({ block: 'start', behavior: 'instant' })
            );
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'return-link-unresolved-evidence-details_desktop.png'
              ),
              fullPage: true,
            });
            await page.goBack();
            await page.waitForURL(
              `**/transactions/${encodeURIComponent(selectedTransaction.transaction_id)}`
            );
          } else {
            await page
              .getByText('No case was raised from this transaction.', { exact: true })
              .waitFor();
          }
          if (returnCrossStoreCandidate) {
            const candidateTable = page.getByRole('region', {
              name: 'Cross-store sale candidates',
            });
            await candidateTable
              .getByRole('link', { name: 'DEMO-TX-CROSS-STORE-SALE-001' })
              .waitFor();
            await candidateTable.getByText('DEMO-OTHER-STORE-1', { exact: true }).waitFor();
            await candidateTable.getByText(/not linked/).waitFor();
            if (await page.getByText('Returns more than was sold', { exact: true }).count())
              throw new Error('An unlinked cross-store candidate was treated as a verified sale');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'cross-store-return-candidate_desktop.png'),
              fullPage: true,
            });
          }
          const returnAmountCheck = page.locator('dl.tx-totals');
          await returnAmountCheck.getByText('Items vs amount', { exact: true }).waitFor();
          await returnAmountCheck.getByText('Matches', { exact: true }).first().waitFor();
          if ((await returnAmountCheck.getByText('-$12.50', { exact: true }).count()) < 2) {
            throw new Error('Return item and transaction amounts do not share the refund sign');
          }
          if (await page.getByText('Unbalanced', { exact: true }).count()) {
            throw new Error('The balanced return detail was displayed as unbalanced');
          }
        }
        if (
          targetPath.startsWith('/transactions/') &&
          targetPath !== '/transactions' &&
          new URL(page.url()).pathname.startsWith('/transactions/')
        ) {
          const expectedTransactionId = decodeURIComponent(targetPath.split('/').at(-1));
          await page.locator('.tx-title-id').filter({ hasText: expectedTransactionId }).waitFor();
          if (!(await page.getByRole('button', { name: 'Copy transaction ID' }).isVisible()))
            throw new Error(
              `Transaction ${expectedTransactionId} did not expose its ID copy action`
            );
          if (selectedTransaction && (selectedTransaction.items?.length || 0) > 0)
            await page.getByRole('button', { name: 'Export details' }).waitFor();
          if (
            selectedSource &&
            selectedTransaction &&
            !process.env.UI_AUDIT_REAUDIT_UNCHANGED &&
            !process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE &&
            !process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE &&
            !process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE
          ) {
            const refreshButton = page.getByRole('button', { name: 'Refresh audit errors' });
            const missingStoreDay = page.getByText(/No Store Day record was found/);
            if (await missingStoreDay.count()) {
              await refreshButton.waitFor({ state: 'visible' });
              if (!(await refreshButton.isDisabled()))
                throw new Error('Re-audit was enabled even though the Store Day record is missing');
              await page.getByRole('link', { name: 'Review this Store Day' }).waitFor();
            } else {
              const operationalCloseGate = page.getByText(
                'Available after the Store Day is operationally closed.',
                { exact: true }
              );
              if (await operationalCloseGate.count()) {
                await operationalCloseGate.waitFor();
                if (!(await refreshButton.isDisabled()))
                  throw new Error('Re-audit was enabled before operational Store Day close');
              } else if (await refreshButton.isDisabled()) {
                throw new Error(
                  'Re-audit remained disabled after the Store Day close gate cleared'
                );
              }
            }
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_ITEM_SUMMARY_DRILLDOWN &&
          selectedTransaction?.lines?.length
        ) {
          const line = selectedTransaction.lines[0];
          const row = page.getByRole('row').filter({ hasText: line.item_code }).first();
          await row.waitFor({ state: 'visible' });
          const transactionCount = row.getByRole('link').first();
          await transactionCount.click();
          await page.waitForURL('**/transactions?*');
          const drilldown = new URL(page.url());
          if (
            drilldown.pathname !== '/transactions' ||
            drilldown.searchParams.get('item_code') !== line.item_code ||
            drilldown.searchParams.get('store_id') !== demoStoreId ||
            drilldown.searchParams.get('currency') !== (selectedTransaction.currency || 'USD')
          )
            throw new Error(`Item Summary opened an incomplete transaction filter: ${drilldown}`);
          await page
            .getByRole('link', { name: selectedTransaction.transaction_id, exact: true })
            .waitFor();
        }
        if (process.env.UI_AUDIT_VERIFY_REGISTER_SUMMARY && selectedTransaction) {
          const row = page.getByRole('row').filter({ hasText: 'R1' }).first();
          await row.waitFor({ state: 'visible' });
          const transactionCount = row.getByRole('cell').nth(2).getByRole('link');
          await transactionCount.click();
          await page.waitForURL('**/transactions?*');
          const drilldown = new URL(page.url());
          if (
            drilldown.pathname !== '/transactions' ||
            drilldown.searchParams.get('store_id') !== demoStoreId ||
            drilldown.searchParams.get('register_id') !== 'R1' ||
            drilldown.searchParams.get('date_from') !==
              (selectedSource.business_date || '2026-10-01')
          )
            throw new Error(
              `Register Summary opened an incomplete transaction filter: ${drilldown}`
            );
          await page
            .getByRole('link', { name: selectedTransaction.transaction_id, exact: true })
            .waitFor();
        }
        if (process.env.UI_AUDIT_CASH_OFFICE_FLOW) {
          const store = page.getByRole('combobox', { name: 'Store' }).first();
          await store.click();
          await page.getByRole('option', { name: demoStoreId }).click();
          await page
            .locator('input[type="date"]')
            .first()
            .fill(selectedSource.business_date || '2026-10-01');
          const cashPosition = page.getByRole('region', { name: 'Store day cash position' });
          await cashPosition
            .getByText('No cash declared for this store day yet. Declare cash to see the position.')
            .waitFor();
          await page.getByRole('combobox', { name: 'Register' }).fill('R1');
          await page.getByRole('option', { name: /R1/ }).click();
          await page.getByRole('combobox', { name: 'Cashier' }).fill('C1');
          await page.getByRole('option', { name: /C1/ }).click();
          await page.getByLabel('Declared cash').fill('70.00');
          await page.getByLabel('Paid-out').fill('3.00');
          await page.getByLabel('Safe drop').fill('5.00');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'cash-office-declaration-entry_desktop.png'),
            fullPage: false,
          });
          await page.getByRole('button', { name: 'Calculate control' }).click();
          await page.getByText(/Over\/Short: drawer variance/).waitFor({ timeout: 5000 });
          await page.waitForFunction(
            () =>
              document
                .querySelector('[aria-label="Store day cash position"]')
                ?.innerText.includes('Accounted for') ?? false
          );
          if (/\bNaN\b/.test(await cashPosition.innerText()))
            throw new Error('Cash position displayed a non-numeric amount after declaration');
          if (
            cashDeclarationSubmission?.store_id !== demoStoreId ||
            cashDeclarationSubmission?.register_id !== 'R1' ||
            cashDeclarationSubmission?.cashier_id !== 'C1' ||
            cashDeclarationSubmission?.tender_type !== 'Cash' ||
            cashDeclarationSubmission?.declared_cash !== '70.00' ||
            cashDeclarationSubmission?.paid_out !== '3.00' ||
            cashDeclarationSubmission?.safe_drop !== '5.00'
          )
            throw new Error(
              `Unexpected cash declaration: ${JSON.stringify(cashDeclarationSubmission)}`
            );
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'cash-office-declaration-result_desktop.png'),
            fullPage: false,
          });
          await page.getByLabel('Deposit reference').fill('DEP-UI-1001');
          await page.getByLabel('Deposited amount').fill('75.00');
          await page.getByLabel('Bank account (optional)').fill('OPERATING-01');
          await page.getByRole('button', { name: 'Record deposit' }).click();
          await page.getByText(/Balanced: deposit variance/).waitFor({ timeout: 5000 });
          await page.getByText(/Balanced: deposit variance \$0\.00/).waitFor({ timeout: 5000 });
          const expectedCash = (selectedSource?.transactions || []).reduce((sum, transaction) => {
            const cashTenders = (transaction.tenders || []).filter(
              (entry) => String(entry.tender_type || entry.type).toLowerCase() === 'cash'
            );
            return (
              sum + cashTenders.reduce((subtotal, entry) => subtotal + Number(entry.amount || 0), 0)
            );
          }, 0);
          const expectedCashLabel = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(expectedCash);
          await page
            .getByRole('table')
            .filter({ hasText: expectedCashLabel })
            .first()
            .getByRole('cell', { name: expectedCashLabel, exact: true })
            .waitFor({ timeout: 5000 });
          const depositRow = page.getByRole('row').filter({ hasText: 'DEP-UI-1001' });
          if ((await depositRow.getByText('$75.00', { exact: true }).count()) !== 2)
            throw new Error('The banked deposit row must show expected and deposited amounts');
          await depositRow.getByText('$0.00', { exact: true }).waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'cash-office-deposit-result_desktop.png'),
            fullPage: false,
          });
          await page.getByRole('tab', { name: 'Over / short & vouchers' }).click();
          await page.getByRole('heading', { name: 'Over / short' }).waitFor();
          await page.getByText('Short · USD').waitFor({ timeout: 5000 });
          await page
            .locator('.cc-kpi')
            .filter({ hasText: 'Short · USD' })
            .getByText('$12.00')
            .waitFor({ timeout: 5000 });
          await page.getByText('Over · EUR').waitFor({ timeout: 5000 });
          await page.getByText('Mixed currency').waitFor({ timeout: 5000 });
          await page.getByText('Not comparable').first().waitFor({ timeout: 5000 });
          if (
            cashDepositSubmission?.store_id !== demoStoreId ||
            cashDepositSubmission?.deposit_reference !== 'DEP-UI-1001' ||
            cashDepositSubmission?.deposited_amount !== '75.00' ||
            cashDepositSubmission?.bank_account !== 'OPERATING-01'
          )
            throw new Error(`Unexpected cash deposit: ${JSON.stringify(cashDepositSubmission)}`);
        }
        if (process.env.UI_AUDIT_CASH_OFFICE_READ_ONLY) {
          await page.getByRole('heading', { name: 'Over / short' }).waitFor();
          await page.getByRole('heading', { name: 'Vouchers' }).waitFor();
          for (const heading of [
            'Declare cash',
            'Cash controls',
            'Record banked deposit',
            'Banked deposits',
          ]) {
            if (await page.getByRole('heading', { name: heading, exact: true }).count())
              throw new Error(`Read-only Cash Office displayed Finance control: ${heading}`);
          }
        }
        if (process.env.UI_AUDIT_REGISTER_EVENT_CORRECTION && demoRegisterEvent) {
          const row = page
            .getByRole('table')
            .first()
            .getByRole('row')
            .filter({ hasText: 'Paid out' })
            .last();
          await row.click();
          await page.getByText(`${demoStoreId} · R1 · ${selectedSource.business_date}`).waitFor();
          await page.getByLabel('Reason code').fill('PETTY_CASH');
          await page
            .getByLabel('Reason for correction')
            .fill('Verified the paid-out purpose against the register journal.');
          await page.getByRole('button', { name: 'Propose correction' }).click();
          await page.getByText('Register-event correction sent for Finance review.').waitFor();
          await page.getByText('Check the register journal before proposing a change.').waitFor();
          await page.getByText('A different Finance user must approve this correction.').waitFor();
          if (
            registerCorrectionRequest?.proposed_values?.reason_code !== 'PETTY_CASH' ||
            registerCorrectionRequest?.rationale !==
              'Verified the paid-out purpose against the register journal.' ||
            (await page.getByRole('button', { name: 'Approve', exact: true }).count()) ||
            (await page.getByRole('button', { name: 'Propose correction', exact: true }).count())
          )
            throw new Error(
              `Unexpected register-event proposal: ${JSON.stringify(registerCorrectionRequest)}`
            );
        }
        if (process.env.UI_AUDIT_REGISTER_EVENT_REVIEW && demoRegisterEvent) {
          const row = page
            .getByRole('table')
            .first()
            .getByRole('row')
            .filter({ hasText: 'Paid out' })
            .last();
          await row.click();
          await page.getByText('maker@example.test', { exact: false }).waitFor();
          await page.getByRole('button', { name: 'Approve', exact: true }).click();
          await page.getByText('Register-event correction approved.').waitFor();
          await page.getByText('Approved', { exact: true }).waitFor();
          await page.getByText('Paid out reason required', { exact: true }).waitFor({
            state: 'detached',
            timeout: 5000,
          });
        }
        if (process.env.UI_AUDIT_TENDER_DRILLDOWN && selectedTransaction?.tenders?.[0]) {
          await page
            .getByLabel('Tender, transaction type, or reference')
            .fill(selectedTransaction.tenders[0].type);
          await page.getByRole('button', { name: 'View summary', exact: true }).click();
          const countLink = page.getByRole('link', { name: '1', exact: true });
          await countLink.waitFor();
          await countLink.click();
          await page.waitForURL('**/transactions?*');
          const drilldown = new URL(page.url());
          if (
            drilldown.searchParams.get('tender_entry_type') !==
              selectedTransaction.tenders[0].type ||
            drilldown.searchParams.get('status') !== 'Exception' ||
            drilldown.searchParams.get('currency') !== selectedTransaction.currency
          )
            throw new Error(`Tender summary opened an incomplete transaction filter: ${drilldown}`);
          await page
            .getByRole('link', { name: selectedTransaction.transaction_id, exact: true })
            .waitFor();
        }
        if (process.env.UI_AUDIT_VERIFY_SCENARIO_CLOSE_GATES) {
          if (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
            throw new Error('Audit sign-off appeared while a case was still open');
          await page.getByRole('tab', { name: /Closure/ }).click();
          await page.getByText('Operational close is not ready.', { exact: true }).waitFor();
          await page
            .getByText('Source boundary: Awaiting source close event', { exact: true })
            .waitFor();
          if (
            await page
              .getByRole('button', { name: 'Request operational close', exact: true })
              .count()
          )
            throw new Error('Operational close request appeared before the source close boundary');
          if (await page.getByLabel('Evidence basis').count())
            throw new Error('The blocked close gate exposed an evidence-entry form');
        }
        if (process.env.UI_AUDIT_VERIFY_MANUAL_REVIEW) {
          const approve = page.getByRole('button', { name: 'Approve manual review', exact: true });
          await approve.waitFor({ state: 'visible' });
          if (!(await approve.isEnabled()))
            throw new Error('Finance could not approve a ready manual-review recommendation');
          await approve.click();
          await page.getByText('Add a rationale before approving or escalating.').waitFor();
          await page.getByLabel(/Decision rationale/).fill(demoManualReviewRationale);
          await approve.click();
          if (manualDecisionConfigFailure) {
            const unavailable = page.getByText(
              'Decision was not recorded because Sales Audit configuration could not be verified. Resolve the configuration issue, then try again.',
              { exact: true }
            );
            await unavailable.waitFor({ timeout: 5000 });
            const systemHealth = page.getByRole('link', { name: 'Review System Health' });
            if ((await systemHealth.getAttribute('href')) !== '/diagnostics/health')
              throw new Error('Configuration failure did not link to System Health');
            if (
              (await page.getByLabel(/Decision rationale/).inputValue()) !==
              demoManualReviewRationale
            )
              throw new Error('The Finance rationale was lost after the configuration failure');
            if (manualReviewStatus !== 'Proposed' || decisionSubmission !== null)
              throw new Error('The failed decision was presented as recorded');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'decision-config-unavailable_desktop.png'),
              fullPage: true,
            });
            await approve.click();
          }
          const approvalNotice = page.getByText('Recommendation approved.', { exact: true });
          await approvalNotice.waitFor({ timeout: 5000 });
          if (
            !(await approvalNotice
              .locator('..')
              .evaluate((node) => node.classList.contains('alert-success')))
          )
            throw new Error('The approval confirmation is not shown inline on the case');
          if ((await page.locator('.toast-stack .toast').count()) !== 0)
            throw new Error('The approval confirmation is covering the case as a toast');
          await page.getByRole('heading', { name: 'Decisions & follow-through' }).waitFor();
          await page.getByText('Authority: Passed').waitFor();
          await page.getByText(demoManualReviewRationale, { exact: false }).waitFor();
          if (
            await page.getByRole('button', { name: 'Approve manual review', exact: true }).count()
          )
            throw new Error('The approved manual-review recommendation remained actionable');
          await page.locator('.case-tabs button').filter({ hasText: 'Records & evidence' }).click();
          const sourceRecords = page.locator('.case-source-table');
          for (const orderId of ['ORDER-101', 'ORDER-102']) {
            await sourceRecords.getByRole('row').filter({ hasText: orderId }).waitFor();
          }
          if (
            decisionSubmission?.case_id !== demoCaseId ||
            decisionSubmission?.decision !== 'Approved' ||
            decisionSubmission?.decision_type !== 'Finance' ||
            decisionSubmission?.rationale !== demoManualReviewRationale
          )
            throw new Error(
              `Unexpected manual-review decision: ${JSON.stringify(decisionSubmission)}`
            );
          if (manualDecisionConfigFailure && manualDecisionConfigFailureCount !== 1)
            throw new Error('The configuration failure recovery did not run exactly once');
        }
        if (
          storeDayAgentTraceFlow &&
          (item.route === '/store-days' || item.route.startsWith('/store-days/'))
        ) {
          const progress = page.getByRole('list', { name: 'Store Day progress' });
          await progress.getByText('Audited · v1', { exact: true }).waitFor();
          await progress.getByText('Open', { exact: true }).waitFor();
          const readinessTable = page.getByRole('table', { name: 'Store Day readiness' });
          await readinessTable
            .getByRole('row', { name: /Audit completion Sales audit complete/i })
            .waitFor();
          await readinessTable
            .getByRole('row', { name: /Operational close boundary Waiting/ })
            .waitFor();
          await page.getByRole('tab', { name: /Closure/ }).click();
          await page.getByRole('heading', { name: /Store Day Agent activity \(3\)/ }).waitFor();
          const activity = page.getByRole('region', { name: /Store Day Agent activity/ });
          const activityTable = activity.getByRole('table');
          await activityTable.getByText('Totals recalculated').waitFor();
          await activityTable.getByText('Audit rule: Net Sales').waitFor();
          await activityTable.getByText('Total checked: Net Sales').waitFor();
          await activityTable.getByText('Observed $100.00 at Store').waitFor();
          await activityTable.getByText('Rule threshold: ABS_GT $1.00').waitFor();
          await activityTable.getByText('Awaiting source boundary').waitFor();
          await activityTable
            .getByText('Missing POS Day Close from register R2', { exact: false })
            .waitFor();
          await page.getByText('Auditing', { exact: true }).waitFor();
          await page.getByText('0 open of 0', { exact: true }).waitFor();
          if (await page.getByText('Operationally closed', { exact: true }).count())
            throw new Error(
              'The Store Day Agent trace showed a closed day without its source event'
            );
          if (await page.getByRole('button', { name: 'Approve operational close' }).count())
            throw new Error('The open Store Day exposed a close-approval action');
          await activity.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-agent-missing-boundary_desktop.png'),
            fullPage: true,
          });
          const readiness = page.getByRole('table', { name: 'Store Day readiness' });
          const sourceControlsAction = readiness.getByRole('button', {
            name: 'Review source controls',
          });
          await sourceControlsAction.waitFor();
          await sourceControlsAction.click();
          await page.getByRole('heading', { name: 'Source control totals' }).waitFor();
          await page.getByRole('heading', { name: 'Import log' }).waitFor();
          const sourceControlSection = page
            .locator('section')
            .filter({ has: page.getByRole('heading', { name: 'Source control totals' }) });
          const agentControlRow = sourceControlSection
            .getByRole('row')
            .filter({ hasText: 'POS-CONTROL-AGENT-DAY-001' });
          const agentControlText = await agentControlRow.innerText();
          for (const expected of ['POS-CONTROL-AGENT-DAY-001', '5', 'USD 100', 'Reconciled']) {
            if (!agentControlText.includes(expected))
              throw new Error(`Store Day trace omitted matched source control value ${expected}`);
          }
          if (
            await page.getByText('No source control totals for this day', { exact: true }).count()
          )
            throw new Error('Store Day readiness reported complete without a source control total');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-agent-source-controls_desktop.png'),
            fullPage: true,
          });
          const boundary = readinessTable.getByRole('row', {
            name: /Operational close boundary Waiting/,
          });
          const registerEventsLink = boundary.getByRole('link', {
            name: 'Review register events',
          });
          const registerEventsHref = await registerEventsLink.getAttribute('href');
          if (
            !registerEventsHref?.startsWith('/register-events?') ||
            !registerEventsHref.includes('event_type=day_close') ||
            !registerEventsHref.includes('register_id=R2') ||
            !registerEventsHref.includes('store_id=DEMO-010A574886ABB579') ||
            !registerEventsHref.includes('date_from=2026-10-01') ||
            !registerEventsHref.includes('date_to=2026-10-01')
          )
            throw new Error(
              `Missing POS Day Close link was not scoped to its source: ${registerEventsHref}`
            );
          const registerEventsResponse = page.waitForResponse((response) => {
            const url = new URL(response.url());
            return (
              url.pathname === '/api/register-events' &&
              url.searchParams.get('event_type') === 'day_close' &&
              url.searchParams.get('register_id') === 'R2'
            );
          });
          await registerEventsLink.click();
          await page.getByRole('heading', { name: 'Register Events' }).waitFor();
          await page.getByLabel('Store').waitFor();
          await registerEventsResponse;
          await page.waitForFunction(() => {
            const value = (label) => document.querySelector(`[aria-label="${label}"]`)?.value;
            return (
              value('Store') === 'DEMO-010A574886ABB579' &&
              value('Register ID') === 'R2' &&
              value('From business date') === '2026-10-01' &&
              value('To business date') === '2026-10-01'
            );
          });
          if (
            (await page.getByLabel('Store').inputValue()) !== 'DEMO-010A574886ABB579' ||
            (await page.getByLabel('Register ID').inputValue()) !== 'R2' ||
            (await page.getByLabel('From business date').inputValue()) !== '2026-10-01' ||
            (await page.getByLabel('To business date').inputValue()) !== '2026-10-01'
          )
            throw new Error('Register Events did not retain the Store Day source-boundary filters');
          if (
            !apiCalls.some(
              (call) =>
                call.startsWith('GET /api/register-events?') &&
                call.includes('event_type=day_close') &&
                call.includes('register_id=R2')
            )
          )
            throw new Error('Register Events did not query the missing Day Close source');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-agent-register-events_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_CORRECTION_FLOW) {
          await page.getByRole('button', { name: 'Propose correction' }).click();
          await page.getByRole('menuitem', { name: 'Correct item details' }).click();
          await page.getByLabel('Scanned at POS').fill('true');
          await page
            .getByLabel('Evidence and rationale')
            .fill('Verified the original POS scan metadata against the register journal.');
          const submitCorrection = page.getByRole('button', {
            name: 'Submit for Finance review',
            exact: true,
          });
          if (await submitCorrection.isDisabled())
            throw new Error('Correction stayed disabled after a line and rationale were supplied');
          await submitCorrection.click();
          await page
            .getByText('Correction submitted for Finance review.')
            .waitFor({ timeout: 5000 });
          if (
            correctionSubmission?.transaction_id !== selectedTransaction?.transaction_id ||
            correctionSubmission?.adjustment_type !== 'ItemDetails' ||
            correctionSubmission?.proposed_values?.line_no !==
              selectedTransaction?.lines?.[0]?.line_no ||
            correctionSubmission?.proposed_values?.fields?.source_attributes
              ?.swiped_or_scanned_at_pos !== 'true' ||
            !correctionSubmission?.rationale
          )
            throw new Error(
              `Unexpected transaction correction: ${JSON.stringify(correctionSubmission)}`
            );
          await page.waitForURL('**/corrections', { timeout: 5000 });
          const submittedCorrection = page
            .locator('tr')
            .filter({ hasText: process.env.UI_AUDIT_USER || 'ui-audit@example.test' })
            .first();
          await submittedCorrection.waitFor({ state: 'visible', timeout: 5000 });
          await submittedCorrection.click();
          await page
            .getByText('Verified the original POS scan metadata against the register journal.')
            .waitFor({ timeout: 5000 });
          await page
            .getByRole('link', { name: 'Open transaction', exact: true })
            .waitFor({ timeout: 5000 });
        }
        if (tenderAmountCorrectionFlow && item.route === '/corrections/new') {
          await page.getByRole('heading', { name: 'New correction' }).waitFor();
          await page
            .getByRole('button', { name: /Tender amount/ })
            .first()
            .click();
          await page.getByLabel('Tender entry to correct').selectOption('tender-row-1');
          await page.getByLabel('Current tender amount').waitFor();
          if ((await page.getByLabel('Current tender amount').inputValue()) !== '10.00')
            throw new Error('SA-003 replay did not load the existing $10.00 card tender');
          await page.getByLabel('Corrected tender amount').fill('12.00');
          await page
            .getByLabel('Evidence and rationale')
            .fill('POS receipt confirms the card tender was $12.00.');
          const impact = await page.getByLabel('Tender amount impact preview').innerText();
          if (!impact.includes('$18.00') || !impact.includes('$20.00'))
            throw new Error(
              `SA-003 impact preview omitted current or corrected balance: ${impact}`
            );
          await page
            .getByRole('button', { name: 'Submit for Finance review', exact: true })
            .click();
          await page.getByText('Correction submitted for Finance review.').waitFor();
          if (
            correctionSubmission?.adjustment_type !== 'TenderAmount' ||
            correctionSubmission?.transaction_id !== selectedTransaction?.transaction_id ||
            correctionSubmission?.proposed_values?.tender_id !== 'tender-row-1' ||
            correctionSubmission?.proposed_values?.amount !== 12 ||
            !correctionSubmission?.rationale
          )
            throw new Error(
              `SA-003 submitted an unexpected proposal: ${JSON.stringify(correctionSubmission)}`
            );
          await page.waitForURL('**/corrections', { timeout: 5000 });
          const proposalRow = page.getByRole('row').filter({ hasText: 'Tender Amount' });
          await proposalRow.waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'sa-003-tender-correction-awaiting-finance_desktop.png'
            ),
            fullPage: true,
          });
          activeUiAuditUser = 'finance.reviewer@example.test';
          activeUiAuditRole = 'finance';
          await page.reload({ waitUntil: 'domcontentloaded' });
          const financeProposal = page
            .getByRole('row')
            .filter({ hasText: correctionProposedBy })
            .first();
          await financeProposal.waitFor({ timeout: 5000 });
          await financeProposal.click();
          await page
            .getByText('POS receipt confirms the card tender was $12.00.', { exact: true })
            .waitFor();
          const approveTender = page.getByRole('button', { name: 'Approve', exact: true });
          await approveTender.waitFor({ state: 'visible' });
          if (!(await approveTender.isEnabled()))
            throw new Error('Finance reviewer could not approve SA-003 correction');
          await approveTender.click();
          await page.getByText('Correction approved.').waitFor({ timeout: 5000 });
          if (
            correctionReviewStatus !== 'Approved' ||
            selectedTransaction.tenders[0].amount !== '12.00'
          )
            throw new Error('SA-003 approval did not update the targeted tender row');
          await page.goto(`${BASE}/transactions/${selectedTransaction.transaction_id}`, {
            waitUntil: 'domcontentloaded',
          });
          const tenderTable = page
            .getByRole('table')
            .filter({ has: page.getByRole('columnheader', { name: 'Authorization' }) });
          await tenderTable
            .getByRole('row')
            .filter({ hasText: 'Card' })
            .getByText('$12.00', { exact: true })
            .waitFor({ timeout: 5000 });
          await tenderTable
            .getByRole('row')
            .filter({ hasText: 'Cash' })
            .getByText('$8.00', { exact: true })
            .waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'sa-003-tender-correction-approved_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_TAX_CORRECTION_FLOW && item.route.startsWith('/transactions/')) {
          await page.getByRole('button', { name: 'Propose correction' }).click();
          await page.getByRole('menuitem', { name: 'Summary tax', exact: true }).click();
          await page.waitForURL('**/corrections/new?*', { timeout: 5000 });
          await page.getByRole('heading', { name: 'New correction' }).waitFor();
          const correctedTax = page.getByLabel('Tax amount');
          if ((await correctedTax.inputValue()) !== '2.50')
            throw new Error('The summary tax correction did not load the current $2.50 tax row');
          await correctedTax.fill('7.50');
          await page
            .getByLabel('Evidence and rationale')
            .fill('Receipt confirms $7.50 tax on the $100.00 taxable sale.');
          const submitCorrection = page.getByRole('button', {
            name: 'Submit for Finance review',
            exact: true,
          });
          if (await submitCorrection.isDisabled())
            throw new Error(
              'Tax correction stayed disabled after its evidence and amount were entered'
            );
          await submitCorrection.click();
          await page
            .getByText('Correction submitted for Finance review.')
            .waitFor({ timeout: 5000 });
          if (
            correctionSubmission?.transaction_id !== selectedTransaction?.transaction_id ||
            correctionSubmission?.adjustment_type !== 'TaxDetail' ||
            correctionSubmission?.proposed_values?.tax_code !== 'TX' ||
            correctionSubmission?.proposed_values?.taxable_amount !== '100.00' ||
            correctionSubmission?.proposed_values?.tax_amount !== '7.50' ||
            !correctionSubmission?.rationale
          )
            throw new Error(`Unexpected tax correction: ${JSON.stringify(correctionSubmission)}`);
          await page.waitForURL('**/corrections', { timeout: 5000 });
          await page.locator('tr').filter({ hasText: 'Tax Detail' }).waitFor({ timeout: 5000 });
          await page
            .locator('.badge')
            .filter({ hasText: 'Awaiting review' })
            .last()
            .waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'tax-correction-awaiting-finance_desktop.png'),
            fullPage: true,
          });

          activeUiAuditUser = 'finance.reviewer';
          activeUiAuditRole = 'finance';
          await page.reload({ waitUntil: 'domcontentloaded' });
          const proposal = page.locator('tr').filter({ hasText: correctionProposedBy }).first();
          await proposal.waitFor({ state: 'visible', timeout: 5000 });
          if (await page.getByRole('button', { name: 'Approve', exact: true }).count())
            throw new Error(
              'Tax correction review controls appeared before the proposal was opened'
            );
          await proposal.click();
          await page
            .getByText('Receipt confirms $7.50 tax on the $100.00 taxable sale.', { exact: true })
            .waitFor({ timeout: 5000 });
          await page
            .getByText('Tax row TX · Sales tax · 7.5% · $7.50', { exact: true })
            .waitFor({ timeout: 5000 });
          const financeApprove = page.getByRole('button', { name: 'Approve', exact: true });
          if (!(await financeApprove.isEnabled()))
            throw new Error('Finance could not approve the proposed tax summary correction');
          await financeApprove.click();
          await page.getByText('Correction approved.').waitFor({ timeout: 5000 });
          if (
            correctionReviewStatus !== 'Approved' ||
            activeUiAuditUser === correctionProposedBy ||
            !taxCorrectionApproved
          )
            throw new Error('Tax detail was not independently approved by Finance');

          await page.goto(`${BASE}/transactions/${selectedTransaction.transaction_id}`, {
            waitUntil: 'domcontentloaded',
          });
          await page.getByRole('link', { name: 'Overview', exact: true }).click();
          const correctedTaxRow = page.getByRole('row').filter({ hasText: 'Sales tax' }).first();
          const correctedTaxText = await correctedTaxRow.innerText();
          if (!correctedTaxText.includes('$7.50') || correctedTaxText.includes('$2.50'))
            throw new Error(
              `Approved transaction detail did not show the corrected tax: ${correctedTaxText}`
            );
          await page.getByRole('button', { name: 'Refresh audit errors' }).click();
          await page
            .getByText(
              /Audit refreshed: 0 unmatched transactions; 1 exception transaction checked; 0 new cases created/
            )
            .waitFor({ timeout: 5000 });
          if (!taxAuditRefreshed || demoTransactionError !== null)
            throw new Error('The approved tax detail was not re-audited');

          await page.goto(
            `${BASE}/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`,
            { waitUntil: 'domcontentloaded' }
          );
          await page.getByText('New data arrived after these totals were calculated.').waitFor();
          const oldTaxTotal = page.getByRole('row').filter({ hasText: 'Tax' }).first();
          if (!(await oldTaxTotal.innerText()).includes('$2.50'))
            throw new Error('The pre-correction Store Day tax total was not preserved as stale');
          activeUiAuditUser = 'finance.tax-day-reopener';
          activeUiAuditRole = 'finance';
          await page.getByRole('button', { name: 'Reopen…', exact: true }).click();
          await page.getByRole('tab', { name: /Closure/ }).click();
          const reopenRationale = 'Approved tax correction requires current Store Day totals.';
          const reopenButton = page.getByRole('button', { name: 'Reopen', exact: true });
          if (!(await reopenButton.isDisabled()))
            throw new Error('Store Day reopen was enabled before its rationale was entered');
          await page.getByLabel('Reopen rationale').fill(reopenRationale);
          await reopenButton.click();
          await page.locator('.title-with-status').getByText('Reopened', { exact: true }).waitFor();
          if (!dayReopened || reopenSubmission?.rationale !== reopenRationale)
            throw new Error('Finance did not reopen the Store Day with the required rationale');
          await page.getByRole('button', { name: 'Re-total', exact: true }).click();
          const retotalDialog = page.getByRole('dialog', { name: 'Re-total Store Day' });
          await retotalDialog.waitFor();
          const retotalButton = retotalDialog.getByRole('button', { name: /^Re-total$/ });
          if (!(await retotalButton.isDisabled()))
            throw new Error('Tax correction re-total was enabled without a reason');
          const retotalReason = 'Approved tax detail correction verified against the receipt.';
          await retotalDialog.getByLabel('Reason').fill(retotalReason);
          await retotalButton.click();
          await page
            .getByText(`Re-totaled ${demoTransactionCount} transaction; 3 totals created.`)
            .waitFor({ timeout: 5000 });
          await page
            .getByText(`Totals version ${currentDemoAuditVersion()}`, { exact: true })
            .waitFor();
          await page.getByRole('tab', { name: /^Totals/ }).click();
          const newTaxTotal = page.getByRole('row').filter({ hasText: 'Tax' }).first();
          if (!(await newTaxTotal.innerText()).includes('$7.50'))
            throw new Error('The re-totaled Store Day did not include the approved $7.50 tax');
          if (
            !retotalCompleted ||
            retotalSubmission?.reason !== retotalReason ||
            apiCalls.filter(
              (call) =>
                call ===
                `POST /api/store-days/${demoStoreId}/${selectedSource.business_date}/retotal`
            ).length !== 1
          )
            throw new Error(
              'The approved tax correction did not create one reasoned Store Day re-total'
            );
          await newTaxTotal.scrollIntoViewIfNeeded();
          const dismissToasts = page.getByRole('button', { name: 'Dismiss' });
          while (await dismissToasts.count()) await dismissToasts.first().click();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'tax-correction-retotaled-store-day_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_ITEM_ADDITION_PREVIEW && item.route.startsWith('/transactions/')) {
          await page.getByRole('button', { name: 'Propose correction' }).click();
          await page.getByRole('menuitem', { name: 'Add item' }).click();
          await page.getByLabel('Item code').fill('SKU-RECEIPT-17');
          await page.getByLabel('Quantity', { exact: true }).fill('1');
          await page.getByLabel('Unit price').fill(selectedTransaction.amount);
          const preview = page.getByRole('region', { name: 'Item addition impact preview' });
          await preview.waitFor({ timeout: 5000 });
          const previewText = await preview.innerText();
          if (
            !previewText.includes('Transaction amount') ||
            !previewText.includes(selectedTransaction.amount) ||
            !previewText.includes('Item detail lines') ||
            !previewText.includes('0 → 1') ||
            !previewText.includes('Item gross subtotal') ||
            !previewText.includes('Review affected Store Day')
          )
            throw new Error(`Unexpected item-addition impact preview: ${previewText}`);
          await page
            .getByLabel('Evidence and rationale')
            .fill('Receipt and register journal confirm the omitted Product line.');
          if (await page.getByRole('button', { name: 'Submit for Finance review' }).isDisabled())
            throw new Error('Evidence-backed item addition stayed disabled after detail loaded');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'item-addition-impact-preview_desktop.png'),
            fullPage: true,
          });
        }
        if (
          tenderAmountCorrectionFlow &&
          correctionReviewStatus === 'Approved' &&
          correctionSubmission?.adjustment_type === 'TenderAmount' &&
          selectedTransaction
        ) {
          const line = selectedTransaction.tenders?.[0];
          if (line) line.amount = String(correctionSubmission.proposed_values.amount.toFixed(2));
        }
        if (
          process.env.UI_AUDIT_MISSING_TENDER_LIFECYCLE &&
          item.route.startsWith('/transactions/')
        ) {
          const rationale =
            'Receipt and register journal confirm a cash payment of $10.00 was accepted.';
          await page.goto(`${BASE}/cases/${demoCaseId}`, { waitUntil: 'domcontentloaded' });
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const evidenceMeter = page.getByRole('progressbar', { name: 'Evidence completeness' });
          if ((await evidenceMeter.getAttribute('aria-valuenow')) === '100')
            throw new Error('The missing-tender case was incorrectly presented as fully evidenced');
          await page
            .getByLabel('Required evidence gaps')
            .getByText(/Tender\/payment evidence/)
            .waitFor({ timeout: 5000 });
          await page
            .getByText('Selling system omitted tender rows from the sale', { exact: true })
            .waitFor({ timeout: 5000 });
          await page
            .getByText('Tender detail was delivered separately from the sale', { exact: true })
            .waitFor({ timeout: 5000 });
          await page.getByText(/do not infer a tender/i).waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'missing-tender-agent-findings_desktop.png'),
            fullPage: true,
          });
          await page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' })
            .first()
            .click();
          await page.getByText('No tender rows were received.', { exact: true }).waitFor();
          const evidenceTable = page.locator('.case-evidence-table');
          await evidenceTable
            .getByRole('row')
            .filter({ hasText: 'POS journal' })
            .getByText('Complete', { exact: true })
            .waitFor();
          const tenderEvidenceRow = evidenceTable
            .getByRole('row')
            .filter({ hasText: 'Tender/payment evidence' });
          await tenderEvidenceRow.getByText('Unavailable', { exact: true }).first().waitFor();
          await tenderEvidenceRow
            .getByText('No tender rows or independent payment record were returned for this sale.')
            .waitFor();
          if (await page.getByRole('button', { name: /request evidence/i }).count())
            throw new Error('The case still offers a manual evidence-request action');
          await page.goto(`${BASE}/transactions/${selectedTransaction.transaction_id}`, {
            waitUntil: 'domcontentloaded',
          });
          await page.getByRole('button', { name: 'Propose correction' }).click();
          await page.getByRole('menuitem', { name: 'Add tender' }).click();
          await page.getByLabel('Tender type group').selectOption('Cash');
          await page.getByLabel('Tender type').nth(1).selectOption('CASH');
          await page.getByLabel('Tender amount').fill('10.00');
          await page.getByLabel('Client tender code').selectOption('CASH');
          await page.getByLabel('Tender reference').fill('POS-RECEIPT-10');
          await page.getByLabel('Evidence and rationale').fill(rationale);
          const balancePreview = page.getByRole('region', { name: 'Tender balance preview' });
          await balancePreview.waitFor({ timeout: 5000 });
          const previewText = await balancePreview.innerText();
          if (
            !previewText.includes('Transaction total') ||
            !previewText.includes('$10.00') ||
            !previewText.includes('Existing tenders') ||
            !previewText.includes('$0.00') ||
            !previewText.includes('Balanced after proposed tender')
          )
            throw new Error(`Unexpected missing-tender balance preview: ${previewText}`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'missing-tender-balance-preview_desktop.png'),
            fullPage: true,
          });
          const submitTender = page.getByRole('button', {
            name: 'Submit for Finance review',
            exact: true,
          });
          if (await submitTender.isDisabled())
            throw new Error('Missing tender proposal stayed disabled after evidence was supplied');
          await submitTender.click();
          await page
            .getByText('Correction submitted for Finance review.')
            .waitFor({ timeout: 5000 });
          if (
            correctionSubmission?.transaction_id !== selectedTransaction?.transaction_id ||
            correctionSubmission?.adjustment_type !== 'TenderAddition' ||
            correctionSubmission?.proposed_values?.tender_type !== 'CASH' ||
            correctionSubmission?.proposed_values?.amount !== '10.00' ||
            correctionSubmission?.proposed_values?.client_tender_code !== 'CASH' ||
            correctionSubmission?.rationale !== rationale
          )
            throw new Error(
              `Unexpected missing tender proposal: ${JSON.stringify(correctionSubmission)}`
            );
          if (
            !apiCalls.includes(
              `GET /api/transactions/${selectedTransaction.transaction_id}/tender-lines`
            )
          )
            throw new Error('Missing-tender proposal did not load current tender rows');

          activeUiAuditUser = 'finance.reviewer';
          activeUiAuditRole = 'finance';
          await page.goto(`${BASE}/corrections`, { waitUntil: 'domcontentloaded' });
          const proposalRow = page
            .locator('tr')
            .filter({ hasText: process.env.UI_AUDIT_USER || 'ui-audit@example.test' })
            .first();
          await proposalRow.waitFor({ state: 'visible', timeout: 5000 });
          await proposalRow.click();
          await page.getByText(rationale, { exact: true }).waitFor({ timeout: 5000 });
          await page.getByRole('button', { name: 'Approve', exact: true }).click();
          await page.getByText('Correction approved.').waitFor({ timeout: 5000 });
          if (correctionReviewStatus !== 'Approved' || activeUiAuditUser !== 'finance.reviewer')
            throw new Error('Missing tender was not independently approved by Finance');

          await page.goto(`${BASE}/cases/${demoCaseId}`, { waitUntil: 'domcontentloaded' });
          await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
          const earlyRationale =
            'Attempted closure before transaction audit and Store Day re-total.';
          await page.getByLabel('Finance review rationale').fill(earlyRationale);
          await page.getByRole('button', { name: 'Recheck and close case' }).click();
          await page
            .getByText(
              'Re-total the affected Store Day after the correction before closing this case'
            )
            .waitFor({ timeout: 5000 });
          if ((await page.locator('.case-hero h1').innerText()).includes('Closed'))
            throw new Error(
              'Missing tender case closed before audit refresh and Store Day re-total'
            );

          await page.goto(`${BASE}/transactions/${selectedTransaction.transaction_id}`, {
            waitUntil: 'domcontentloaded',
          });
          await page.getByText('CASH', { exact: true }).waitFor({ timeout: 5000 });
          await page.getByRole('button', { name: 'Refresh audit errors' }).click();
          await page
            .getByText(
              /Audit refreshed: 0 unmatched transactions; 1 exception transaction checked; 0 new cases created/
            )
            .waitFor({ timeout: 5000 });
          if (!missingTenderAuditRefreshed || demoTransactionError !== null)
            throw new Error(
              'Approved tender addition was not followed by transaction audit refresh'
            );

          await page.goto(
            `${BASE}/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`,
            { waitUntil: 'domcontentloaded' }
          );
          await page.getByText('New data arrived after these totals were calculated.').waitFor();
          activeUiAuditUser = 'finance.tender-day-reopener';
          activeUiAuditRole = 'finance';
          await page.getByRole('button', { name: 'Reopen…', exact: true }).click();
          await page.getByRole('tab', { name: /Closure/ }).click();
          const reopenRationale =
            'Approved missing-tender correction requires current Store Day totals.';
          const reopenButton = page.getByRole('button', { name: 'Reopen', exact: true });
          if (!(await reopenButton.isDisabled()))
            throw new Error('Store Day reopen was enabled before its rationale was entered');
          await page.getByLabel('Reopen rationale').fill(reopenRationale);
          await reopenButton.click();
          await page.locator('.title-with-status').getByText('Reopened', { exact: true }).waitFor();
          if (!dayReopened || reopenSubmission?.rationale !== reopenRationale)
            throw new Error('Finance did not reopen the Store Day with the required rationale');
          await submitRetotalWithReason(
            page,
            'Approved tender correction verified against receipt.'
          );
          await page
            .getByText(`Re-totaled ${demoTransactionCount} transaction; 3 totals created.`)
            .waitFor({ timeout: 5000 });
          await page
            .getByText(`Totals version ${currentDemoAuditVersion()}`, { exact: true })
            .waitFor();
          await page.getByRole('tab', { name: /^Totals/ }).click();
          const cashTenderTotal = page.getByRole('row').filter({ hasText: 'CASH' }).first();
          if (!(await cashTenderTotal.innerText()).includes('$10.00'))
            throw new Error(
              'The re-totaled Store Day does not include the approved $10.00 Cash tender'
            );
          if (!retotalCompleted || !missingTenderAuditRefreshed)
            throw new Error('Missing tender correction did not refresh and re-total the Store Day');

          await page.goto(`${BASE}/cases/${demoCaseId}`, { waitUntil: 'domcontentloaded' });
          await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
          const financeRationale =
            'Verified the approved tender, passing audit, and fresh Store Day totals.';
          await page.getByLabel('Finance review rationale').fill(financeRationale);
          await page.getByRole('button', { name: 'Recheck and close case' }).click();
          await page
            .getByText('Corrected details reviewed; case closed.')
            .waitFor({ timeout: 5000 });
          if (
            !(await page.locator('.case-hero h1').innerText()).includes('Closed') ||
            correctedDetailReviewSubmission?.rationale !== financeRationale ||
            !retotalCompleted ||
            !missingTenderAuditRefreshed
          )
            throw new Error('Finance did not close the fully revalidated missing tender case');
          if (!(await page.locator('.case-hero').innerText()).includes('Investigation: Resolved'))
            throw new Error('The case kept a stale investigation status after Finance closed it');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'missing-tender-lifecycle_closed-case_desktop.png'),
            fullPage: true,
          });
          await page
            .getByText('Remaining gaps reflect source records on file at closure.', { exact: true })
            .waitFor({ timeout: 5000 });
          await page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' })
            .first()
            .click();
          const closedTenderEvidence = page
            .locator('.case-evidence-table')
            .getByRole('row')
            .filter({ hasText: 'Tender/payment evidence' });
          await closedTenderEvidence
            .getByRole('cell')
            .nth(1)
            .getByText('Unavailable', { exact: true })
            .waitFor();
          await closedTenderEvidence
            .getByText(
              'Tender issue resolved by the approved correction and audit recheck; original source evidence remains unavailable.',
              { exact: true }
            )
            .waitFor();
          if (
            selectedTransaction?.source_record_id &&
            (await page
              .getByRole('link', {
                name: `Propose correction for ${selectedTransaction.source_record_id}`,
              })
              .count())
          )
            throw new Error('The closed case still offers a transaction correction action');
          if (
            (await closedTenderEvidence.innerText()).includes(
              'Await the matching payment record from source synchronization'
            )
          )
            throw new Error(
              'The closed tender finding still asks the auditor to wait for payment data'
            );
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'missing-tender-lifecycle_closed-case-evidence_desktop.png'
            ),
            fullPage: true,
          });
        }
        if (
          (process.env.UI_AUDIT_PRODUCT_CORRECTION_FLOW ||
            process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) &&
          item.route.startsWith('/cases/')
        ) {
          if (!selectedTransaction?.lines?.[0])
            throw new Error('The Product correction scenario has no transaction line');
          if (process.env.UI_AUDIT_RECEIPT_PRODUCT_VERIFIED === '1') {
            await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
            const receiptFinding = page
              .getByRole('region', { name: 'Investigation findings' })
              .getByRole('listitem')
              .filter({ hasText: 'Receipt identifies SKU-REPLACEMENT-17 as the sold Product' });
            await receiptFinding.getByText(/^Supported finding$/i).waitFor();
            await receiptFinding.getByText('POS-RECEIPT-LINE-17', { exact: false }).waitFor();
            await page
              .locator('.case-tabs button')
              .filter({ hasText: 'Records & evidence' })
              .first()
              .click();
            const receiptEvidenceRow = page
              .locator('.case-evidence-table tbody tr')
              .filter({ hasText: 'Receipt line detail' });
            await receiptEvidenceRow.getByText('Complete', { exact: true }).waitFor();
            await receiptEvidenceRow.getByText('POS-RECEIPT-LINE-17', { exact: false }).waitFor();
            await receiptEvidenceRow.locator('a[href^="/transactions/"]').waitFor();
            if ((await receiptEvidenceRow.innerText()).includes('no transaction link'))
              throw new Error(
                'Receipt evidence appears complete but is not linked to its transaction'
              );
          }
          await page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' })
            .first()
            .click();
          const sourceRecordId = selectedTransaction.source_record_id || demoTransactionId;
          await page
            .getByRole('link', { name: `Propose Product correction for ${sourceRecordId}` })
            .click();
          await page.getByRole('heading', { name: 'New correction' }).waitFor();
          const lineNo = String(selectedTransaction.lines[0].line_no);
          await page.getByLabel('Product line to correct').selectOption(lineNo);
          const replacement = page.getByRole('combobox', { name: 'Replacement Product' });
          await replacement.fill('SKU-REPLACEMENT-17');
          await page
            .getByRole('option', { name: 'SKU-REPLACEMENT-17 · Confirmed Product' })
            .click();
          const correctionImpact = page.getByRole('region', {
            name: 'Correction impact preview',
          });
          const itemImpact = correctionImpact
            .getByRole('row')
            .filter({ hasText: `Line ${lineNo} Product code` });
          const itemImpactText = await itemImpact.innerText();
          if (
            !itemImpactText.includes(selectedTransaction.lines[0].item_code) ||
            !itemImpactText.includes('SKU-REPLACEMENT-17')
          )
            throw new Error('The Product correction preview omitted the before or after code');
          await correctionImpact
            .getByRole('row', { name: /Transaction amount/ })
            .getByText(/unchanged/)
            .waitFor();
          const affectedStoreDayLink = correctionImpact.getByRole('link', {
            name: 'Review affected Store Day',
          });
          await affectedStoreDayLink.waitFor();
          if (
            (await affectedStoreDayLink.getAttribute('href')) !==
            `/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`
          )
            throw new Error('The Product correction preview linked the wrong Store Day');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'product-correction-impact-preview_desktop.png'),
            fullPage: true,
          });
          const rationale =
            'Receipt evidence confirms SKU-REPLACEMENT-17 is the intended active Product.';
          await page.getByLabel('Evidence and rationale').fill(rationale);
          await page.getByRole('button', { name: 'Submit for Finance review' }).click();
          await page
            .getByText('Correction submitted for Finance review.')
            .waitFor({ timeout: 5000 });
          await page.waitForURL(`**/cases/${demoCaseId}`, { timeout: 5000 });
          if (
            correctionSubmission?.transaction_id !== selectedTransaction.transaction_id ||
            correctionSubmission?.adjustment_type !== 'Item' ||
            correctionSubmission?.proposed_values?.item !== 'SKU-REPLACEMENT-17' ||
            correctionSubmission?.proposed_values?.line_no !== Number(lineNo) ||
            correctionSubmission?.rationale !== rationale
          )
            throw new Error(
              `Unexpected Product correction proposal: ${JSON.stringify(correctionSubmission)}`
            );
          if (process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) {
            activeUiAuditUser = 'finance.reviewer';
            activeUiAuditRole = 'finance';
            await page.goto(`${BASE}/corrections`, { waitUntil: 'domcontentloaded' });
            const queueRow = page.locator('tr').filter({ hasText: 'auditor.one' }).first();
            await queueRow.waitFor({ state: 'visible', timeout: 5000 });
            await queueRow.click();
            await page.getByText(rationale, { exact: true }).waitFor({ timeout: 5000 });
            await page.getByRole('button', { name: 'Approve', exact: true }).click();
            await page.getByText('Correction approved.').waitFor({ timeout: 5000 });
            await page
              .getByText('Re-audit the affected transaction and re-total its Store Day.')
              .waitFor({ timeout: 5000 });
            await page
              .getByText('Review any linked cases against the updated evidence.')
              .waitFor({ timeout: 5000 });
            if (correctionReviewStatus !== 'Approved' || activeUiAuditUser !== 'finance.reviewer')
              throw new Error('Product correction was not independently approved by Finance');
            await page.goto(`${BASE}${item.route}`, { waitUntil: 'domcontentloaded' });
          }
        }
        if (
          (process.env.UI_AUDIT_PRODUCT_SETUP_FLOW ||
            process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
          item.route.startsWith('/cases/')
        ) {
          if (process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) {
            // Finance checks the close gate; an authorized user previews/applies the ERP sync;
            // Finance returns for the final close review.
            activeUiAuditUser = 'finance.reviewer';
            activeUiAuditRole = 'finance';
            await page.goto(`${BASE}${item.route}`, { waitUntil: 'domcontentloaded' });
            await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
            const earlyRationale = 'Attempted closure before Product setup and Store Day re-total.';
            await page.getByLabel('Finance review rationale').fill(earlyRationale);
            await page.getByRole('button', { name: 'Recheck and close case' }).click();
            await page
              .getByText(
                'Re-total the affected Store Day after the Product or POS correction before closing this case'
              )
              .waitFor({ timeout: 5000 });
            if ((await page.locator('.case-hero h1').innerText()).includes('Closed'))
              throw new Error(
                'The missing Product case closed before setup and Store Day re-total'
              );
            if ((await page.getByLabel('Finance review rationale').inputValue()) !== earlyRationale)
              throw new Error('The blocked Product setup review discarded Finance rationale');
            activeUiAuditUser = 'foundation.manager';
            activeUiAuditRole = 'finance';
            await page.goto(`${BASE}${item.route}`, { waitUntil: 'domcontentloaded' });
          }
          const reportedCode = selectedTransaction?.lines?.[0]?.item_code;
          if (!reportedCode)
            throw new Error('The Product setup scenario has no reported POS Product code');
          await page.getByRole('link', { name: 'Open Product batch upload', exact: true }).click();
          await page.waitForURL(
            (url) =>
              url.pathname === '/foundation' &&
              url.searchParams.get('view') === 'upload' &&
              url.searchParams.get('foundation_tab') === 'products'
          );
          await page.getByRole('link', { name: 'Return to case' }).waitFor();
          await page
            .getByText(
              'Upload an ERP source snapshot. Review every change before applying the batch.'
            )
            .waitFor();
          const productName = 'Approved setup for missing Product';
          const productEffectiveFrom = selectedSource?.business_date;
          if (!productEffectiveFrom)
            throw new Error('Product setup has no linked transaction business date');
          const productCsv =
            'category,code,name,active,attr_effective_from\r\n' +
            `Product,${reportedCode},${productName},true,${productEffectiveFrom}\r\n`;
          await page.locator('input[type="file"]').setInputFiles({
            name: 'approved-product-sync.csv',
            mimeType: 'text/csv',
            buffer: Buffer.from(productCsv),
          });
          await page.getByRole('button', { name: 'Apply ERP batch' }).waitFor({ timeout: 5000 });
          await page
            .getByRole('cell', { name: reportedCode, exact: true })
            .waitFor({ timeout: 5000 });
          await page
            .getByRole('cell', { name: productName, exact: true })
            .waitFor({ timeout: 5000 });
          await page.getByRole('button', { name: 'Apply ERP batch' }).click();
          await page
            .getByText(/Sync batch applied: 1 created, 0 updated, 0 unchanged/)
            .waitFor({ timeout: 5000 });
          await page
            .getByRole('cell', { name: 'approved-product-sync.csv', exact: true })
            .last()
            .waitFor({ timeout: 5000 });
          await page
            .getByRole('region', { name: 'Table results' })
            .getByText('Succeeded', { exact: true })
            .waitFor({ timeout: 5000 });
          const batchHistoryViewport = await page
            .locator('.foundation-import-history .data-table-scroll')
            .evaluate((element) => ({
              clientWidth: element.clientWidth,
              scrollWidth: element.scrollWidth,
            }));
          if (batchHistoryViewport.scrollWidth > batchHistoryViewport.clientWidth + 1)
            throw new Error('ERP sync batch history still requires horizontal scrolling');
          if (
            !productBatchPreviewRequest?.categories?.includes('Product') ||
            productBatchSubmission?.categories?.join(',') !==
              productBatchPreviewRequest.categories.join(',') ||
            productBatchSubmission?.csv_text !== productCsv ||
            productDirectWriteAttempt
          )
            throw new Error('Product setup did not use the reviewed ERP batch upload path');
          if (process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) {
            await page
              .getByRole('button', {
                name: 'Open ERP sync batch approved-product-sync.csv',
              })
              .click();
            await page
              .getByRole('heading', {
                name: 'Import process · approved-product-sync.csv',
              })
              .waitFor();
            await page.getByText('approved-product-sync.csv · Product', { exact: true }).waitFor();
            await page
              .getByText('No row-level validation issues were recorded for this process.')
              .waitFor();
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'product-erp-batch-process-detail_desktop.png'),
              fullPage: true,
            });
            await page.getByRole('button', { name: 'Close process' }).click();
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'product-erp-batch-applied_desktop.png'),
              fullPage: true,
            });
            await page.getByRole('link', { name: 'Return to case' }).click();
            await page.waitForURL(`**/cases/${demoCaseId}`, { timeout: 5000 });
            await page.getByRole('button', { name: /Records & evidence/ }).click();
            await page
              .getByRole('link', {
                name: `Open source transaction ${selectedTransaction.source_record_id}`,
              })
              .click();
            await page.waitForURL(
              (url) => url.pathname === `/transactions/${selectedTransaction.transaction_id}`,
              { timeout: 5000 }
            );
            await page.getByRole('button', { name: 'Refresh audit errors' }).click();
            await page
              .getByText(
                /Audit refreshed: 0 unmatched transactions; 1 exception transaction checked; 0 new cases created\./
              )
              .waitFor({ timeout: 5000 });
            await page.getByText(reportedCode, { exact: true }).waitFor({ timeout: 5000 });
            if (!productAuditRefreshed || demoTransactionError !== null)
              throw new Error('Product setup was not followed by transaction audit refresh');
            await page
              .getByRole('link', { name: `Store ${demoStoreId} · ${selectedSource.business_date}` })
              .click();
            await page.waitForURL(`**/store-days/${demoStoreId}/${selectedSource.business_date}`, {
              timeout: 5000,
            });
            await page.getByText('New data arrived after these totals were calculated.').waitFor();
            activeUiAuditUser = 'finance.reopen-user';
            activeUiAuditRole = 'finance';
            await page.getByRole('button', { name: 'Reopen…', exact: true }).click();
            await page.getByRole('tab', { name: /Closure/ }).click();
            const reopenRationale = 'ERP Product sync requires current Store Day totals.';
            const reopenButton = page.getByRole('button', { name: 'Reopen', exact: true });
            if (!(await reopenButton.isDisabled()))
              throw new Error('Store Day reopen was enabled before its rationale was entered');
            await page.getByLabel('Reopen rationale').fill(reopenRationale);
            await reopenButton.click();
            await page
              .locator('.title-with-status')
              .getByText('Reopened', { exact: true })
              .waitFor();
            if (reopenSubmission?.rationale !== reopenRationale || !dayReopened || closureApproved)
              throw new Error(
                `Unexpected Product lifecycle reopen: ${JSON.stringify(reopenSubmission)}`
              );
            await submitRetotalWithReason(
              page,
              'ERP Product sync applied with sale-date validity; recalculate audited totals.'
            );
            const expectedRetotalToast = `Re-totaled ${demoTransactionCount} ${demoTransactionCount === 1 ? 'transaction' : 'transactions'}; 3 totals created.`;
            await page.getByText(expectedRetotalToast).waitFor({ timeout: 5000 });
            await page
              .getByText(`Totals version ${currentDemoAuditVersion()}`, { exact: true })
              .waitFor();
            if (
              apiCalls.filter(
                (call) =>
                  call ===
                  `POST /api/store-days/${demoStoreId}/${selectedSource.business_date}/retotal`
              ).length !== 1 ||
              !retotalCompleted
            ) {
              throw new Error('Product setup was not followed by one Store Day re-total');
            }
            if (!productAuditRefreshed)
              throw new Error('Product setup was not followed by transaction audit refresh');
            activeUiAuditUser = 'finance.reviewer';
            activeUiAuditRole = 'finance';
            await page.goto(`${BASE}/cases/${demoCaseId}`, { waitUntil: 'domcontentloaded' });
            await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
          }
          if (process.env.UI_AUDIT_PRODUCT_SETUP_RETURN) {
            await page.getByRole('link', { name: 'Return to case overview' }).click();
            await page.waitForURL(`**/cases/${demoCaseId}`, { timeout: 5000 });
            await page.getByRole('heading', { name: 'Resolve the Product check' }).waitFor();
          }
        }
        if (
          (process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW ||
            process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW_FAIL ||
            process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE ||
            process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE) &&
          item.route.startsWith('/cases/')
        ) {
          const fullProductLifecycle = Boolean(process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE);
          const productSetupLifecycle = Boolean(process.env.UI_AUDIT_PRODUCT_SETUP_LIFECYCLE);
          const productLifecycle = fullProductLifecycle || productSetupLifecycle;
          const rationale = 'Verified the corrected Product and fresh Store Day totals.';
          if (fullProductLifecycle) {
            const earlyRationale = 'Attempted closure before the Store Day re-total.';
            await page.getByLabel('Finance review rationale').fill(earlyRationale);
            await page.getByRole('button', { name: 'Recheck and close case' }).click();
            await page
              .getByText(
                'Re-total the affected Store Day after the Product or POS correction before closing this case'
              )
              .waitFor({ timeout: 5000 });
            if ((await page.locator('.case-hero h1').innerText()).includes('Closed'))
              throw new Error('The Product case closed before its Store Day was re-totaled');
            if ((await page.getByLabel('Finance review rationale').inputValue()) !== earlyRationale)
              throw new Error('The blocked Finance review discarded its rationale');

            await page.goto(`${BASE}/transactions/${selectedTransaction.transaction_id}`, {
              waitUntil: 'domcontentloaded',
            });
            await page.getByRole('button', { name: 'Refresh audit errors' }).click();
            await page
              .getByText(
                /Audit refreshed: 0 unmatched transactions; 1 exception transaction checked; 0 new cases created/
              )
              .waitFor({ timeout: 5000 });
            await page.getByText('SKU-REPLACEMENT-17', { exact: true }).waitFor({ timeout: 5000 });
            await page.getByLabel('Transaction status: Matched').waitFor({ timeout: 5000 });
            if (!productAuditRefreshed || demoTransactionError !== null)
              throw new Error(
                'The approved Product correction was not revalidated by audit refresh'
              );

            await page.goto(
              `${BASE}/store-days/${encodeURIComponent(demoStoreId)}/${selectedSource.business_date}`,
              { waitUntil: 'domcontentloaded' }
            );
            await page.getByText('New data arrived after these totals were calculated.').waitFor();
            activeUiAuditUser = 'finance.reopen-user';
            activeUiAuditRole = 'finance';
            await page.getByRole('button', { name: 'Reopen…', exact: true }).click();
            await page.getByRole('tab', { name: /Closure/ }).click();
            const reopenRationale =
              'Approved Product line correction requires current Store Day totals.';
            const reopenButton = page.getByRole('button', { name: 'Reopen', exact: true });
            if (!(await reopenButton.isDisabled()))
              throw new Error('Store Day reopen was enabled before its rationale was entered');
            await page.getByLabel('Reopen rationale').fill(reopenRationale);
            await reopenButton.click();
            await page
              .locator('.title-with-status')
              .getByText('Reopened', { exact: true })
              .waitFor();
            if (reopenSubmission?.rationale !== reopenRationale || !dayReopened || closureApproved)
              throw new Error(
                `Unexpected Product lifecycle reopen: ${JSON.stringify(reopenSubmission)}`
              );
            await submitRetotalWithReason(
              page,
              'Approved Product line correction verified against receipt evidence.'
            );
            await page
              .getByText(`Re-totaled ${demoTransactionCount} transaction; 3 totals created.`)
              .waitFor({ timeout: 5000 });
            await page
              .getByText(`Totals version ${currentDemoAuditVersion()}`, { exact: true })
              .waitFor({ timeout: 5000 });
            if (!retotalCompleted || !productAuditRefreshed)
              throw new Error('The approved Product correction was not re-audited and re-totaled');

            await page.goto(`${BASE}/cases/${demoCaseId}`, { waitUntil: 'domcontentloaded' });
            await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
          }
          const rationaleField = page.getByLabel('Finance review rationale');
          const recheck = page.getByRole('button', { name: 'Recheck and close case' });
          await page.getByRole('heading', { name: 'Recheck linked transactions' }).waitFor();
          if (!(await recheck.isDisabled()))
            throw new Error('Finance recheck was enabled before a rationale was entered');
          await rationaleField.fill(rationale);
          await recheck.click();
          if (process.env.UI_AUDIT_CORRECTED_DETAIL_REVIEW_FAIL) {
            await page.getByText('The audit error remains').waitFor({ timeout: 5000 });
            if ((await rationaleField.inputValue()) !== rationale)
              throw new Error('The failed recheck discarded Finance rationale');
            if (!(await page.locator('.case-hero h1').innerText()).includes('Open'))
              throw new Error('A failing recheck closed the Product case');
          } else {
            await page
              .getByText('Corrected details reviewed; case closed.')
              .waitFor({ timeout: 5000 });
            if (!(await page.locator('.case-hero h1').innerText()).includes('Closed'))
              throw new Error('Successful recheck did not close the Product case');
            if (productLifecycle && !correctedDetailReviewSubmission?.rationale) {
              throw new Error('The closed case did not retain its Finance recheck rationale');
            }
            if (productLifecycle) {
              if (process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) {
                // Finance review writes new evidence after the case's first load; refresh the case
                // before checking the evidence panel so the browser verifies the persisted response.
                await page.reload();
                await page.locator('.case-hero h1').waitFor({ state: 'visible' });
              }
              await page
                .locator('.case-tabs button')
                .filter({ hasText: 'Records & evidence' })
                .first()
                .click();
              const evidenceTable = page.locator('.case-evidence-table');
              const investigationEvidence = evidenceTable
                .locator('tbody tr')
                .filter({ hasText: 'Product table lookup' });
              const recheckEvidence = evidenceTable
                .locator('tbody tr')
                .filter({ hasText: 'Corrected detail recheck' });
              await investigationEvidence.waitFor({ state: 'visible' });
              await recheckEvidence.waitFor({ state: 'visible' });
              await investigationEvidence.getByText('Complete', { exact: true }).waitFor();
              await recheckEvidence.getByText('Complete', { exact: true }).waitFor();
              const recheckOutcome = page.getByRole('region', {
                name: 'Corrected detail recheck outcome',
              });
              await recheckOutcome
                .getByText(
                  `${demoTransactionCount} linked transaction${demoTransactionCount === 1 ? '' : 's'} passed Product validation.`,
                  { exact: true }
                )
                .waitFor();
              const expectedProduct =
                correctionSubmission?.proposed_values?.item ||
                selectedTransaction?.lines?.[0]?.item_code;
              if (expectedProduct && !(await recheckOutcome.innerText()).includes(expectedProduct))
                throw new Error('The closure recheck evidence omitted the checked Product code');
              await evidenceTable.screenshot({
                path: path.join(OUTPUT, 'screens', 'case-closure-recheck-evidence-desktop.png'),
              });
              if (fullProductLifecycle) {
                const sourceRow = page
                  .getByRole('row')
                  .filter({ hasText: selectedTransaction?.transaction_id });
                await sourceRow.getByText('Matched', { exact: true }).waitFor();
                if (await sourceRow.getByText('Exception', { exact: true }).count()) {
                  throw new Error(
                    'The resolved Product case still displayed a stale Exception status'
                  );
                }
              }
            }
            if (
              correctedDetailReviewSubmission?.rationale !== rationale ||
              (productLifecycle &&
                correctedDetailReviewAttempts.length !==
                  (fullProductLifecycle || productSetupLifecycle ? 2 : 1)) ||
              apiCalls.filter(
                (call) => call === `POST /api/cases/${demoCaseId}/review-corrected-detail`
              ).length !== (fullProductLifecycle || productSetupLifecycle ? 2 : 1) ||
              (productLifecycle &&
                (!productAuditRefreshed ||
                  !retotalCompleted ||
                  !apiCalls.some((call) => call.startsWith('POST /api/reconcile/refresh-errors')) ||
                  !apiCalls.includes(
                    `POST /api/store-days/${demoStoreId}/${selectedSource.business_date}/retotal`
                  )))
            )
              throw new Error(
                `Unexpected corrected-detail review: ${JSON.stringify({ body: correctedDetailReviewSubmission, attempts: correctedDetailReviewAttempts, calls: apiCalls.filter((call) => call.includes('/review-corrected-detail')) })}`
              );
            if (process.env.UI_AUDIT_FULL_PRODUCT_LIFECYCLE) await page.waitForTimeout(4600);
          }
        }
        if (
          process.env.UI_AUDIT_CORRECTION_REVIEW ||
          process.env.UI_AUDIT_PRODUCT_CORRECTION_REVIEW ||
          process.env.UI_AUDIT_OPEN_CORRECTION_REVIEW
        ) {
          const isProductCorrection = Boolean(process.env.UI_AUDIT_PRODUCT_CORRECTION_REVIEW);
          const productLineNo = String(selectedTransaction?.lines?.[0]?.line_no || 1);
          const correctionEffect = isProductCorrection
            ? `Product line ${productLineNo} code becomes SKU-REPLACEMENT-17`
            : 'Item details';
          const rationale = isProductCorrection
            ? 'Receipt evidence confirms the intended Product code.'
            : 'Verified against the original register journal.';
          const proposer = isProductCorrection ? 'auditor.one' : 'auditor@example.test';
          const queueRow = page.locator('tr').filter({ hasText: proposer }).first();
          await queueRow.waitFor({ state: 'visible' });
          if (await page.getByRole('button', { name: 'Approve', exact: true }).count())
            throw new Error('Correction review controls appeared before a proposal was expanded');
          await queueRow.click();
          await page.getByText(rationale, { exact: true }).waitFor();
          if (isProductCorrection) {
            await page.getByText(correctionEffect, { exact: true }).waitFor();
          }
          await page
            .getByRole('link', { name: 'Open transaction', exact: true })
            .waitFor({ timeout: 5000 });
          const approve = page.getByRole('button', { name: 'Approve', exact: true });
          if (!(await approve.isEnabled()))
            throw new Error('An independent Finance reviewer could not approve the correction');
          if (process.env.UI_AUDIT_OPEN_CORRECTION_REVIEW !== '1') {
            await approve.click();
            await page.getByText('Correction approved.').waitFor({ timeout: 5000 });
            await page
              .getByText('Approved', { selector: '.badge' })
              .last()
              .waitFor({ timeout: 5000 });
            await page.locator('small').filter({ hasText: activeUiAuditUser }).last().waitFor();
          }
          if (correctionReviewStatus === 'Approved') {
            await page
              .getByText(/Re-audit the affected transaction and re-total its Store Day/)
              .waitFor();
          }
        }
        if (
          process.env.UI_AUDIT_SIGNOFF &&
          new URL(page.url()).pathname.startsWith('/store-days/')
        ) {
          // Audited is derived: there is no sign-off control to use.
          await page.getByRole('tab', { name: /Totals/ }).click();
          for (const totalName of ['Net Sales', 'Card', 'Cash'])
            await page.getByText(totalName, { exact: true }).waitFor({ timeout: 5000 });
          await page.getByText('Sales audit complete', { exact: true }).waitFor();
          if (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
            throw new Error('A removed sign-off control is still offered');
        }
        if (
          process.env.UI_AUDIT_VERIFY_SIGNOFF_CLOSE_BOUNDARY &&
          (item.route.startsWith('/store-days/') || routePathOverride?.startsWith('/store-days/'))
        ) {
          await page.getByRole('tab', { name: /Closure/ }).click();
          await page.getByText('Awaiting source close event', { exact: true }).waitFor();
          await page.getByText('Operational close is not ready.', { exact: true }).waitFor();
          await page
            .getByText('Source boundary: Awaiting source close event', { exact: true })
            .waitFor();
          if (
            await page
              .getByRole('button', { name: 'Request operational close', exact: true })
              .count()
          )
            throw new Error('Operational close request appeared before the source boundary');
          if (
            await page
              .getByRole('button', { name: 'Approve operational close', exact: true })
              .count()
          )
            throw new Error('Finance approval appeared before the source boundary');
          if (
            await page
              .getByRole('button', { name: 'Approve operational close', exact: true })
              .count()
          )
            throw new Error('Finance approval appeared before an operational close request');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'signed-audit-close-boundary-pending_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_CLOSURE_ROLE) {
          await page.getByRole('tab', { name: /Closure/ }).click();
          const requestButton = page.getByRole('button', {
            name: 'Request operational close',
            exact: true,
          });
          const role = process.env.UI_AUDIT_ROLE || 'admin';
          const canRequestClose = ['analyst', 'finance', 'it', 'admin'].includes(role);
          if (canRequestClose) {
            await page.getByLabel('Evidence basis').waitFor();
            if (!(await requestButton.isDisabled()))
              throw new Error('Operational close request enabled without its evidence basis');
            if (
              (role === 'finance' || role === 'it') &&
              (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
            )
              throw new Error('Finance or IT received the auditor sign-off control');
          } else {
            await page
              .getByText(/Sales Auditors, Finance or IT can request operational close/)
              .waitFor();
            if (await page.getByLabel('Evidence basis').count())
              throw new Error('A non-Finance/IT role received the close request evidence field');
            if (await requestButton.count())
              throw new Error(
                'A non-Finance/IT role received the operational close request button'
              );
          }
        }
        if (process.env.UI_AUDIT_CLOSURE_REQUEST) {
          const openCaseSummary = page.getByText(/\d+ open of \d+/, { exact: true }).first();
          closureOpenCaseSummary = await openCaseSummary.textContent();
          if (!closureOpenCaseSummary)
            throw new Error('The Store Day open-case count was unavailable before close request');
          if (
            process.env.UI_AUDIT_VERIFY_AUDIT_SIGNOFF_SEPARATION &&
            (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
          )
            throw new Error('Audit sign-off appeared while the Store Day still had an open case');
          await page
            .getByRole('button', { name: 'Request operational close…', exact: true })
            .click();
          const evidenceBasis = page.getByLabel('Evidence basis');
          const requestButton = page.getByRole('button', {
            name: 'Request operational close',
            exact: true,
          });
          await evidenceBasis.fill('POS day close received and current totals reviewed.');
          if (await requestButton.isDisabled())
            throw new Error('Operational close request stayed disabled after evidence was entered');
          await requestButton.click();
          await page.getByText('Store Day is now Pending.').waitFor({ timeout: 5000 });
          await page.getByRole('heading', { name: 'Closure requests (1)' }).waitFor();
          await page.getByText('Awaiting approval', { exact: true }).waitFor();
          await page
            .getByText('POS day close received and current totals reviewed.', { exact: true })
            .waitFor();
          if (
            closureRequestSubmission?.evidence_basis !==
            'POS day close received and current totals reviewed.'
          )
            throw new Error(
              `Unexpected closure request: ${JSON.stringify(closureRequestSubmission)}`
            );
          if (
            process.env.UI_AUDIT_VERIFY_AUDIT_SIGNOFF_SEPARATION &&
            (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
          )
            throw new Error('Requesting operational close exposed audit sign-off for an open case');
          if (process.env.UI_AUDIT_CLOSURE_APPROVAL) {
            activeUiAuditUser = 'finance.second-reviewer';
            activeUiAuditRole = 'finance';
            await page.reload({ waitUntil: 'domcontentloaded' });
            await page
              .getByRole('button', { name: 'Approve operational close', exact: true })
              .waitFor({ timeout: 5000 });
          }
        }
        if (process.env.UI_AUDIT_CLOSURE_APPROVAL) {
          const approve = page.getByRole('button', {
            name: 'Approve operational close',
            exact: true,
          });
          await approve.waitFor();
          if (!(await approve.isEnabled()))
            throw new Error('A different Finance approver could not approve the pending close');
          await approve.click();
          await page.getByRole('button', { name: 'Reopen…', exact: true }).waitFor();
          await page.getByRole('tab', { name: /Closure/ }).click();
          await page.getByRole('heading', { name: 'Closure requests (1)' }).waitFor();
          const approvedRequest = page.locator('.case-note').filter({
            hasText: 'POS day close received and current totals reviewed.',
          });
          await approvedRequest.getByText('Approved', { exact: true }).waitFor();
          await page.getByText('Operationally closed', { exact: true }).waitFor();
          if (
            validSaleLifecycleFlow &&
            (await page.getByText('Store Day is operationally closed.', { exact: true }).count())
          )
            throw new Error('The close confirmation toast duplicated the visible closed status');
          if (!(await page.getByText(closureOpenCaseSummary, { exact: true }).count()))
            throw new Error(
              `Operational close changed the Store Day case count from ${closureOpenCaseSummary}`
            );
          if (validSaleLifecycleFlow) {
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'sa-001-valid-sale-store-day-closed_desktop.png'),
              fullPage: true,
            });
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_AUTOMATIC_CLOSE &&
          (item.route.startsWith('/store-days/') || routePathOverride?.startsWith('/store-days/'))
        ) {
          const netSalesTotal = page.getByRole('row').filter({ hasText: 'Net Sales' }).first();
          await netSalesTotal.getByText('$20.00', { exact: true }).first().waitFor();
          const sourceControlsRow = page.getByRole('row').filter({ hasText: 'Source controls' });
          await sourceControlsRow.getByText('Complete', { exact: true }).waitFor();
          await page.getByText('Sales audit complete', { exact: true }).waitFor();
          await page.getByRole('tab', { name: /Closure/ }).click();
          await page.getByRole('heading', { name: 'Closure requests (1)' }).waitFor();
          const agentRequest = page.locator('.case-note').filter({
            hasText: 'Automatic operational close: POS Day Close event received',
          });
          await agentRequest.getByText('Approved', { exact: true }).waitFor();
          await agentRequest.getByText('Store Day Agent', { exact: false }).waitFor();
          await agentRequest.getByText('totals version 1 current', { exact: false }).waitFor();
          await agentRequest.scrollIntoViewIfNeeded();
          await agentRequest.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'store-day-agent-approved-close-request_desktop.png'
            ),
          });
          await page.getByText('Operationally closed', { exact: true }).waitFor();
          if (
            await page
              .getByRole('button', { name: 'Approve operational close', exact: true })
              .count()
          )
            throw new Error('The autonomous close remained pending human approval');
          if (await page.getByRole('button', { name: 'Sign off audit', exact: true }).count())
            throw new Error('The Store Day Agent exposed auditor sign-off');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-agent-close-evidence_desktop.png'),
            fullPage: true,
          });
          automatedCloseFlowExercised = true;
        }
        if (process.env.UI_AUDIT_REOPEN_FLOW && item.route.startsWith('/store-days/')) {
          if (process.env.UI_AUDIT_ROLE !== 'finance')
            throw new Error('The Store Day reopen flow must run as Finance');
          activeUiAuditUser = 'finance.reopen-user';
          await page.getByRole('button', { name: 'Reopen…', exact: true }).click();
          await page.getByRole('tab', { name: /Closure/ }).click();
          const rationale = 'Late POS correction requires Store Day re-total.';
          const field = page.getByLabel('Reopen rationale');
          const reopen = page.getByRole('button', { name: 'Reopen', exact: true });
          if (!(await reopen.isDisabled()))
            throw new Error('Store Day reopen was enabled before its rationale was entered');
          await field.fill(rationale);
          await reopen.click();
          await page.locator('.title-with-status').getByText('Reopened', { exact: true }).waitFor();
          if (reopenSubmission?.rationale !== rationale || !dayReopened || closureApproved)
            throw new Error(`Unexpected Store Day reopen: ${JSON.stringify(reopenSubmission)}`);
          await page.getByRole('heading', { name: 'Reopen history (1)' }).waitFor();
          const history = page.getByRole('row').filter({ hasText: rationale });
          await history.getByText('finance.reopen-user', { exact: true }).waitFor();
          await history.getByText('finance.second-reviewer', { exact: false }).waitFor();
          await history.getByText(`v${currentDemoAuditVersion()}`, { exact: true }).waitFor();
          const approvedRequest = page.locator('.case-note').filter({
            hasText: 'POS day close received and current totals reviewed.',
          });
          await approvedRequest.getByText('Approved', { exact: true }).waitFor();
          await page.getByRole('button', { name: 'Re-total', exact: true }).waitFor();
          await history.scrollIntoViewIfNeeded();
          await history.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-reopen-history-row_desktop.png'),
          });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-day-reopened-history_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_FAIL_EXPORT) {
          await page.getByRole('button', { name: 'Export CSV', exact: true }).click();
          await page
            .getByText(
              Number(process.env.UI_AUDIT_FAIL_EXPORT) === 413
                ? 'The export exceeds the case limit. Narrow the filters and try again.'
                : 'Could not download the Action Center CSV. Try again.'
            )
            .waitFor();
        }
        if (process.env.UI_AUDIT_BULK && item.route === '/actions') {
          if (reassignmentFlow) {
            const ownedCase = page.getByRole('row').filter({ hasText: bulkCaseNumber });
            await ownedCase.getByText('alice@example.test', { exact: true }).waitFor();
          }
          await page.getByLabel(`Select ${bulkCaseNumber}`).check();
          if (process.env.UI_AUDIT_ROLE === 'analyst') {
            await page.getByRole('button', { name: 'Assign to teammate' }).waitFor();
            const investigate = page.getByRole('button', { name: 'Investigate', exact: true });
            if (!(await investigate.isVisible()) || !(await investigate.isEnabled()))
              throw new Error('Sales Auditor could not use the bulk investigation action');
            if (process.env.UI_AUDIT_MANAGER_LOOKUP) {
              await page.getByRole('button', { name: 'Assign to teammate' }).click();
              const assignmentDialog = page.getByRole('dialog', {
                name: 'Assign cases to a teammate',
              });
              const assigneeSelect = assignmentDialog.locator('select');
              await page.waitForFunction(() =>
                [...document.querySelectorAll('select option')].some((option) =>
                  option.textContent.includes('Alice Auditor')
                )
              );
              await page.getByLabel('Search verified Sales Auditors').fill('mar');
              await page.getByText('Loading verified Sales Auditors…').waitFor();
              if (
                await assigneeSelect
                  .locator('option')
                  .filter({ hasText: /Alice Auditor/ })
                  .count()
              )
                throw new Error('Stale assignee remained selectable during search');
              await page.waitForFunction(() =>
                [...document.querySelectorAll('select option')].some((option) =>
                  option.textContent.includes('Marcus Auditor')
                )
              );
              await page.getByLabel('Search verified Sales Auditors').fill('fail');
              await page.getByText('Could not load verified Sales Auditors.').waitFor();
              if (
                await assigneeSelect
                  .locator('option')
                  .filter({ hasText: /Marcus Auditor/ })
                  .count()
              )
                throw new Error('Stale assignee remained selectable after lookup failure');
              await page.getByLabel('Search verified Sales Auditors').fill('mar');
              await page.waitForFunction(() =>
                [...document.querySelectorAll('select option')].some((option) =>
                  option.textContent.includes('Marcus Auditor')
                )
              );
              await assigneeSelect.selectOption('marcus.auditor@example.test');
              await page.getByRole('button', { name: 'Confirm', exact: true }).click();
              const refreshedCase = page.getByRole('row').filter({ hasText: bulkCaseNumber });
              await refreshedCase
                .getByText('marcus.auditor@example.test', { exact: true })
                .waitFor({ timeout: 5000 });
              if ((await refreshedCase.innerText()).includes('Unassigned'))
                throw new Error('The refreshed Action Center row still showed the case unassigned');
              await page
                .locator('.ac-tile')
                .filter({ hasText: 'Unassigned' })
                .getByText('0', { exact: true })
                .waitFor({ timeout: 5000 });
              await page.getByText('1 matching case', { exact: true }).waitFor();
              if (assignmentRequest?.params?.assignee !== 'marcus.auditor@example.test')
                throw new Error(`Wrong assignee submitted: ${JSON.stringify(assignmentRequest)}`);
              if (reassignmentFlow) {
                await refreshedCase.getByText('alice@example.test', { exact: true }).waitFor({
                  state: 'detached',
                });
                await page.screenshot({
                  path: path.join(OUTPUT, 'screens', 'sa-039-case-reassignment_desktop.png'),
                  fullPage: true,
                });
                if (reassignmentOnly) {
                  await page.getByRole('button', { name: `Open ${bulkCaseNumber}` }).click();
                  await page.waitForURL(`**/cases/${demoCaseId}`);
                  const activityTab = page.getByRole('button', { name: /Activity & notes/ });
                  await activityTab.click();
                  if ((await activityTab.getAttribute('aria-pressed')) !== 'true')
                    throw new Error('Case activity tab did not become active after reassignment');
                  const caseTimeline = page.getByRole('list', {
                    name: 'Case activity timeline',
                  });
                  await caseTimeline
                    .getByText(
                      'Case assignment changed from alice@example.test to marcus.auditor@example.test.'
                    )
                    .waitFor();
                  await page.screenshot({
                    path: path.join(
                      OUTPUT,
                      'screens',
                      'sa-039-case-assignment-activity_desktop.png'
                    ),
                    fullPage: true,
                  });
                }
              }
            }
          }
          if (!reassignmentOnly) {
            const bulkSelection = page.getByLabel(`Select ${bulkCaseNumber}`);
            if (!(await bulkSelection.isChecked())) await bulkSelection.check();
            await page.getByRole('button', { name: 'Investigate', exact: true }).click();
            const investigationDialog = page.getByRole('dialog');
            const investigationGuidance = await investigationDialog.innerText();
            if (
              !/completed cases save independently/i.test(investigationGuidance) ||
              !/failed cases are listed for individual retry/i.test(investigationGuidance)
            ) {
              throw new Error(
                `Investigation confirmation omitted its partial-result behavior: ${investigationGuidance}`
              );
            }
            if (/\$5,000|policy pass/i.test(investigationGuidance)) {
              throw new Error(
                `Investigation confirmation showed approval-only limits: ${investigationGuidance}`
              );
            }
            await page.getByRole('button', { name: 'Confirm', exact: true }).click();
            await page.getByRole('button', { name: 'Investigating…' }).waitFor();
            if (!(await page.getByRole('button', { name: 'Investigating…' }).isDisabled()))
              throw new Error('Bulk action remained enabled');
            const skippedCases = page.getByRole('region', { name: 'Skipped cases' });
            await skippedCases.waitFor({ state: 'visible' });
            await skippedCases.getByText('Evidence unavailable').waitFor();
            if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
              await page.screenshot({
                path: path.join(OUTPUT, 'screens', 'action-center-bulk-skips_desktop.png'),
                fullPage: true,
              });
            }
            const skippedCaseLink = skippedCases.getByRole('link', {
              name: `Open skipped case ${bulkCaseNumber}`,
            });
            const skippedCaseHref = `/cases/${demoCaseId}#records`;
            if ((await skippedCaseLink.getAttribute('href')) !== skippedCaseHref)
              throw new Error('Skipped case did not link to its Records & evidence section');
            await skippedCaseLink.click();
            await page.waitForURL(`**${skippedCaseHref}`, { timeout: 5000 });
            const skippedCaseRecords = page
              .locator('.case-tabs button')
              .filter({ hasText: 'Records & evidence' });
            await skippedCaseRecords.waitFor({ state: 'visible', timeout: 5000 });
            if ((await skippedCaseRecords.getAttribute('aria-pressed')) !== 'true')
              throw new Error('Skipped-case handoff did not select Records & evidence');
          }
        }
        if (snoozeLifecycle && item.route === '/actions') {
          await page.getByRole('button', { name: `Open ${snoozeCaseNumber}` }).waitFor();
          await page.getByLabel(`Select ${snoozeCaseNumber}`).check();
          await page.getByRole('button', { name: 'Snooze 24h', exact: true }).click();
          await page.getByRole('button', { name: 'Confirm', exact: true }).click();
          await page.getByText('Snooze: 1 of 1 case snoozed.', { exact: true }).waitFor();
          await page.getByText('No cases need action.', { exact: true }).waitFor();
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'action-center-snoozed-from-open_desktop.png'),
              fullPage: true,
            });
          }
          await page.getByRole('button', { name: 'Snoozed', exact: true }).click();
          await page.getByRole('button', { name: `Open ${snoozeCaseNumber}` }).waitFor();
          await page.getByLabel(`Select ${snoozeCaseNumber}`).check();
          await page.getByRole('button', { name: 'Unsnooze', exact: true }).click();
          await page.getByRole('button', { name: 'Snooze 24h', exact: true }).waitFor({
            state: 'hidden',
          });
          await page.getByRole('button', { name: 'Confirm', exact: true }).click();
          await page.getByText('Unsnooze: 1 of 1 case unsnoozed.', { exact: true }).waitFor();
          await page.getByText('No cases match these filters.', { exact: true }).waitFor();
          if (snoozeLifecycleRequests.length !== 2 || snoozeLifecycleState !== 'open')
            throw new Error(
              `Unexpected snooze lifecycle requests: ${JSON.stringify(snoozeLifecycleRequests)}`
            );
          if (
            snoozeLifecycleRequests[0].action !== 'snooze' ||
            snoozeLifecycleRequests[0].params?.hours !== 24 ||
            snoozeLifecycleRequests[1].action !== 'unsnooze'
          )
            throw new Error(
              `Incorrect snooze lifecycle request payloads: ${JSON.stringify(snoozeLifecycleRequests)}`
            );
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
            await page.screenshot({
              path: path.join(
                OUTPUT,
                'screens',
                'action-center-unsnoozed-from-quick-view_desktop.png'
              ),
              fullPage: true,
            });
          }
        }
        if (process.env.UI_AUDIT_OPEN_DETAILS) {
          for (const label of process.env.UI_AUDIT_OPEN_DETAILS.split('|')) {
            await page
              .locator('summary')
              .filter({ hasText: label })
              .first()
              .click({ timeout: 5000 });
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_NO_EVIDENCE_ACTION === '1' &&
          item.route.startsWith('/cases/')
        ) {
          const caseText = await page.locator('body').innerText();
          if (!caseText.includes('Awaiting source data')) {
            throw new Error('Case page has no source-sync recheck guidance');
          }
          if (
            /evidence retrieval|retrieve source evidence|request evidence|evidence request|provide evidence/i.test(
              caseText
            )
          ) {
            throw new Error('Case page exposes a legacy evidence action label');
          }
          if (
            (await page.getByLabel('Evidence requirement').count()) > 0 ||
            (await page.getByLabel('Requested from').count()) > 0 ||
            (await page
              .getByRole('button', { name: /request (missing )?evidence|evidence request/i })
              .count()) > 0
          ) {
            throw new Error('Case page exposes an evidence-request control');
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_DEMO_RECHECK_ACTION === '1' &&
          item.route === '/demo-scenarios'
        ) {
          const scenarioTable = page.getByRole('table');
          const scenarioText = await scenarioTable.innerText();
          if (!scenarioText.includes('Recheck after source sync')) {
            throw new Error('Demo scenario table has no sync-recheck recommendation label');
          }
          if (/evidence retrieval|request evidence/i.test(scenarioText)) {
            throw new Error('Demo scenario table exposes a legacy evidence action label');
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_DEMO_ACTIVITY_LINK === '1' &&
          item.route === '/demo-scenarios'
        ) {
          const activityLink = page.getByRole('link', { name: 'View agent steps' }).first();
          const activityHref = await activityLink.getAttribute('href');
          if (!activityHref?.endsWith('#activity'))
            throw new Error('Demo scenario does not link directly to its case activity');
          await activityLink.click();
          await page.waitForURL(`**${activityHref}`, { timeout: 5000 });
          const activityTab = page.getByRole('button', { name: /^Activity & notes/ });
          await activityTab.waitFor({ state: 'visible', timeout: 5000 });
          if ((await activityTab.getAttribute('aria-pressed')) !== 'true')
            throw new Error('Demo scenario link did not open the case Activity & notes tab');
        }
        if (process.env.UI_AUDIT_CASE_PACK_RETRY === '1' && item.route.startsWith('/cases/')) {
          const unavailablePack = page.getByRole('alert', { name: 'Review pack' });
          await unavailablePack
            .getByText('Agent review summary unavailable.', { exact: true })
            .waitFor();
          const initialCasePackRequests = casePackRetryRequests;
          if (initialCasePackRequests < 1) {
            throw new Error('The review summary did not make an initial load attempt');
          }
          casePackRetryEnabled = true;
          await unavailablePack.getByRole('button', { name: 'Retry' }).click();
          const reviewPack = page.getByRole('region', { name: 'Review pack' });
          await reviewPack.getByText('Finance approval required', { exact: true }).waitFor();
          await reviewPack.getByText('A Finance user must decide', { exact: true }).waitFor();
          await reviewPack
            .getByText('Finance approval is required because: Evidence is incomplete.', {
              exact: true,
            })
            .waitFor();
          if (casePackRetryRequests !== initialCasePackRequests + 1) {
            throw new Error(
              `Expected exactly one explicit retry after ${initialCasePackRequests} initial loads; saw ${casePackRetryRequests}`
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'case-review-pack-retry_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_CASE_TAB && item.route.startsWith('/cases/')) {
          const caseTabNames = {
            overview: /^Overview/,
            records: /^Records & evidence/,
            activity: /^Activity & notes/,
          };
          const tabName = caseTabNames[process.env.UI_AUDIT_CASE_TAB];
          if (!tabName) throw new Error(`Unknown case tab: ${process.env.UI_AUDIT_CASE_TAB}`);
          await page.getByRole('button', { name: tabName }).click({ timeout: 5000 });
          await page.waitForTimeout(200);
        }
        if (process.env.UI_AUDIT_VERIFY_SEQUENCE_CASE === '1' && item.route.startsWith('/cases/')) {
          await page.getByRole('heading', { name: 'Current register sequence' }).waitFor();
          await page.getByText(/No numbered POS or register records are available/).waitFor();
          if (await page.getByText(/No transaction-number gaps remain/).count()) {
            throw new Error(
              'The case reported a cleared sequence despite having no numbered records'
            );
          }
          await page.getByRole('link', { name: 'View Store Day gaps' }).waitFor();
          await page.getByRole('button', { name: 'Refresh sequence status' }).waitFor();
        }
        if (tenderReferenceTraceFlow && item.route.startsWith('/cases/')) {
          await page.getByRole('button', { name: /^Activity & notes/ }).click({ timeout: 5000 });
          const tenderLookupRow = page
            .locator('table.case-agent-steps')
            .getByRole('row')
            .filter({ hasText: 'Lookup tender references' });
          await tenderLookupRow
            .getByText(
              /Tender LocalWallet · Active · Reference name Local wallet · Reference tender-reference-0 · Reference updated after case detection/
            )
            .waitFor({ timeout: 5000 });
          await tenderLookupRow
            .getByText(/sale-date validity is unverified/)
            .waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'tender-reference-lookup-activity_desktop.png'),
            fullPage: true,
          });
        }
        if (taxReferenceTraceFlow && item.route.startsWith('/cases/')) {
          await page.getByRole('button', { name: /^Activity & notes/ }).click({ timeout: 5000 });
          const transactionDetailsRow = page
            .locator('table.case-agent-steps')
            .getByRole('row')
            .filter({ hasText: 'List transaction details' });
          await transactionDetailsRow
            .getByText(
              'Transaction DEMO-TX-TAX-REF-01 · Lines 1 · Taxes 1 · Discounts 0 · Tenders 1 · 1 source-declared lines · 1 loaded · Source declared and loaded line counts match · Balance Incomplete detail · header 105.00, expected 105.00, tendered 105.00',
              { exact: true }
            )
            .waitFor({ timeout: 5000 });
          const taxLookupRow = page
            .locator('table.case-agent-steps')
            .getByRole('row')
            .filter({ hasText: 'Lookup tax code references' });
          await taxLookupRow
            .getByText(
              'Tax code TX · Active · Reference name Sales tax · Reference tax-reference-0 · Rate 0.0750 · not effective on business date'
            )
            .waitFor({ timeout: 5000 });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'tax-reference-lookup-activity_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_SOURCE_RECORD_LINK === '1' &&
          item.route.startsWith('/cases/')
        ) {
          await page.getByRole('button', { name: /^Records & evidence/ }).click();
          const sourceLink = page.getByRole('link', { name: /^Open source transaction/ }).first();
          const href = await sourceLink.getAttribute('href');
          if (!href?.endsWith('#source-record'))
            throw new Error('Case source record does not link to the original transaction payload');
          await sourceLink.click();
          await page.waitForURL(`**${href}`, { timeout: 5000 });
          await page.locator('#transaction-source-record').waitFor({ state: 'visible' });
          await page.getByRole('button', { name: 'View original payload' }).waitFor();
        }
        if (verifyRegisterCashierCase && item.route.startsWith('/cases/')) {
          const isRegisterCase = selectedActivity?.scenario?.startsWith('register-not-found');
          const entity = isRegisterCase ? 'register' : 'cashier';
          await page.getByRole('button', { name: /^Activity & notes/ }).click({ timeout: 5000 });
          await page.getByRole('heading', { name: 'Timeline' }).waitFor();
          const activityText = await page.locator('main').innerText();
          if (selectedActivity?.scenario?.endsWith('with-no-evidence')) {
            await page
              .getByText(/No cause was found\. The system checked available records/)
              .first()
              .waitFor();
            const referenceCheck = page
              .locator('table.case-agent-steps')
              .getByRole('row')
              .filter({ hasText: 'Lookup register cashier references' });
            await referenceCheck.getByText('Not applicable', { exact: true }).first().waitFor();
            if (activityText.includes('Evidence supports The POS record contains a')) {
              throw new Error('The no-source reference case invented a supported cause');
            }
          } else {
            const field = isRegisterCase ? 'register ID' : 'cashier ID';
            await page
              .getByText('No specialist checks returned; fallback review ran.', { exact: true })
              .first()
              .waitFor();
            await page
              .getByText(
                new RegExp(
                  `Evidence supports The POS record contains a ${entity} ID not present in the active ${entity} references`,
                  'i'
                )
              )
              .waitFor();
            await page
              .getByText(new RegExp(`Inconclusive The POS ${entity} mapping is incorrect`, 'i'))
              .waitFor();
            await page.getByText(/Lookup register cashier references/).waitFor();
            const referenceLookupRow = page
              .locator('table.case-agent-steps')
              .getByRole('row')
              .filter({ hasText: 'Lookup register cashier references' });
            const expectedObservedCode = isRegisterCase ? 'REG-UNKNOWN' : 'CASHIER-UNKNOWN';
            await referenceLookupRow
              .getByText(
                new RegExp(
                  `${field === 'register ID' ? 'Register' : 'Cashier'} ${expectedObservedCode} · no exact match`,
                  'i'
                )
              )
              .waitFor();
            await page.getByText('Get source record').waitFor();
            await page
              .getByText(
                new RegExp(`${field}: ${isRegisterCase ? 'REG-UNKNOWN' : 'CASHIER-UNKNOWN'}`, 'i')
              )
              .waitFor();
            const citedSource = selectedSource?.transactions?.[0];
            for (const citedId of [
              citedSource?.source_record_id,
              citedSource?.transaction_id,
            ].filter(Boolean)) {
              const citationLink = page
                .getByRole('link', {
                  name: new RegExp(`Open cited (?:record|evidence) ${citedId}`),
                })
                .first();
              await citationLink.waitFor();
              const citationHref = await citationLink.getAttribute('href');
              if (
                citationHref !==
                `/transactions/${encodeURIComponent(citedSource.transaction_id)}#source-record`
              ) {
                throw new Error(`Citation ${citedId} does not open its transaction source record`);
              }
            }
            if (
              !activityText.includes(
                'This does not establish whether the source mapping or reference setup is wrong.'
              )
            ) {
              throw new Error(
                'The reference finding overstates whether the source mapping or reference setup is wrong'
              );
            }
            if (
              !activityText.includes(
                'Confirm the POS source mapping and reference with their owners.'
              )
            ) {
              throw new Error(
                'The inconclusive mapping hypothesis lost its human-review next step'
              );
            }
          }
        }
        if (process.env.UI_AUDIT_VERIFY_RELATED_CASE_LINEAGE && item.route.startsWith('/cases/')) {
          await page.getByRole('button', { name: /^Records & evidence/ }).click({ timeout: 5000 });
          const relatedCases = page.getByRole('heading', { name: 'Related cases' }).locator('..');
          if ((selectedSource?.transactions?.length || 0) > 0) {
            await relatedCases
              .getByText('No other cases share exact transaction records.')
              .waitFor();
            if (
              await relatedCases
                .getByText('Exact transaction lineage is unavailable for this case.')
                .count()
            ) {
              throw new Error('A case with transaction records was marked as having no lineage');
            }
          } else {
            await relatedCases
              .getByText('Exact transaction lineage is unavailable for this case.')
              .waitFor();
            if (
              await relatedCases
                .getByText('No other cases share exact transaction records.')
                .count()
            ) {
              throw new Error('A case without transaction records claimed exact-case absence');
            }
          }
        }
        if (process.env.UI_AUDIT_RETOTAL_FLOW && item.route.startsWith('/store-days/')) {
          await page.getByText('New data arrived after these totals were calculated.').waitFor();
          await page.getByRole('button', { name: 'Re-total', exact: true }).click();
          const retotalDialog = page.getByRole('dialog', { name: 'Re-total Store Day' });
          await retotalDialog.waitFor();
          const retotalButton = retotalDialog.getByRole('button', { name: /^Re-total$/ });
          if (!(await retotalButton.isDisabled())) {
            throw new Error('Re-total was enabled before a reason was entered');
          }
          const retotalReason = 'Late source feed was applied and totals need recalculation.';
          await retotalDialog.getByLabel('Reason').fill(retotalReason);
          await retotalButton.click();
          await page
            .getByText(`Re-totaled ${demoTransactionCount} transaction(s); 3 totals created.`)
            .waitFor({ timeout: 5000 });
          await page
            .getByText(`Totals version ${currentDemoAuditVersion()}`, { exact: true })
            .waitFor();
          if (await page.getByText('New data arrived after these totals were calculated.').count())
            throw new Error('The stale-totals warning remained after the Store Day was re-totaled');
          if (demoDataQuality === 'Final') {
            await page.getByText("Transactions match the store's control total").waitFor();
            for (const [totalName, totalAmount] of [
              ['Sales', '$20.00'],
              ['CASH', '$8.00'],
              ['CARD', '$12.00'],
            ]) {
              await page.getByText(totalName, { exact: true }).waitFor();
              await page.getByText(totalAmount, { exact: true }).first().waitFor();
            }
            await page
              .getByText(`Re-totaled ${demoTransactionCount} transaction(s); 3 totals created.`)
              .waitFor({ state: 'hidden', timeout: 6000 });
            await page.getByText('Sales', { exact: true }).last().scrollIntoViewIfNeeded();
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'retotal-reconciled-sales-and-tenders.png'),
            });
          } else {
            await page.getByText(/Data completeness unconfirmed \(/).waitFor();
          }
          if (
            apiCalls.filter(
              (call) =>
                call ===
                `POST /api/store-days/${demoStoreId}/${selectedSource.business_date}/retotal`
            ).length !== 1 ||
            !retotalCompleted
          ) {
            throw new Error('Store Day re-total did not submit and display the refreshed version');
          }
          if (retotalSubmission?.reason !== retotalReason) {
            throw new Error('Store Day re-total did not submit its required reason');
          }
          await page.getByRole('tab', { name: /History/ }).click();
          await page.getByText(retotalReason, { exact: false }).waitFor();
          await page
            .getByText(process.env.UI_AUDIT_USER || 'ui-audit@example.test', { exact: true })
            .waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'retotal-reason-in-store-day-history_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('tab', { name: /Totals/ }).click();
          const salesTotalRow = page.getByRole('row').filter({ hasText: 'Sales' });
          const revisionHistoryLink = salesTotalRow.getByRole('link', {
            name: 'Total audit trail',
          });
          await revisionHistoryLink.waitFor();
          await revisionHistoryLink.click();
          await page.getByRole('heading', { name: 'Totals Review' }).waitFor();
          const totalHistory = page.getByRole('table');
          const salesHistory = totalHistory.getByRole('row').filter({ hasText: 'Sales' });
          await salesHistory.waitFor();
          const salesHistoryText = await salesHistory.innerText();
          if (
            !salesHistoryText.includes(`v${currentDemoAuditVersion()} · current`) ||
            !salesHistoryText.includes(`Reason: ${retotalReason}`) ||
            !salesHistoryText.includes('$2.00')
          ) {
            throw new Error(
              `Sales Total audit trail omitted the current values or re-total reason: ${salesHistoryText}`
            );
          }
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'retotal-reason-in-total-revision-history_desktop.png'
            ),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_CASE_ROLE === '1' && item.route.startsWith('/cases/')) {
          if (role !== 'analyst') {
            throw new Error('The case-role replay must run as Sales Auditor (`analyst`)');
          }
          const caseText = await page.locator('body').innerText();
          const findingsShown = caseText.includes('Investigation findings');
          const unavailableFindingShown =
            (caseText.includes('Agent review unavailable. Automated checks found no cause.') ||
              caseText.includes(
                'AI specialist unavailable. Required source data is missing, so the cause remains unconfirmed.'
              )) &&
            caseText.includes('Review agent run');
          if (
            !caseText.includes('Product not found') ||
            !(findingsShown || unavailableFindingShown)
          ) {
            throw new Error(
              'Sales Auditor could not review the case exception and the agent finding or no-finding state'
            );
          }
          const financeApproval = page.getByRole('button', {
            name: /^(Approve|Approve manual review)$/i,
          });
          const financeApprovalEnabled = await financeApproval.evaluateAll((buttons) =>
            buttons.some(
              (button) => !button.disabled && button.getAttribute('aria-disabled') !== 'true'
            )
          );
          if (financeApprovalEnabled) {
            throw new Error('Sales Auditor can use a Finance-only approval action');
          }
          const validationWaiver = page.getByRole('button', { name: 'Waive validation' });
          const validationWaiverEnabled = await validationWaiver.evaluateAll((buttons) =>
            buttons.some(
              (button) => !button.disabled && button.getAttribute('aria-disabled') !== 'true'
            )
          );
          if (validationWaiverEnabled) {
            throw new Error('Sales Auditor can use a Finance-only validation waiver');
          }
          if (!(await page.getByText('Sales Auditor', { exact: true }).count())) {
            throw new Error('The case page did not identify the active user as Sales Auditor');
          }
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_FINDINGS && item.route.startsWith('/cases/')) {
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const structuredFindings = (selectedActivity?.events || []).flatMap((event) =>
            event.activity?.kind === 'agent_run' || event.activity?.kind === 'specialist_run'
              ? event.activity.hypotheses || []
              : []
          );
          if (demoFindings.length === 0) {
            await page
              .getByText(
                /No cause confirmed\.|No agent findings yet\.|No findings yet\.|No finding returned\.|No conclusion was returned\./
              )
              .first()
              .waitFor();
            if (
              demoRecommendationAction === 'Manual Review' &&
              !process.env.UI_AUDIT_VERIFY_MANUAL_REVIEW
            ) {
              await page.getByText(/^On approval:/).waitFor();
              await page.getByRole('button', { name: 'Approve manual review' }).waitFor();
            }
          } else {
            if (!process.env.UI_AUDIT_VERIFY_MANUAL_REVIEW && structuredFindings.length > 0) {
              if (
                selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog'
              ) {
                await page
                  .getByRole('region', { name: 'Product resolution paths' })
                  .getByText('POS and normalized Product codes differ', { exact: true })
                  .waitFor();
              } else {
                await page.getByText(demoExpectedWorkflow, { exact: false }).waitFor();
              }
            }
            const findings = page.getByRole('region', { name: 'Investigation findings' });
            if (process.env.UI_AUDIT_VERIFY_MANUAL_REVIEW && !(await findings.count())) {
              const observations = page.getByRole('region', { name: 'Agent observations' });
              await observations.waitFor({ state: 'visible' });
              for (const finding of structuredFindings) {
                if (finding.cause)
                  await observations.getByText(finding.cause, { exact: false }).waitFor();
              }
            } else {
              await findings.waitFor({ state: 'visible' });
            }
            if (await findings.locator('details, summary').count())
              throw new Error('Investigation findings are hidden behind a disclosure control');
            for (const finding of demoFindings) {
              const displayed = findings.getByText(finding.conclusion, { exact: false });
              await displayed.waitFor({ state: 'visible' });
            }
            if (
              selectedActivity?.scenario === 'sku_not_found-reference-updated-after-case-detection'
            ) {
              const unverified = findings
                .locator('li')
                .filter({ hasText: 'Product exists now; sale-date availability is unverified' })
                .first();
              await unverified.getByText('Inconclusive', { exact: true }).waitFor();
              const findingText = await findings.innerText();
              if (!findingText.includes('updated after the case was detected'))
                throw new Error('The late Product update timing was not shown in the finding');
              if (!findingText.includes('confirm the approved start date'))
                throw new Error('The finding did not direct the reviewer to verify Product dates');
              await unverified
                .getByRole('link', { name: /Product table lookup/ })
                .first()
                .click();
              const recordsTab = page.getByRole('button', { name: /Records & evidence/ });
              await recordsTab.waitFor();
              if ((await recordsTab.getAttribute('aria-pressed')) !== 'true')
                throw new Error(
                  'Opening the Product table citation did not select Records & evidence'
                );
            }
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_TAX_MISMATCH &&
          selectedExceptionType === 'TAX_MISMATCH' &&
          item.route.startsWith('/cases/')
        ) {
          if (process.env.UI_AUDIT_MISSING_TAX) {
            const exceptionAmount = page
              .locator('.case-summary > div')
              .filter({ hasText: 'Exception amount' });
            await exceptionAmount.getByText('$7.50', { exact: true }).waitFor();
          }
          await page
            .getByText(
              'The Tax pricing specialist could not complete its review. Automated checks found no confirmed cause.',
              { exact: true }
            )
            .waitFor();
          await page
            .getByText(/Approval is blocked until required source evidence is complete/)
            .waitFor();
          await page.getByText(/Missing: Tax rates/).waitFor();
          const recordsTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' });
          await recordsTab.click();
          const taxRatesRow = page
            .locator('.case-evidence-table')
            .getByRole('row')
            .filter({ hasText: 'Tax rates' })
            .first();
          await taxRatesRow.waitFor({ state: 'visible' });
          const rowText = await taxRatesRow.innerText();
          if (!rowText.includes('Unavailable'))
            throw new Error(`Tax rate evidence was not shown as unavailable: ${rowText}`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'tax-mismatch-evidence-gap_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_POS_STATUS_SUPPRESSION &&
          item.route.startsWith('/cases/')
        ) {
          if (selectedActivity?.scenario !== 'sku_not_found-pos-status-suppressed-code') {
            throw new Error('The POS status suppression check requires its matching scenario');
          }
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const findings = page.getByRole('region', { name: 'Investigation findings' });
          await findings.waitFor({ state: 'visible' });
          const supported = findings
            .locator('li')
            .filter({ hasText: 'POS status or source mapping suppressed the Product code' })
            .first();
          await supported.getByText('Supported finding').waitFor();
          await page
            .locator('.case-finding-rationale')
            .filter({ hasText: 'NOT_FOR_SALE' })
            .first()
            .waitFor();
          await page
            .locator('.case-finding-rationale')
            .filter({ hasText: 'does not identify the intended Product' })
            .waitFor();
          const resolutionPaths = page.getByRole('region', { name: 'Product resolution paths' });
          if (process.env.UI_AUDIT_POS_SUPPRESSION_CONFLICT === '1') {
            await resolutionPaths
              .getByRole('heading', { name: /Conflicting Product evidence/ })
              .waitFor();
            const conflictAlert = resolutionPaths.locator('.alert-warning').first();
            await conflictAlert.waitFor({ state: 'visible' });
            const conflictText = await conflictAlert.innerText();
            if (
              !conflictText.includes('POS says the code was omitted') ||
              !conflictText.includes('POS-CODE-17')
            )
              throw new Error(
                'The Product conflict alert omitted the conflicting transaction code'
              );
            const transactionCode = resolutionPaths.locator('.case-product-reported-code');
            await transactionCode.waitFor({ state: 'visible' });
            if (
              !(await transactionCode.innerText()).includes(
                'Transaction detail Product code: POS-CODE-17'
              )
            )
              throw new Error('The transaction Product code was mislabeled as a POS source code');
            const conflictRow = resolutionPaths.getByRole('row', {
              name: /POS source and transaction conflict/,
            });
            await conflictRow.waitFor();
            if (
              (await resolutionPaths
                .getByRole('row', { name: /Product may be missing/ })
                .count()) ||
              (await resolutionPaths.getByRole('row', { name: /POS code may be wrong/ }).count()) ||
              (await resolutionPaths
                .getByRole('link', { name: 'Open Product batch upload' })
                .count()) ||
              (await resolutionPaths
                .getByRole('link', { name: /Propose Product correction/ })
                .count())
            ) {
              throw new Error(
                'A Product setup or correction path appeared before evidence conflict resolution'
              );
            }
            await resolutionPaths.screenshot({
              path: path.join(OUTPUT, 'screens', 'pos-suppression-conflict-guidance.png'),
            });
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'pos-suppression-conflicting-evidence.png'),
              fullPage: true,
            });
          } else {
            await resolutionPaths
              .getByRole('heading', { name: 'Next steps: recover the Product code' })
              .waitFor();
            await resolutionPaths
              .getByRole('row', { name: /POS status omitted the code/ })
              .waitFor();
            if (
              (await resolutionPaths
                .getByRole('row', { name: /Product may be missing/ })
                .count()) ||
              (await resolutionPaths.getByRole('row', { name: /POS code may be wrong/ }).count())
            ) {
              throw new Error(
                'Product setup or line correction was suggested before POS code recovery'
              );
            }
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'pos-suppression-confirmed-next-steps.png'),
              fullPage: true,
            });
          }
          await page
            .getByText(/Automated checks recorded cited findings; review them before deciding/i)
            .waitFor();
          if (await page.getByText(/No cause was confirmed\./).count()) {
            throw new Error(
              'The case still says no cause was confirmed despite cited fallback findings'
            );
          }
          const contradicted = findings
            .locator('li')
            .filter({ hasText: 'Item keyed with no SKU' })
            .first();
          await contradicted.getByText('Contradicted finding').waitFor();
          const inconclusive = findings
            .locator('li')
            .filter({ hasText: 'Product missing from the Product table' })
            .first();
          await inconclusive.getByText('Inconclusive').waitFor();
          if (await findings.locator('details, summary').count()) {
            throw new Error('POS status evidence findings are hidden behind a disclosure control');
          }
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          await page.getByRole('heading', { name: 'Timeline' }).waitFor();
          if (
            await page
              .getByText(/Synthetic scenario loaded|Scenario data loaded for review/)
              .count()
          ) {
            throw new Error('Demo fixture setup appeared as a case activity or agent action');
          }
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const sourceRecordId = demoFallbackSourceRecordIds[0];
          if (!sourceRecordId) {
            throw new Error('The POS status finding has no cited source record ID');
          }
          const citation = supported.getByRole('link', { name: /Open cited record/ });
          await citation.click();
          if (!selectedTransaction) {
            throw new Error('The POS source citation has no linked transaction fixture');
          }
          const expectedTransactionPath = `/transactions/${encodeURIComponent(
            selectedTransaction.transaction_id
          )}`;
          await page.waitForURL((url) => url.pathname === expectedTransactionPath, {
            timeout: 5000,
          });
          if (new URL(page.url()).hash !== '#source-record')
            throw new Error('The cited POS source record did not open at its evidence section');
          await page
            .getByText(
              process.env.UI_AUDIT_POS_SUPPRESSION_CONFLICT === '1'
                ? 'Product not found'
                : 'Product code omitted by POS status',
              { exact: true }
            )
            .waitFor();
          await page.getByRole('link', { name: 'Details and source' }).click();
          await page.getByText(sourceRecordId, { exact: false }).first().waitFor();
          await page.getByRole('button', { name: 'View original payload' }).click();
          await page.getByText(/Not for sale/i).waitFor();
          await page.getByText(/Product code omitted from the normalized transaction/i).waitFor();
        }
        if (process.env.UI_AUDIT_VERIFY_STORE_REFERENCE_PATH && item.route.startsWith('/cases/')) {
          if (
            selectedActivity?.scenario !== 'store-not-found-pos-id-absent-from-active-references'
          ) {
            throw new Error('The Store reference check requires its matching scenario');
          }
          const resolutionPaths = page.getByRole('region', {
            name: 'Store, register, and cashier resolution paths',
          });
          const storeFinding = resolutionPaths.getByRole('row', {
            name: /Store ID not found/,
          });
          await page.getByText(`Store ${demoStoreId}`, { exact: false }).first().waitFor();
          await storeFinding.waitFor();
          await storeFinding.getByText('STORE-UNKNOWN', { exact: true }).waitFor();
          if ((await storeFinding.innerText()).includes(`POS sent ${demoStoreId}`)) {
            throw new Error('The Store Day case scope was shown as the POS-sent Store code');
          }
          const referenceLink = resolutionPaths.getByRole('link', {
            name: 'Review Store references',
          });
          const referenceUrl = new URL(await referenceLink.getAttribute('href'), BASE);
          if (
            referenceUrl.searchParams.get('code') !== 'STORE-UNKNOWN' ||
            referenceUrl.searchParams.get('store_id') !== demoStoreId
          ) {
            throw new Error('The Store reference action did not separate POS code from case scope');
          }
          if (process.env.UI_AUDIT_STORE_REFERENCE_FALLBACK === '1') {
            const findings = page.getByRole('region', { name: 'Investigation findings' });
            await findings
              .locator('li')
              .filter({
                hasText: 'The POS store code is not present in the maintained Store references',
              })
              .getByText('Supported finding')
              .waitFor();
            await findings
              .locator('li')
              .filter({ hasText: 'The source store mapping is incorrect' })
              .getByText('Inconclusive', { exact: true })
              .waitFor();
            if (await page.getByText(/No cause was confirmed\./).count()) {
              throw new Error(
                'The Store-reference finding still presents the fallback as no cause'
              );
            }
            await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
            await page.getByText(/Lookup store references/).waitFor();
            await page.getByText(/Get source record/).waitFor();
            await page
              .getByText(/STORE-UNKNOWN/)
              .first()
              .waitFor();
            const storeFallbackActivity = page
              .getByRole('listitem')
              .filter({ hasText: 'Read-only Store-reference validation fallback completed' });
            const storeFallbackSteps = storeFallbackActivity.locator('table.case-agent-steps');
            for (const [label, expectedCount] of [
              ['List transactions', '1'],
              ['Lookup store references', '1'],
              ['Get source record', '1'],
            ]) {
              const step = storeFallbackSteps.getByRole('row').filter({ hasText: label });
              const cells = await step.getByRole('cell').allTextContents();
              if (
                cells.length !== 4 ||
                cells[1].trim() !== 'Completed' ||
                cells[2].trim() !== expectedCount
              )
                throw new Error(`The Store fallback did not record a completed ${label} result`);
            }
            const storeLookupStep = storeFallbackSteps
              .getByRole('row')
              .filter({ hasText: 'Lookup store references' });
            await storeLookupStep
              .getByText(/POS Store STORE-UNKNOWN · No exact Store match/)
              .waitFor();
            if (
              await storeFallbackActivity
                .getByText('Result details were not recorded for this run.', { exact: true })
                .count()
            )
              throw new Error('The Store fallback claimed a finding without complete step results');
            if (
              await storeFallbackActivity.getByRole('button', { name: /request evidence/i }).count()
            )
              throw new Error('Store-reference review exposed a retired evidence-request action');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'store-reference-agent-fallback-activity.png'),
              fullPage: true,
            });
            await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'store-reference-source-code_desktop.png'),
            fullPage: true,
          });
          if (process.env.UI_AUDIT_OPEN_STORE_REFERENCE === '1') {
            await referenceLink.click();
            await page.waitForURL('**/foundation?*', { timeout: 5000 });
            const referenceSearch = page.getByRole('textbox', { name: 'Search Store' });
            await referenceSearch.waitFor({ state: 'visible' });
            if ((await referenceSearch.inputValue()) !== 'STORE-UNKNOWN')
              throw new Error('The Store-reference search did not preserve the POS-sent code');
            await page.getByText('Stores 1', { exact: true }).waitFor();
            await page.getByText('No store references found', { exact: true }).waitFor();
            await page
              .getByText(
                'ERP-owned reference data is read-only here. Upload a batch to add or update records.',
                {
                  exact: true,
                }
              )
              .waitFor();
            const uploadLink = page.getByRole('link', { name: 'Upload ERP batch', exact: true });
            const uploadUrl = new URL(await uploadLink.getAttribute('href'), BASE);
            if (
              uploadUrl.searchParams.get('foundation_tab') !== 'stores' ||
              uploadUrl.searchParams.get('case_id') !== demoCaseId ||
              uploadUrl.searchParams.get('store_id') !== demoStoreId ||
              uploadUrl.searchParams.get('business_date') !== selectedSource.business_date ||
              uploadUrl.searchParams.get('code') !== 'STORE-UNKNOWN'
            )
              throw new Error('The ERP batch handoff lost Store code or case context');
            if (
              await page.getByRole('button', { name: /Add Store|Edit Store|Save Store/i }).count()
            )
              throw new Error('Foundation Data exposed direct Store reference editing');
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'store-reference-read-only_desktop.png'),
              fullPage: true,
            });
            await uploadLink.click();
            await page.waitForURL('**/foundation?view=upload&*', { timeout: 5000 });
            await page
              .getByRole('heading', { name: 'Upload ERP batch · Stores', exact: true })
              .waitFor();
            await page.getByLabel('Batch name').waitFor();
            if (await page.getByRole('button', { name: 'Apply ERP batch' }).count())
              throw new Error('An ERP batch was applied without upload and review');
            const uploadPageUrl = new URL(page.url());
            for (const [parameter, expected] of [
              ['case_id', demoCaseId],
              ['store_id', demoStoreId],
              ['business_date', selectedSource.business_date],
              ['code', 'STORE-UNKNOWN'],
            ]) {
              if (uploadPageUrl.searchParams.get(parameter) !== expected)
                throw new Error(`The ERP upload page lost ${parameter} context`);
            }
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'store-reference-erp-upload_desktop.png'),
              fullPage: true,
            });
          }
        }
        if (process.env.UI_AUDIT_VERIFY_FUTURE_DATE && item.route.startsWith('/cases/')) {
          if (
            selectedActivity?.scenario !==
            'future-dated-transaction-relative-to-store-local-intake-date'
          ) {
            throw new Error('The Store-local date check requires its matching scenario');
          }
          if (selectedSource?.business_date !== '2026-10-02') {
            throw new Error(
              'The case and transaction fixture did not preserve the source business date'
            );
          }
          const overviewText = await page.locator('main').innerText();
          if (!overviewText.includes('Business date 2026-10-02')) {
            throw new Error(
              'The case header did not show the source-assigned future business date'
            );
          }
          const findings = page.getByRole('region', { name: 'Investigation findings' });
          const futureFinding = findings.locator('li').filter({
            hasText:
              'The source assigned a business date later than the Store-local date when the transaction was received',
          });
          await futureFinding.getByText('Supported finding').waitFor();
          const findingText = await futureFinding.innerText();
          for (const expected of ['2026-10-02', '2026-10-01', 'America/Los_Angeles']) {
            if (!findingText.includes(expected)) {
              throw new Error(`The Store-local date finding omitted ${expected}`);
            }
          }
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          const activityText = await page.locator('.case-timeline').innerText();
          for (const expected of [
            'Lookup store references',
            '2026-10-02',
            '2026-10-01',
            'America/Los_Angeles',
          ]) {
            if (!activityText.includes(expected)) {
              throw new Error(`Future-date agent activity omitted ${expected}`);
            }
          }
          if (/request evidence|retrieve evidence/i.test(activityText)) {
            throw new Error(
              'Future-date guidance must use source correction and sync, not evidence requests'
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'future-date-agent-review_desktop.png'),
            fullPage: true,
          });
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).click();
          const recommendationText = await page.locator('main').innerText();
          if (!recommendationText.includes('Manual Review')) {
            throw new Error('The supported future-date finding did not route to human review');
          }
          if (!recommendationText.replace(/\s+/g, ' ').includes(demoExpectedWorkflow)) {
            throw new Error(
              'The recommendation omitted the source correction and audit/re-total steps'
            );
          }
        }
        if (
          process.env.UI_AUDIT_VERIFY_CASHIER_REFERENCE_PATH &&
          item.route.startsWith('/cases/')
        ) {
          if (
            selectedActivity?.scenario !==
              'cashier-not-found-pos-id-absent-from-active-references' ||
            !selectedTransaction?.source_payload?.cashier_id
          ) {
            throw new Error(
              'The Cashier reference check requires its complete POS source scenario'
            );
          }
          const resolutionPaths = page.getByRole('region', {
            name: 'Store, register, and cashier resolution paths',
          });
          const cashierFinding = resolutionPaths.getByRole('row', {
            name: /Cashier ID not found/,
          });
          await cashierFinding.waitFor({ state: 'visible' });
          await cashierFinding
            .getByText(selectedTransaction.source_payload.cashier_id, { exact: true })
            .waitFor();
          const referenceLink = cashierFinding.getByRole('link', {
            name: 'Review Cashier references',
          });
          const referenceUrl = new URL(await referenceLink.getAttribute('href'), BASE);
          if (
            referenceUrl.searchParams.get('code') !==
              selectedTransaction.source_payload.cashier_id ||
            referenceUrl.searchParams.get('category') !== 'Cashier' ||
            referenceUrl.searchParams.get('store_id') !== demoStoreId ||
            referenceUrl.searchParams.get('business_date') !== selectedSource.business_date ||
            referenceUrl.searchParams.get('transaction_id') !== selectedTransaction.transaction_id
          ) {
            throw new Error('The cashier action did not preserve the source ID and case scope');
          }
          await referenceLink.click();
          await page.waitForURL(`**${referenceUrl.pathname}${referenceUrl.search}`);
          await page.getByRole('tab', { name: /Registers & cashiers/ }).waitFor();
          const cashierSearch = page.getByLabel('Search Cashier');
          await cashierSearch.waitFor();
          if ((await cashierSearch.inputValue()) !== selectedTransaction.source_payload.cashier_id)
            throw new Error('The Cashier reference filter did not retain the POS source ID');
          if (await page.getByLabel('Name').count())
            throw new Error('ERP-owned Cashier records must not expose direct create/edit fields');
          if (await page.getByRole('button', { name: 'Add', exact: true }).count())
            throw new Error('ERP-owned Cashier records must not expose a direct Add action');
          const uploadLink = page.getByRole('link', { name: 'Upload ERP batch', exact: true });
          const uploadUrl = new URL(await uploadLink.getAttribute('href'), BASE);
          if (
            uploadUrl.searchParams.get('case_id') !== demoCaseId ||
            uploadUrl.searchParams.get('store_id') !== demoStoreId ||
            uploadUrl.searchParams.get('business_date') !== selectedSource.business_date ||
            uploadUrl.searchParams.get('transaction_id') !== selectedTransaction.transaction_id ||
            uploadUrl.searchParams.get('category') !== 'Cashier' ||
            uploadUrl.searchParams.get('code') !== selectedTransaction.source_payload.cashier_id
          ) {
            throw new Error('The ERP batch handoff did not preserve the Cashier case context');
          }
          await uploadLink.click();
          await page.waitForURL(`**${uploadUrl.pathname}${uploadUrl.search}`);
          await page.getByRole('heading', { name: 'Foundation data sync' }).waitFor();
          await page.getByRole('link', { name: 'Return to case' }).waitFor();
          if (operatorReferenceSubmission)
            throw new Error('The Cashier review path must not submit a direct Foundation mutation');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'cashier-reference-erp-batch_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('link', { name: 'Return to case', exact: true }).click();
          await page.waitForURL(`**/cases/${encodeURIComponent(demoCaseId)}`);
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'cashier-reference-case-return_desktop.png'),
            fullPage: true,
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_TENDER_REFERENCE_FALLBACK &&
          item.route.startsWith('/cases/')
        ) {
          if (
            selectedActivity?.scenario !== 'tender_not_found-reference-updated-after-case-detection'
          ) {
            throw new Error('The Tender reference check requires its matching scenario');
          }
          await page.locator('.case-tabs button').filter({ hasText: 'Overview' }).first().click();
          const findings = page.getByRole('region', { name: 'Investigation findings' });
          await findings.waitFor({ state: 'visible' });
          const finding = findings
            .locator('li')
            .filter({ hasText: 'Tender reference updated after case detection' })
            .first();
          await finding.getByText('Supported finding').waitFor();
          const rationale = (await finding.innerText()).replace(/\s+/g, ' ');
          if (
            !rationale.includes('active in the current reference data') ||
            !rationale.includes(
              'does not establish whether the tender type was valid when the sale occurred'
            )
          ) {
            throw new Error(
              `Tender reference finding omits current status or sale-date uncertainty: ${rationale}`
            );
          }
          if (await page.getByText(/No cause was confirmed\./).count()) {
            throw new Error(
              'The case says no cause was confirmed despite cited Tender timing evidence'
            );
          }
          await findings.screenshot({
            path: path.join(OUTPUT, 'screens', 'tender-reference-timing-finding.png'),
          });
        }
        if (
          process.env.UI_AUDIT_VERIFY_INDEPENDENT_TRANSACTION_FINDINGS &&
          targetPath.startsWith('/transactions/')
        ) {
          if (process.env.UI_AUDIT_MULTI_EXCEPTION_TRANSACTION !== '1') {
            throw new Error(
              'The independent-findings check requires its matching transaction fixture'
            );
          }
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.waitFor({ state: 'visible' });
          const rows = flagged.locator('.tx-flag-list > li');
          if ((await rows.count()) !== 2) {
            throw new Error('The transaction did not retain both independent audit findings');
          }
          const relatedCaseLabel =
            selectedExceptionType === 'TAX_MISMATCH' ? 'Tax mismatch' : displayCaseType;
          const baseCaseNumber = selectedActivity?.case_number || 'DEMO-CASE';
          const baseFinding = rows.filter({ hasText: baseCaseNumber }).first();
          const baseSignoffStatus = multiExceptionBaseResolved
            ? 'No audit hold'
            : 'Holds audit completion';
          if (multiExceptionBaseResolved) {
            await baseFinding.getByRole('link', { name: /Case .*\(resolved\)/ }).waitFor();
          } else {
            await baseFinding.getByText(`Open case ${baseCaseNumber}`, { exact: true }).waitFor();
          }
          await baseFinding
            .locator('.tx-flag-main small')
            .filter({ hasText: baseSignoffStatus })
            .waitFor();
          const openTender = rows.filter({ hasText: 'Tender not found' });
          await openTender.getByText('Open case DEMO-TENDER-CASE', { exact: true }).waitFor();
          await openTender
            .locator('.tx-flag-main small')
            .filter({ hasText: 'Holds audit completion' })
            .waitFor();
          const expectedExposure = new Intl.NumberFormat('en-US', {
            style: 'currency',
            currency: demoCurrency,
          }).format(Number(demoAmount));
          if (
            !(await openTender
              .locator('.tx-flag-amount')
              .filter({ hasText: expectedExposure })
              .count())
          ) {
            throw new Error('The missing-tender finding did not show its transaction exposure');
          }
          const closeImpactRows = await rows.locator('.tx-flag-main small').allTextContents();
          if (
            closeImpactRows.length !== 2 ||
            !closeImpactRows.some((text) => text.includes(baseSignoffStatus)) ||
            !closeImpactRows.some((text) => text.includes('Holds audit completion'))
          ) {
            throw new Error('The transaction did not distinguish resolved and blocking findings');
          }
          if (!(await page.getByLabel('Transaction status: Exception').count())) {
            throw new Error(
              'The transaction appeared clean while an independent case remained open'
            );
          }
          await page.getByRole('button', { name: 'Propose correction' }).click();
          const correctionMenu = page.getByRole('menu');
          await correctionMenu.waitFor({ state: 'visible' });
          for (const itemAction of ['Add item', 'Correct item quantity', 'Correct item details']) {
            if (await correctionMenu.getByRole('menuitem', { name: itemAction }).count()) {
              throw new Error(
                `A POS/transaction Product-code mismatch exposed ${itemAction} before reconciliation`
              );
            }
          }
          await page.keyboard.press('Escape');
          const paidWith = page.getByRole('table', { name: 'Paid with' });
          const tenderRow = paidWith
            .getByRole('row')
            .filter({ hasText: 'UNRECOGNIZED_POS_TENDER' });
          await tenderRow.waitFor({ state: 'visible' });
          const tenderDetails = await tenderRow.innerText();
          for (const expected of [
            'UNRECOGNIZED_POS_TENDER',
            'POS-TENDER-UNKNOWN-01',
            'POS-AUTH-UNKNOWN-01',
            expectedExposure,
          ]) {
            if (!tenderDetails.includes(expected))
              throw new Error(`The visible tender row omitted ${expected}`);
          }
          const tenderTableViewport = paidWith.locator('xpath=..');
          const tenderTableMetrics = await tenderTableViewport.evaluate((element) => ({
            clientWidth: element.clientWidth,
            scrollWidth: element.scrollWidth,
          }));
          if (tenderTableMetrics.scrollWidth > tenderTableMetrics.clientWidth + 1) {
            throw new Error(
              `The tender table needs horizontal scrolling (${tenderTableMetrics.scrollWidth}px > ${tenderTableMetrics.clientWidth}px)`
            );
          }
          if (await paidWith.getByText('Cash', { exact: true }).count()) {
            throw new Error(
              'The missing-tender finding contradicted the tender shown in transaction evidence'
            );
          }
          const relatedCases = page
            .getByRole('complementary', { name: 'Related' })
            .getByRole('heading', { name: 'Cases', exact: true })
            .locator('..');
          await relatedCases
            .getByText(`${relatedCaseLabel} · raised from this transaction`, { exact: true })
            .waitFor();
          if (await relatedCases.getByText(selectedExceptionType, { exact: true }).count()) {
            throw new Error(
              'The related case exposed its raw rule code instead of a user-facing label'
            );
          }
          await paidWith.scrollIntoViewIfNeeded();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'transaction-tender-table_desktop.png'),
            fullPage: false,
          });
          await flagged.screenshot({
            path: path.join(OUTPUT, 'screens', 'independent-transaction-findings.png'),
          });
          independentTransactionFindingsFlowExercised = true;
        }
        if (
          process.env.UI_AUDIT_VERIFY_TRANSACTION_CASE_CONTEXT &&
          item.route.startsWith('/transactions/')
        ) {
          const related = page.getByRole('complementary', { name: 'Related' });
          const cases = related.getByRole('heading', { name: 'Cases', exact: true }).locator('..');
          await cases
            .getByText(selectedActivity?.case_number || 'DEMO-CASE', { exact: true })
            .waitFor();
          await cases.getByText(/raised from this transaction/).waitFor();
          await cases.getByText('15 other cases are on this Store Day.', { exact: true }).waitFor();
          if (await cases.getByText('DEMO-DAY-001', { exact: true }).count()) {
            throw new Error('Same-day context cases were presented as transaction-linked cases');
          }
          const storeDayLink = cases.getByRole('link', { name: 'Review Store Day cases' });
          await storeDayLink.waitFor();
          if (
            !new URL(await storeDayLink.getAttribute('href'), BASE).search.includes('tab=cases')
          ) {
            throw new Error('The Store Day case link did not open its Cases tab');
          }
          await related.screenshot({
            path: path.join(OUTPUT, 'screens', 'transaction-case-context-sidebar.png'),
          });
          const transactionCaseLink = cases.getByRole('link', {
            name: selectedActivity?.case_number || 'DEMO-CASE',
            exact: true,
          });
          await transactionCaseLink.click();
          await page.waitForURL((url) => url.pathname === `/cases/${selectedActivity?.case_id}`);
          await page
            .locator('.case-hero')
            .getByText(selectedActivity?.case_number || 'DEMO-CASE', { exact: false })
            .waitFor();
          await page.goBack();
          await page.waitForURL((url) => url.pathname === item.route);
          const storeDayUrl = new URL(await storeDayLink.getAttribute('href'), BASE);
          await storeDayLink.click();
          await page.waitForURL(
            (url) =>
              url.pathname === storeDayUrl.pathname && url.searchParams.get('tab') === 'cases'
          );
          const storeDayCasesTab = page.getByRole('tab', { name: /Cases/ });
          await storeDayCasesTab.waitFor();
          if ((await storeDayCasesTab.getAttribute('aria-selected')) !== 'true') {
            throw new Error(
              'Review Store Day cases opened the page without selecting its Cases tab'
            );
          }
          const businessDate = selectedSource?.business_date || '2026-10-01';
          const storeDayHeadingDate = new Intl.DateTimeFormat('en-US', {
            dateStyle: 'long',
            timeZone: 'UTC',
          }).format(new Date(`${businessDate}T00:00:00Z`));
          await page.getByText(demoStoreId, { exact: false }).first().waitFor();
          await page.getByText(storeDayHeadingDate, { exact: false }).first().waitFor();
        }
        if (
          process.env.UI_AUDIT_VERIFY_UNCHANGED_REAUDIT &&
          item.route.startsWith('/transactions/')
        ) {
          await page.getByRole('button', { name: 'Refresh audit errors' }).click();
          await page
            .getByText(
              'Reconciled 0 unmatched transaction(s); checked detail rules on 1 exception transaction(s). 0 case(s) created.',
              { exact: true }
            )
            .waitFor({ timeout: 5000 });
          const flagged = page.getByRole('region', { name: 'Why this transaction is flagged' });
          await flagged.waitFor({ state: 'visible', timeout: 5000 });
          const unchangedFindingLabel =
            selectedExceptionType === 'TENDER_NOT_FOUND'
              ? 'Tender not found'
              : selectedExceptionType === 'SKU_NOT_FOUND'
                ? 'Product not found'
                : displayCaseType;
          await flagged
            .getByText(unchangedFindingLabel, { exact: true })
            .waitFor({ timeout: 5000 });
          const unchangedSignoffLabel =
            selectedException?.close_impact === 'Yes'
              ? 'Holds audit completion'
              : 'Sign-off impact not assessed';
          await flagged
            .getByText(unchangedSignoffLabel, { exact: false })
            .waitFor({ timeout: 5000 });
          await flagged
            .getByText(`Open case ${selectedActivity?.case_number}`, { exact: true })
            .waitFor({ timeout: 5000 });
          await page.getByText('Transaction status · Exception', { exact: true }).waitFor({
            timeout: 5000,
          });
          if (
            !demoTransactionError ||
            apiCalls.filter((call) => call.startsWith('POST /api/reconcile/refresh-errors'))
              .length !== 1
          ) {
            throw new Error(
              'An unchanged Product finding was cleared or audit refresh was duplicated'
            );
          }
          await flagged.screenshot({
            path: path.join(OUTPUT, 'screens', 'unchanged-finding-after-reaudit.png'),
          });
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'transaction-after-unchanged-reaudit_desktop.png'),
            fullPage: true,
          });
          const openCaseReference = flagged.getByText(
            `Open case ${selectedActivity?.case_number}`,
            { exact: true }
          );
          const openCaseElement = await openCaseReference.evaluate((element) => ({
            tag: element.tagName,
            href: element.getAttribute('href'),
          }));
          if (openCaseElement.tag !== 'A' || !openCaseElement.href) {
            throw new Error(
              `The open case reference is not a navigable link: ${JSON.stringify(openCaseElement)}`
            );
          }
          await openCaseReference.click();
          await page.waitForURL((url) => url.pathname === `/cases/${selectedActivity?.case_id}`);
          const caseHero = page.locator('.case-hero');
          await caseHero
            .getByText(selectedActivity?.case_number || 'DEMO-CASE', {
              exact: false,
            })
            .waitFor();
          await caseHero.getByText('Open', { exact: true }).waitFor();
          if (selectedActivity?.scenario === 'tender_not_found-current-reference-statuses') {
            await page
              .getByText(
                /No conclusion was returned\. The system checked available records; a human still needs to review the recommendation\./
              )
              .waitFor();
            await page.getByText(/Recommendation disposition: Escalation\./).waitFor();
          }
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_HUB && item.route === '/agents') {
          await page.getByRole('heading', { name: 'Agents', exact: true }).waitFor();
          await page
            .getByText(
              'AI-assisted investigations are unavailable: IT Admin must configure the provider in deployment settings. Rule-based evidence checks remain active.',
              {
                exact: true,
              }
            )
            .waitFor();
          await page.getByRole('button', { name: 'All agents (7)' }).waitFor();
          await page
            .getByText(
              'Checks source readiness, human approval, and whether policy permits a recommendation.',
              { exact: true }
            )
            .waitFor();
          await page.getByText('Mark Awaiting Source Data', { exact: true }).waitFor();
          if (/request evidence|require evidence/i.test(await page.locator('body').innerText())) {
            throw new Error('The Agents hub still describes an evidence-request action');
          }
          const agentCards = page.locator('.ag-agent-list > .ag-agent-card');
          if ((await agentCards.count()) !== 7) {
            throw new Error('The Agents hub did not display the seven configured agent roles');
          }
          if (await page.getByText('No agents', { exact: true }).count()) {
            throw new Error('The Agents hub showed an empty state despite its configured agents');
          }
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_PROMPTS && item.route === '/agents') {
          // IT Admins manage prompt changes; Finance and Sales Auditors can inspect only.
          for (const [user, businessRole, label] of [
            ['it.admin', 'it', 'IT Admin'],
            ['finance.reviewer', 'finance', 'Finance'],
            ['sales.auditor', 'analyst', 'Sales Auditor'],
          ]) {
            activeUiAuditUser = user;
            activeUiAuditRole = businessRole;
            await page.reload();
            await page.getByText(label, { exact: true }).first().waitFor();
            await page.getByRole('tab', { name: 'Prompts' }).click();
            await page.getByRole('note').waitFor();
            await page
              .getByText('Test each candidate cause against retrieved evidence.', { exact: false })
              .waitFor();
            const readOnlyProposal = page.getByRole('button', {
              name: 'Propose a change to Investigation agent: standing instructions',
            });
            if (businessRole === 'it') {
              await readOnlyProposal.waitFor({ state: 'visible' });
            } else if (await readOnlyProposal.count()) {
              throw new Error(`${label} received an IT Admin prompt-change control`);
            }
          }

          activeUiAuditUser = 'it.admin';
          activeUiAuditRole = 'it';
          await page.reload();
          await page.getByText('IT Admin', { exact: true }).first().waitFor();
          await page.getByRole('tab', { name: 'Prompts' }).click();
          await page
            .getByRole('note')
            .getByText(/Prompt versions guide AI-generated case explanations/)
            .waitFor();
          await page
            .getByRole('button', {
              name: 'Propose a change to Investigation agent: standing instructions',
            })
            .click();
          const editor = page.getByRole('textbox', {
            name: 'Investigation agent: standing instructions text',
          });
          await editor.waitFor();
          const promptVersionLabel = page.locator('.pb-piece').first().locator('.pb-piece-title');
          await promptVersionLabel.waitFor();
          if (!(await promptVersionLabel.innerText()).includes('v1'))
            throw new Error('The initial prompt did not show active version 1');
          await page
            .getByText('Test each candidate cause against retrieved evidence.', { exact: false })
            .waitFor();
          const revisedPrompt =
            'Test each cause against source evidence. Keep uncertain findings inconclusive. Cite the records.';
          await editor.fill(revisedPrompt);
          await page
            .getByRole('textbox', { name: 'Reason for the change' })
            .fill('Tighten evidence wording for reviewers');
          await page.getByRole('button', { name: 'Submit for approval' }).click();
          await page
            .getByRole('region', {
              name: 'Proposed change to Investigation agent: standing instructions',
            })
            .waitFor();
          if (
            promptSaveSubmission?.text !== revisedPrompt ||
            promptSaveSubmission?.reason !== 'Tighten evidence wording for reviewers' ||
            uiAuditPromptActiveVersion !== 1 ||
            !(await page.getByRole('button', { name: 'Withdraw' }).count())
          ) {
            throw new Error('A prompt edit activated before a second IT Admin approved it');
          }

          activeUiAuditUser = 'it.admin.two';
          activeUiAuditRole = 'it';
          await page.reload();
          await page.getByRole('tab', { name: 'Prompts' }).click();
          const editReview = page.getByRole('region', {
            name: 'Proposed change to Investigation agent: standing instructions',
          });
          await editReview.waitFor();
          await page.getByRole('button', { name: 'Approve and activate' }).click();
          await page.reload();
          await page.getByRole('tab', { name: 'Prompts' }).click();
          if (
            !(await promptVersionLabel.innerText()).includes('v2') ||
            uiAuditPromptActiveVersion !== 2 ||
            uiAuditPromptPending !== null ||
            uiAuditPromptApprovalActor !== 'it.admin.two'
          )
            throw new Error('The second IT Admin did not activate prompt version 2');

          await page
            .getByRole('button', {
              name: 'History of Investigation agent: standing instructions',
            })
            .click();
          await page.getByRole('button', { name: 'View v1', exact: true }).click();
          await page
            .getByLabel('Text of version 1')
            .getByText(uiAuditPromptText, { exact: true })
            .waitFor();
          await page.getByRole('button', { name: 'Propose restoring v1', exact: true }).click();
          await page
            .getByRole('textbox', { name: 'Reason to restore v1' })
            .fill('Restore the shorter approved wording');
          await page.getByRole('button', { name: 'Submit for approval' }).click();
          await page
            .getByRole('region', {
              name: 'Proposed change to Investigation agent: standing instructions',
            })
            .waitFor();
          if (
            promptRestoreSubmission?.version !== 1 ||
            promptRestoreSubmission?.reason !== 'Restore the shorter approved wording' ||
            uiAuditPromptActiveVersion !== 2
          ) {
            throw new Error('A prompt restore changed the active version before approval');
          }

          activeUiAuditUser = 'it.admin';
          activeUiAuditRole = 'it';
          await page.reload();
          await page.getByRole('tab', { name: 'Prompts' }).click();
          await page
            .getByRole('region', {
              name: 'Proposed change to Investigation agent: standing instructions',
            })
            .waitFor();
          await page.getByRole('button', { name: 'Approve and activate' }).click();
          await page.reload();
          await page.getByRole('tab', { name: 'Prompts' }).click();
          if (!(await promptVersionLabel.innerText()).includes('v3'))
            throw new Error('The approved restore did not show active version 3');
          if (
            uiAuditPromptHistory.find((version) => version.version === 3)?.text !==
              uiAuditPromptText ||
            uiAuditPromptActiveVersion !== 3 ||
            uiAuditPromptApprovalActor !== 'it.admin' ||
            !apiCalls.some(
              (call) => call === 'POST /api/agent/prompts/investigator_system/proposals'
            ) ||
            !apiCalls.some(
              (call) => call === 'POST /api/agent/prompts/proposals/prompt-proposal-1/approve'
            )
          ) {
            throw new Error('Approved prompt restore did not create a new active history version');
          }
          await page
            .getByRole('button', {
              name: 'History of Investigation agent: standing instructions',
            })
            .click();
          await page.getByRole('region', { name: 'Version history' }).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-prompts-two-person-governance_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_AGENT_RATE_LIMIT_GUIDANCE === '1' && item.route === '/agents') {
          await page.getByRole('tab', { name: 'Observability' }).click();
          await page.getByText('Why runs failed', { exact: true }).waitFor();
          await page.getByRole('row', { name: 'Provider rate limit 1' }).waitFor();
          await page.getByRole('row', { name: 'Turn limit 1' }).waitFor();
          await page
            .getByText(/Rate limits affected 1 run of 2 failed runs\./, { exact: false })
            .waitFor();
          await page
            .getByText(/Have the IT Admin check provider quota, rate limits, and service health/)
            .waitFor();
          const failedRateLimitRun = page.getByRole('row').filter({ hasText: 'CASE-RATE-LIMIT' });
          if (!(await failedRateLimitRun.innerText()).includes('Failed')) {
            throw new Error('The recent rate-limited run was not shown as failed');
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-provider-rate-limit-guidance_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_RUN_HISTORY && item.route === '/agents') {
          if (role === 'analyst') {
            await page.getByText('Sales Auditor', { exact: true }).first().waitFor();
          }
          await page.getByRole('tab', { name: 'Observability' }).click();
          await page.getByText('DEMO-AGENT-NEWEST', { exact: true }).waitFor();
          await page.getByText('Showing 1 of 2 runs', { exact: true }).waitFor();
          const dailyRunsTable = page.getByRole('table').filter({
            has: page.getByRole('columnheader', { name: 'Business date' }),
          });
          await dailyRunsTable.getByRole('row', { name: '2026-12-05 2 0 2' }).waitFor();
          const evidenceToolTable = page.getByRole('table').filter({
            has: page.getByRole('columnheader', { name: 'Agent check' }),
          });
          await evidenceToolTable.getByRole('row', { name: 'Find transactions 2 0' }).waitFor();
          await evidenceToolTable.getByRole('row', { name: 'Check Product records 2 0' }).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-observability-daily-runs_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('button', { name: 'Load earlier runs', exact: true }).click();
          await page.getByText('DEMO-AGENT-EARLIER', { exact: true }).waitFor();
          await page.getByText('Showing 2 of 2 runs', { exact: true }).waitFor();
          if (
            (await page.getByText('DEMO-AGENT-NEWEST', { exact: true }).count()) !== 1 ||
            (await page.getByRole('button', { name: 'Load earlier runs', exact: true }).count()) !==
              0 ||
            !apiCalls.some(
              (call) =>
                call.startsWith('GET /api/agent/observability?') &&
                call.includes('offset=1') &&
                call.includes('limit=30')
            )
          )
            throw new Error(
              'Older agent history was not loaded once with the expected page offset'
            );
          await page.getByText('DEMO-AGENT-EARLIER', { exact: true }).click();
          await page
            .getByText('The POS line and Product snapshot support a missing Product finding.')
            .waitFor();
          await page.getByRole('link', { name: 'Open case evidence' }).waitFor();
          await page.getByRole('heading', { name: 'Agent steps (2)' }).waitFor();
          const trace = page.getByRole('table', { name: 'Agent steps' });
          await trace.getByRole('row', { name: /Find transactions/ }).waitFor();
          await trace.getByRole('row', { name: /Check Product records/ }).waitFor();
          await page.getByText('POS-RECORD-1', { exact: true }).waitFor();
          await page.getByText('PRODUCT-SNAPSHOT-4', { exact: true }).waitFor();
          const evidenceLink = page.getByRole('link', { name: 'Open case evidence' });
          if ((await evidenceLink.getAttribute('href')) !== '/cases/ui-audit-earlier-case#records')
            throw new Error('An older agent run did not link to its associated case evidence');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-run-history-trace_desktop.png'),
            fullPage: true,
          });
          await page
            .getByRole('dialog', { name: 'Agent run · DEMO-AGENT-EARLIER' })
            .press('Escape');
          await page
            .getByRole('dialog', { name: 'Agent run · DEMO-AGENT-EARLIER' })
            .waitFor({ state: 'detached' });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_MODE_BOUNDARY && item.route === '/agents') {
          await page.getByRole('tab', { name: 'Agents', exact: true }).click();
          await page
            .getByText(
              'AI-assisted investigations are unavailable: IT Admin must configure the provider in deployment settings. Rule-based evidence checks remain active.',
              { exact: true }
            )
            .waitFor();
          await page.getByText('Exact duplicate auto-resolution', { exact: true }).waitFor();
          await page
            .getByText('Duplicates stay in the human review queue.', { exact: true })
            .waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agents-mode-and-duplicate-boundary.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_SETTINGS === '1' && item.route === '/agents') {
          await page.getByRole('tab', { name: 'Settings', exact: true }).click();
          const duplicateSettings = page.getByRole('group', {
            name: 'Automatic duplicate handling',
          });
          const enabled = duplicateSettings.getByRole('checkbox', {
            name: 'Resolve exact duplicates automatically',
          });
          const dailyCap = duplicateSettings.getByLabel(/Most duplicate resolutions per day/);
          await enabled.waitFor({ state: 'visible' });
          if (!(await enabled.isChecked()) || (await dailyCap.inputValue()) !== '50') {
            throw new Error('The duplicate-action settings opened with unexpected initial values');
          }
          await enabled.click();
          await dailyCap.fill('25');
          await page.getByRole('button', { name: 'Save changes', exact: true }).click();
          await page.getByRole('heading', { name: 'Recent setting changes' }).waitFor();
          await page.getByText('Agent settings saved and audited.', { exact: true }).waitFor();
          if ((await page.locator('.toast-stack .toast').count()) !== 0) {
            throw new Error('Saving agent settings displayed an overlay success toast');
          }
          if (
            agentSettingsSubmission?.act_duplicate_enabled !== false ||
            agentSettingsSubmission?.act_daily_cap !== 25
          ) {
            throw new Error(
              `Unexpected duplicate settings payload: ${JSON.stringify(agentSettingsSubmission)}`
            );
          }
          await enabled.waitFor({ state: 'visible' });
          if ((await enabled.isChecked()) || (await dailyCap.inputValue()) !== '25') {
            throw new Error('The saved duplicate-action settings did not return in the page');
          }
          await page.getByText(/changed act daily cap from 50 to 25/).waitFor();
          await page.getByText(/changed act duplicate enabled from Yes to No/).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-duplicate-settings-saved_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('tab', { name: 'Agents', exact: true }).click();
          await page
            .getByText('Exact duplicate auto-resolution', { exact: true })
            .waitFor({ state: 'visible' });
          await page
            .getByText('Duplicates stay in the human review queue.', { exact: true })
            .waitFor({ state: 'visible' });
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              'agents-duplicate-boundary-after-change_desktop.png'
            ),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_TRACE && item.route === '/agents') {
          if (role === 'analyst') {
            await page.getByText('Sales Auditor', { exact: true }).first().waitFor();
          }
          await page.getByRole('tab', { name: 'Observability' }).click();
          await page.getByText('Run completion', { exact: true }).waitFor();
          await page
            .getByText('Run status; evidence checks tracked separately', { exact: true })
            .waitFor();
          await page.getByText('CASE-TRACE', { exact: true }).waitFor();
          if (await page.getByText('No runs yet', { exact: true }).count()) {
            throw new Error('The agent/model summary omitted a run shown in the recent-run table');
          }
          if (await page.getByText('No tool calls', { exact: true }).count()) {
            throw new Error('The evidence-tool summary omitted calls shown in the run trace');
          }
          for (const label of ['Investigation Agent', 'claude-sonnet-5-5', 'Read source record']) {
            await page.getByText(label, { exact: false }).first().waitFor();
          }
          const summaryRun = page.getByRole('row').filter({ hasText: 'CASE-TRACE' }).first();
          if (!(await summaryRun.innerText()).split(/\s+/).includes('3')) {
            throw new Error('Agent run summary did not count all three evidence-tool attempts');
          }
          if (!(await summaryRun.innerText()).includes('1 failed evidence check')) {
            throw new Error('The run list hid a failed evidence lookup');
          }
          await page.getByText('1 failed', { exact: true }).waitFor();
          await page.getByText('CASE-TRACE', { exact: true }).click();
          const trace = page.getByRole('table', { name: 'Agent steps' });
          await trace.waitFor();
          await page
            .getByText(
              'The transaction record and Product lookup were inspected, but the catalog result is partial and POS payload lookup failed.'
            )
            .waitFor();
          await page.getByRole('heading', { name: 'Agent steps (3)' }).waitFor();
          await page.getByRole('heading', { name: 'Source data gaps' }).waitFor();
          await page.getByText('Complete POS receipt payload', { exact: true }).waitFor();
          await page
            .getByText(
              /Unverified possibility: Product absence from applied snapshot\. The partial catalog result does not establish that the Product code is absent\./
            )
            .waitFor();
          await page.getByRole('link', { name: 'Open case evidence' }).waitFor();
          await page.getByText('POS-RECEIPT-44', { exact: true }).waitFor();
          await page.getByText('catalog-snapshot-7', { exact: true }).waitFor();
          if (
            !(await trace.getByRole('row', { name: /Find transactions/ }).innerText()).includes(
              'Case store and business date; Source system: POS'
            ) ||
            !(await trace.getByRole('row', { name: /Find transactions/ }).innerText()).includes(
              '1 record · Complete response'
            ) ||
            !(await trace.getByRole('row', { name: /Check Product records/ }).innerText()).includes(
              'Partial result'
            ) ||
            !(await trace.getByRole('row', { name: /Read source record/ }).innerText()).includes(
              'Source record ID: POS-RECEIPT-44'
            ) ||
            !(await trace.getByRole('row', { name: /Read source record/ }).innerText()).includes(
              'Lookup failed; no evidence was used.'
            )
          ) {
            throw new Error(
              'The agent run trace hid lookup scope, completeness, or failure status'
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-evidence-trace_desktop.png'),
            fullPage: true,
          });
          await page.getByRole('dialog', { name: 'Agent run · CASE-TRACE' }).press('Escape');
          await page
            .getByRole('dialog', { name: 'Agent run · CASE-TRACE' })
            .waitFor({ state: 'detached' });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_EVALUATION && item.route === '/agents') {
          if (role === 'analyst') {
            await page.getByText('Sales Auditor', { exact: true }).first().waitFor();
          }
          await page.getByRole('tab', { name: 'Evaluation' }).click();
          await page
            .getByText(
              'These results cover the selected period. AI assistance is unavailable now; earlier AI-assisted runs may still appear.',
              { exact: true }
            )
            .waitFor();
          await page
            .locator('.cc-kpi')
            .filter({ hasText: 'Accepted by people' })
            .getByText('40%', { exact: true })
            .waitFor();
          for (const sample of [
            '4 of 10 decisions',
            '1 of 2 decisions · small sample',
            '1 of 4 cases returned to review before work started',
            '2 of 2 decisions · small sample',
            '3 of 4 answers · small sample',
            '4 of 4 supported findings · small sample',
          ]) {
            await page.getByText(sample, { exact: true }).waitFor();
          }
          await page.getByText('Tender mismatch', { exact: true }).first().waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-evaluation-sample-sizes_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_TURN_LIMIT && item.route === '/agents') {
          if (role === 'analyst') {
            await page.getByText('Sales Auditor', { exact: true }).first().waitFor();
          }
          await page.getByRole('tab', { name: 'Observability' }).click();
          await page.getByText(/CASE-TURN-LIMIT/).waitFor();
          if (await page.getByText('No runs yet', { exact: true }).count())
            throw new Error('Agent summary tables omitted the run in the recent-run table');
          await page.getByText('CASE-TURN-LIMIT', { exact: true }).click();
          const failedRunDrawer = page.getByRole('dialog', { name: 'Agent run · CASE-TURN-LIMIT' });
          await failedRunDrawer
            .getByText(
              'Automatic investigation stopped before returning findings. The case remains open for review.',
              { exact: true }
            )
            .waitFor();
          if (await failedRunDrawer.getByText('Stopped: Max turns', { exact: true }).count())
            throw new Error('A provider attempt failure was presented as the overall run failure');
          await failedRunDrawer
            .getByText('Failure context · Initial investigation · IntegrityError', { exact: true })
            .waitFor();
          if (
            !(await failedRunDrawer.innerText()).includes(
              'Turns not recorded · Token usage not recorded'
            )
          )
            throw new Error(
              'An unmeasured failed run displayed fabricated zero usage or turn counts'
            );
          await failedRunDrawer
            .getByText('Agent reached its turn limit before submitting findings.', { exact: true })
            .waitFor();
          if (await page.getByText('ResultMessage', { exact: true }).count())
            throw new Error('The run drawer exposed the generic SDK error class to the reviewer');
          const attempts = page.getByRole('table', { name: 'Provider attempts' });
          if (
            !(await attempts.getByRole('row', { name: /Claude Agent SDK/ }).innerText()).includes(
              'Agent reached its turn limit before submitting findings.'
            )
          )
            throw new Error('The provider attempt did not retain its turn-limit outcome');
          const evidenceTrace = page.getByRole('table', { name: 'Agent steps' });
          await page.getByText('Agent steps (2)', { exact: true }).waitFor();
          if (
            (await evidenceTrace.getByRole('row', { name: /Find transactions/ }).count()) !== 1 ||
            (await evidenceTrace.getByRole('row', { name: /Check Product records/ }).count()) !== 1
          )
            throw new Error('The failure trace did not list both completed evidence lookups');
          if (
            !(
              await evidenceTrace.getByRole('row', { name: /Find transactions/ }).innerText()
            ).includes('Source system: POS') ||
            !(
              await evidenceTrace.getByRole('row', { name: /Check Product records/ }).innerText()
            ).includes('1 item code selected')
          )
            throw new Error(
              'The failure trace did not show the safe scope for each evidence lookup'
            );
          const traceColumns = await evidenceTrace.evaluate((table) => {
            const headers = Array.from(table.querySelectorAll('thead th'));
            const outcome = headers.find((header) => header.textContent?.trim() === 'Outcome');
            const outcomeBox = outcome?.getBoundingClientRect();
            return {
              outcomeWidth: outcomeBox?.width ?? 0,
              outcomeHeight: outcomeBox?.height ?? 0,
            };
          });
          if (traceColumns.outcomeWidth < 75 || traceColumns.outcomeHeight > 72)
            throw new Error(`Agent outcome column is cramped: ${JSON.stringify(traceColumns)}`);
          const reviewCase = page.getByRole('link', { name: 'Review case', exact: true });
          await reviewCase.waitFor();
          if ((await reviewCase.getAttribute('href')) !== `/cases/${demoCaseId}`)
            throw new Error('The failed run did not link back to its associated case');
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-turn-limit-recovery_desktop.png'),
            fullPage: false,
          });
          await reviewCase.click();
          await page.waitForURL((url) => url.pathname === `/cases/${demoCaseId}`);
          await page.getByRole('heading', { name: /Product not found/ }).waitFor();
          await page.getByText(/CASE-TURN-LIMIT/).waitFor();
          await page.getByRole('button', { name: /^Overview/ }).waitFor();
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'agent-turn-limit-case-recovery_desktop.png'),
            fullPage: true,
          });
        }
        if (process.env.UI_AUDIT_AUDITED_TOTALS_PREVIEW && item.route === '/exports') {
          const dataset = page.getByRole('radio', { name: /Audited totals/ });
          await dataset.waitFor();
          if ((await dataset.getAttribute('aria-checked')) !== 'true') await dataset.click();
          if ((await dataset.getAttribute('aria-checked')) !== 'true') {
            throw new Error('Finance could not select audited totals for export preview');
          }
          const destination = page.getByRole('combobox').first();
          await destination.waitFor();
          if (
            !(await destination.locator('option:checked').textContent()).includes('Finance system')
          ) {
            throw new Error('The export preview was not scoped to the Finance system');
          }
          const exportButton = page.getByRole('button', {
            name: 'Export audited totals',
            exact: true,
          });
          if (!(await exportButton.isDisabled())) {
            throw new Error('Audited totals were exportable before the user previewed them');
          }
          await page.getByRole('button', { name: 'Preview', exact: true }).click();
          await page.getByText('2 record(s) ready.', { exact: true }).waitFor();
          await page.getByText('Net Sales', { exact: true }).waitFor();
          if (!(await exportButton.isEnabled())) {
            throw new Error(
              'Finance could not export the totals after reviewing a nonempty preview'
            );
          }
          if (
            !auditedTotalsExportSubmission ||
            auditedTotalsExportSubmission.destination_id !== 'ui-audit-gl' ||
            auditedTotalsExportSubmission.dry_run !== true ||
            apiCalls.filter((call) => call === 'POST /api/exports/run').length !== 1
          ) {
            throw new Error(
              'The audited-totals preview did not preserve destination and dry-run scope'
            );
          }
          await page.screenshot({
            path: path.join(OUTPUT, 'screens', 'audited-totals-finance-preview.png'),
            fullPage: true,
          });
          await page
            .locator('.sd-section')
            .filter({ hasText: 'Net Sales' })
            .screenshot({
              path: path.join(OUTPUT, 'screens', 'audited-totals-preview-result.png'),
            });
          await page.getByRole('radio', { name: 'Current day only' }).click();
          if (!(await exportButton.isDisabled())) {
            throw new Error('Changing export scope left the previous preview eligible to export');
          }
        }
        if (process.env.UI_AUDIT_VERIFY_AGENT_ACTIVITY && item.route.startsWith('/cases/')) {
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          await page.getByRole('heading', { name: 'Timeline', exact: true }).waitFor();
          await page.getByText('Specialist routing plan', { exact: true }).first().waitFor();
          await page.getByText('Specialist agent run', { exact: true }).first().waitFor();
          await page
            .getByText('Agent unavailable; deterministic investigation remains active', {
              exact: false,
            })
            .first()
            .waitFor();
          await page.getByText('Evidence checks', { exact: true }).first().waitFor();
          const productCode =
            selectedSource?.transactions?.[0]?.lines?.[0]?.item_code ||
            selectedSource?.transactions?.[0]?.source_payload?.item_code;
          const activityText = await page.locator('.case-timeline').innerText();
          const lateProductEvidence =
            selectedActivity?.scenario === 'sku_not_found-reference-updated-after-case-detection';
          const hasProductEvidence = Boolean(productCode || demoFindings.length);
          const operatorReferenceScenario =
            /^(register|cashier)-not-found-(pos-id-absent-from-active-references|with-no-evidence)$/.test(
              selectedActivity?.scenario || ''
            );
          if (operatorReferenceScenario) {
            const noSourceEvidence = selectedActivity.scenario.endsWith('with-no-evidence');
            const referenceLookups = await page
              .locator('.case-timeline')
              .getByText('Lookup register cashier references', { exact: false })
              .count();
            if (!referenceLookups) {
              throw new Error('The case timeline omitted the Register/Cashier reference lookup');
            }
            if (noSourceEvidence) {
              if (
                demoEvidenceFallback?.hypotheses?.length ||
                !activityText.includes('No cause was found')
              ) {
                throw new Error('The no-evidence Register/Cashier case asserted a cause');
              }
              if (!activityText.includes('Not applicable')) {
                throw new Error(
                  'The Register/Cashier lookup was not marked inapplicable without transactions'
                );
              }
            } else {
              const supportedCause = selectedEvaluationScenario?.expected_supported?.find((cause) =>
                /ID not present in the active .* references/.test(cause)
              );
              if (
                !supportedCause ||
                !demoEvidenceFallback?.hypotheses?.some(
                  (hypothesis) =>
                    hypothesis.cause === supportedCause && hypothesis.verdict === 'supported'
                )
              ) {
                throw new Error(
                  'The POS-supplied operator ID was not supported by source/reference evidence'
                );
              }
              await page.getByText(supportedCause, { exact: false }).first().waitFor();
              if (!activityText.includes('Get source record')) {
                throw new Error(
                  'The supported operator finding did not include its POS source lookup'
                );
              }
              if (!activityText.includes('mapping is incorrect')) {
                throw new Error(
                  'The unresolved mapping hypothesis was not retained as inconclusive'
                );
              }
            }
          } else if (lateProductEvidence) {
            await page
              .getByText(/Product exists now; sale-date availability is unverified/i)
              .first()
              .waitFor();
            if (!activityText.includes('after the case was raised')) {
              throw new Error(
                'The timeline omitted the Product update timing relative to the case'
              );
            }
            if (
              activityText.includes(
                'Evidence supports Product code absent from applied product snapshot'
              )
            ) {
              throw new Error(
                'The timeline claimed historical Product absence from a later lookup'
              );
            }
          } else if (
            hasProductEvidence &&
            selectedActivity?.scenario === 'sku_not_found-pos-code-absent-from-applied-catalog'
          ) {
            await page
              .getByText(/Current evidence conflicts with the historical Product finding/)
              .waitFor();
            await page
              .getByText(
                /Treat Product absence as unverified; confirm the receipt and approved mapping/
              )
              .waitFor();
            const caseText = await page.locator('.case-workspace').innerText();
            if (
              !caseText.includes('POS source code SKU-NEW') ||
              !caseText.includes('transaction Product code D335774F58F-SKU-NEW')
            ) {
              throw new Error(
                'The current Product mismatch review did not retain the source-to-transaction code conflict'
              );
            }
          } else if (hasProductEvidence) {
            await page
              .getByText(/Evidence supports Product code absent from applied product snapshot/i)
              .first()
              .waitFor();
          } else {
            if (
              !activityText.includes(
                'Agent unavailable; deterministic investigation remains active'
              ) ||
              !activityText.includes('No structured finding returned; fallback review ran.')
            ) {
              throw new Error(
                'The no-evidence case did not explain the unavailable specialist and deterministic fallback'
              );
            }
            if (
              activityText.includes(
                'Evidence supports Product code absent from applied product snapshot'
              )
            ) {
              throw new Error('The agent inferred Product absence without a transaction code');
            }
            if (!activityText.includes('Not applicable')) {
              throw new Error(
                'The Product lookup was not shown as unavailable without a reported code'
              );
            }
          }
          if (productCode && selectedExceptionType === 'SKU_NOT_FOUND') {
            await page.getByText(productCode, { exact: false }).last().waitFor();
            if (!lateProductEvidence) {
              await page
                .getByText('Not found in applied snapshot', { exact: false })
                .first()
                .waitFor();
            } else {
              await page.getByText('Product table lookup', { exact: false }).first().waitFor();
            }
          }
        }
        if (process.env.UI_AUDIT_RERUN_INVESTIGATION && item.route.startsWith('/cases/')) {
          await page.getByRole('button', { name: 'Re-run investigation', exact: true }).click();
          await page
            .getByText(
              'Investigation run recorded. Check Activity & notes for its result and any evidence gaps.'
            )
            .waitFor({ timeout: 5000 });
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          await page
            .getByText(
              'Investigation run recorded; evidence checks and specialist findings refreshed.',
              { exact: true }
            )
            .waitFor({ timeout: 5000 });
          const activityTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Activity & notes' });
          const recordsTab = page
            .locator('.case-tabs button')
            .filter({ hasText: 'Records & evidence' });
          if (
            (await activityTab.getAttribute('aria-pressed')) !== 'true' ||
            !(await activityTab.evaluate((element) => element.classList.contains('on'))) ||
            (await recordsTab.getAttribute('aria-pressed')) === 'true' ||
            (await recordsTab.evaluate((element) => element.classList.contains('on')))
          )
            throw new Error(
              'The investigation result appeared under a tab other than Activity & notes'
            );
          const recentEvents = page.locator('.case-timeline > li');
          const latestRunEvent = await recentEvents.nth(0).innerText();
          if (!/Recommendation recorded|Investigation completed/.test(latestRunEvent))
            throw new Error('The rerun has no visible completion or recommendation activity');
          const rerunEvidence = recentEvents.nth(1);
          await rerunEvidence
            .getByText('Evidence recheck · Completed', { exact: false })
            .waitFor({ timeout: 5000 });
          await rerunEvidence
            .getByText(selectedTransaction?.source_record_id, { exact: false })
            .first()
            .waitFor({ timeout: 5000 });
          if (process.env.UI_AUDIT_VERIFIED_PRODUCT_SOURCE === '1') {
            await rerunEvidence
              .getByText(/Evidence supports Product code absent from applied product snapshot/)
              .waitFor({ timeout: 5000 });
          } else if (
            selectedActivity?.scenario === 'sku_not_found-reference-updated-after-case-detection'
          ) {
            await rerunEvidence
              .getByText(/Product exists now; sale-date availability is unverified/)
              .waitFor({ timeout: 5000 });
            await rerunEvidence.getByText(/effective-date history not recorded/i).waitFor({
              timeout: 5000,
            });
          } else {
            await rerunEvidence.getByText(/historical, needs recheck/).waitFor({ timeout: 5000 });
            await page
              .getByText(/Treat Product absence as unverified.*review the linked POS record/i)
              .waitFor({ timeout: 5000 });
            if (
              (await page.getByRole('link', { name: 'Propose Product correction' }).count()) > 0 ||
              (await page.getByRole('link', { name: 'Open Product batch upload' }).count()) > 0
            ) {
              throw new Error(
                'The rerun offered Product remedies without verified POS code evidence'
              );
            }
          }
          if (
            apiCalls.filter((call) => call === `POST /api/cases/${demoCaseId}/investigate`)
              .length !== 1 ||
            !investigationRunRecorded
          ) {
            throw new Error('Re-run investigation did not create a visible case activity entry');
          }
        }
        if (process.env.UI_AUDIT_CASE_NOTE === '1' && item.route.startsWith('/cases/')) {
          const noteBody = 'Store contact reviewed the receipt and confirmed the Product code.';
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          await page.getByRole('textbox', { name: 'Note' }).fill(noteBody);
          await page.getByRole('button', { name: 'Add', exact: true }).click();
          const savedNote = page.locator('.case-note').filter({ hasText: noteBody }).first();
          await savedNote.waitFor({ timeout: 5000 });
          await savedNote.getByText(activeUiAuditUser, { exact: true }).waitFor({ timeout: 5000 });
          if (
            caseNoteSubmission?.body !== noteBody ||
            apiCalls.filter((call) => call === `POST /api/cases/${demoCaseId}/notes`).length !==
              1 ||
            (await page.getByRole('textbox', { name: 'Note' }).inputValue()) !== ''
          ) {
            throw new Error(
              'The saved case note did not retain its author/body or clear the editor'
            );
          }
        }
        if (item.route === '/ledger') {
          if (await page.getByRole('link', { name: 'General Ledger View' }).count())
            throw new Error('The retired Ledger screen remained in Sales Audit navigation');
          const exportsScreen = registry.find((screen) => screen.path === '/exports');
          if (exportsScreen?.allowed) {
            await page.getByRole('heading', { name: 'Exports' }).waitFor();
          } else if (!(await page.getByText("You don't have access to Exports").count())) {
            throw new Error('The legacy Exports route did not show the expected role restriction');
          }
        }
        if (adminVisibilityFlow && item.route === '/settings/admin') {
          await page.getByRole('heading', { name: 'Admin', exact: true }).first().waitFor();
          const protectedScreen = page.getByRole('switch', { name: 'Admin' });
          if (!(await protectedScreen.isDisabled()))
            throw new Error('The Admin screen was not protected from visibility changes');
          const workspace = page.getByRole('switch', { name: 'Workspace module' });
          await workspace.click();
          if ((await workspace.getAttribute('aria-checked')) !== 'false')
            throw new Error('The Workspace module did not switch off');
          const saveBar = page.getByRole('region', { name: 'Unsaved changes' });
          await saveBar.waitFor();
          const saveButton = saveBar.getByRole('button', { name: 'Save changes' });
          if (!(await saveButton.isDisabled()))
            throw new Error('Admin visibility saved without a reason');
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0')
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'admin-visibility-unsaved_desktop.png'),
              fullPage: true,
            });
          const reason = 'Simplify navigation for the pilot team';
          await saveBar.getByRole('textbox', { name: 'Reason for change' }).fill(reason);
          await saveButton.click();
          await saveBar.waitFor({ state: 'detached' });
          const hiddenPagesMetric = page.locator('.cc-kpi').filter({ hasText: 'Pages hidden' });
          await hiddenPagesMetric.getByText('3', { exact: true }).waitFor();
          if (await page.getByText('Unsaved', { exact: true }).count())
            throw new Error('Saved Admin visibility changes still appear unsaved');
          if (
            adminVisibilitySubmission?.reason !== reason ||
            !['guided-tasks', 'actions', 'cases'].every((key) =>
              adminVisibilitySubmission.hidden?.includes(key)
            )
          )
            throw new Error(
              `Admin visibility save was incomplete: ${JSON.stringify(adminVisibilitySubmission)}`
            );
          if (process.env.UI_AUDIT_SCREENSHOTS !== '0')
            await page.screenshot({
              path: path.join(OUTPUT, 'screens', 'admin-visibility-saved_desktop.png'),
              fullPage: true,
            });
        }
        if (
          process.env.UI_AUDIT_OPEN_REGISTER_EVENT &&
          !process.env.UI_AUDIT_REGISTER_EVENT_CORRECTION &&
          !process.env.UI_AUDIT_REGISTER_EVENT_REVIEW &&
          item.route === '/register-events' &&
          demoRegisterEvent
        ) {
          const row = page.getByRole('row').filter({ hasText: demoStoreId }).first();
          await row.click();
          await page.getByText(`${demoStoreId} · R1 · ${selectedSource.business_date}`).waitFor();
          const eventLabel =
            {
              paid_in: 'Paid in',
              paid_out: 'Paid out',
              no_sale: 'No-sale',
              post_void: 'Post-void',
            }[demoRegisterEvent.event_type] || demoRegisterEvent.event_type;
          await page.getByText(eventLabel, { exact: false }).first().waitFor();
          for (const event of demoRegisterEvents) {
            await page
              .getByText(`POS transaction number ${event.transaction_number}`, { exact: false })
              .waitFor();
          }
        }
        if (item.route === '/register-events' && !demoRegisterEvent) {
          const importsLink = page.getByRole('link', { name: 'Open Imports', exact: true });
          await importsLink.waitFor({ timeout: 5000 });
          if ((await importsLink.getAttribute('href')) !== '/imports') {
            throw new Error('The empty Register Events view does not link to Imports');
          }
          if (process.env.UI_AUDIT_CLICK_REGISTER_IMPORTS === '1') {
            if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
              await page.screenshot({
                path: path.join(OUTPUT, 'screens', 'register-events-empty_desktop.png'),
                fullPage: true,
              });
            }
            await importsLink.click();
            await page.waitForURL('**/imports', { timeout: 5000 });
            await page.getByRole('heading', { name: 'Imports', exact: true }).waitFor({
              timeout: 5000,
            });
            if (process.env.UI_AUDIT_SCREENSHOTS !== '0') {
              await page.screenshot({
                path: path.join(OUTPUT, 'screens', 'imports-recovery-destination_desktop.png'),
                fullPage: true,
              });
            }
          }
        }
        if (process.env.UI_AUDIT_SCROLL_TO) {
          const heading = page
            .getByRole('heading', { name: process.env.UI_AUDIT_SCROLL_TO, exact: true })
            .first();
          if (await heading.count()) {
            await heading.scrollIntoViewIfNeeded({ timeout: 5000 });
          } else {
            await page
              .getByText(process.env.UI_AUDIT_SCROLL_TO, { exact: true })
              .first()
              .scrollIntoViewIfNeeded({ timeout: 5000 });
          }
        }
        if (process.env.UI_AUDIT_VERIFY_EFFECTIVE_RULE && item.route === '/settings/controls') {
          await page.getByRole('tab', { name: 'Transaction rules' }).click();
          await page.getByRole('columnheader', { name: 'Effective window' }).waitFor();
          const ruleRow = page.getByRole('row', { name: /Seasonal high-value sale/ });
          await ruleRow.getByText('2026-11-01 – 2026-11-30', { exact: true }).waitFor();
          await ruleRow.getByText('Active', { exact: true }).waitFor();
          await ruleRow.getByText('Revision 2', { exact: true }).waitFor();
          await ruleRow.getByText('Release 8', { exact: true }).waitFor();
          if (await ruleRow.getByRole('button').count()) {
            throw new Error('The Sales Audit screen exposed an action to change the approved rule');
          }
        }
        if (process.env.UI_AUDIT_SCROLL_MAIN_TO_END === '1') {
          await page.locator('#main-content').evaluate((element) => {
            element.scrollTop = element.scrollHeight;
          });
        }
        if (storeDayAuditFailedAudit && item.route.startsWith('/store-days/')) {
          const reconcileButton = page.getByRole('button', {
            name: 'Run sales & source reconciliation',
          });
          await reconcileButton.waitFor();
          if (!(await reconcileButton.isDisabled())) {
            throw new Error('Failed audit state left sales/source reconciliation enabled');
          }
          if (!(await reconcileButton.getAttribute('title'))?.includes('last audit job failed')) {
            throw new Error('Disabled reconciliation action omitted the audit failure reason');
          }
          const healthLink = page.getByRole('note').getByRole('link', {
            name: 'Open System Health',
          });
          if ((await healthLink.getAttribute('href')) !== '/diagnostics/health') {
            throw new Error('Failed audit guidance omitted the System Health route');
          }
          if (apiCalls.some((call) => call.startsWith('POST /api/reconcile/refresh-errors'))) {
            throw new Error('Failed audit state submitted a reconciliation request');
          }
        }
        if (deferredAiReviewAudit && item.route.startsWith('/cases/')) {
          await page.locator('.case-tabs button').filter({ hasText: 'Activity & notes' }).click();
          const timelineEvent = page
            .locator('.case-timeline > li')
            .filter({ hasText: 'AI review deferred' });
          await timelineEvent.waitFor();
          await timelineEvent.getByText(/automatic batch hit a provider rate limit/i).waitFor();
          await timelineEvent.getByText(/Deterministic checks remained active/i).waitFor();
          await timelineEvent
            .getByText(/rerun its investigation after provider recovery/i)
            .waitFor();
        }
        const layout = await page.evaluate(() => ({
          width: window.innerWidth,
          bodyFontFamily: getComputedStyle(document.body).fontFamily,
          documentWidth: document.documentElement.scrollWidth,
          bodyWidth: document.body.scrollWidth,
          mainWidth: document.querySelector('main')?.scrollWidth ?? null,
          h1: [...document.querySelectorAll('h1')].map((el) => el.innerText.trim()).filter(Boolean),
          title: document.title,
          caseTabs: [...document.querySelectorAll('.case-tabs button')].map((button) => ({
            label: button.innerText.trim().replace(/\s+/g, ' '),
            selected: button.getAttribute('aria-pressed') === 'true',
            styledSelected: button.classList.contains('on'),
          })),
          sectionTabs: [...document.querySelectorAll('.cc-tabs [role="tab"]')].map((tab) => ({
            label: tab.textContent?.trim().replace(/\s+/g, ' '),
            selected: tab.getAttribute('aria-selected') === 'true',
            styledSelected: tab.classList.contains('on'),
          })),
          buttonCount: document.querySelectorAll('button').length,
          inputCount: document.querySelectorAll('input,select,textarea').length,
          linkCount: document.querySelectorAll('a[href]').length,
          tableOverflowHints: [...document.querySelectorAll('.data-table-overflow-hint')].map(
            (element) => element.textContent.trim()
          ),
          queueLayout: (() => {
            const table = document.querySelector('.ac-queue');
            const header = table?.querySelector('thead');
            const row = table?.querySelector('tbody tr.ac-row');
            return table
              ? {
                  tableDisplay: getComputedStyle(table).display,
                  headerDisplay: header ? getComputedStyle(header).display : null,
                  rowDisplay: row ? getComputedStyle(row).display : null,
                  evidenceLabel:
                    table.querySelector('[data-label="Evidence"]')?.getAttribute('data-label') ??
                    null,
                }
              : null;
          })(),
          bodyText: document.body.innerText.slice(0, 3000),
        }));
        if (/^\s*['"]?Times New Roman['"]?\s*$/i.test(layout.bodyFontFamily)) {
          throw new Error(
            `The page fell back to the browser's default serif font: ${layout.bodyFontFamily}`
          );
        }
        if (
          item.route.startsWith('/cases/') &&
          layout.caseTabs.some((tab) => tab.selected !== tab.styledSelected)
        ) {
          throw new Error('Case tab accessibility state and visual selected state do not match');
        }
        if (
          process.env.UI_AUDIT_ASSERT_NO_TABLE_OVERFLOW === '1' &&
          layout.tableOverflowHints.length > 0
        ) {
          throw new Error(
            `Desktop tables require horizontal scrolling: ${layout.tableOverflowHints.join('; ')}`
          );
        }
        if (
          process.env.UI_AUDIT_VERIFY_IMPORT_SOURCE_TABLE === '1' &&
          item.route === '/imports' &&
          viewport.name === 'desktop'
        ) {
          const sourceTable = page.locator('.imports-source-table');
          await sourceTable.getByRole('columnheader', { name: 'Quarantined' }).waitFor();
          for (const heading of [
            'Accept data',
            'Nightly batch',
            'Manual sync / upload',
            'Require Day Close',
            'Expected POS deliveries',
            'Last delivery',
            'Quarantined',
          ]) {
            await sourceTable.getByRole('columnheader', { name: heading }).waitFor();
          }
          await sourceTable.getByRole('switch', { name: 'Accept data for POS' }).waitFor();
          await sourceTable.getByRole('switch', { name: 'Nightly batch for POS' }).waitFor();
          await sourceTable.getByRole('switch', { name: 'Manual sync / upload for POS' }).waitFor();
          await sourceTable.getByRole('switch', { name: 'Require POS Day Close marker' }).waitFor();
          await sourceTable.getByLabel('Expected POS delivery count').waitFor();
          await sourceTable.getByLabel('POS delivery mode').waitFor();
          await sourceTable.getByLabel('POS polling interval in minutes').waitFor();
          await sourceTable.getByText('2', { exact: true }).waitFor();
          await page.getByRole('button', { name: 'Add store' }).waitFor();
          if (await sourceTable.locator('.data-table-overflow-hint').count()) {
            throw new Error('The desktop source configuration table requires horizontal scrolling');
          }
        }
        if (
          process.env.UI_AUDIT_SCREENSHOTS !== '0' &&
          !(
            process.env.UI_AUDIT_CLICK_REGISTER_IMPORTS === '1' && item.route === '/register-events'
          )
        ) {
          await page.screenshot({
            path: path.join(
              OUTPUT,
              'screens',
              `${item.route === '/' ? 'home' : item.route.replaceAll('/', '_').slice(1)}_${viewport.name}.png`
            ),
            fullPage: true,
          });
        }
        if (
          healthReadinessBlocked &&
          item.route === '/diagnostics/health' &&
          viewport.name === 'desktop'
        ) {
          await page.getByRole('link', { name: 'Refresh approved policy' }).click();
          await page.waitForURL('**/settings/integrations');
          await page
            .getByText(/Nimbus reads approved Sales Audit rules from Ontology Studio/)
            .waitFor();
          await page.getByText('Ontology policy').waitFor();
          await page.getByRole('button', { name: 'Refresh approved policy' }).waitFor();
          if (
            apiCalls.some(
              (call) =>
                call.startsWith('POST /api/ontology/') || call.startsWith('POST /api/rules/')
            )
          )
            throw new Error(
              'Opening policy status unexpectedly attempted to author or publish rules'
            );
          await page.goBack({ waitUntil: 'domcontentloaded' });
          await page.waitForURL('**/diagnostics/health**');
        }
        await Promise.all(consoleArgumentCaptures);
        entry.viewports[viewport.name] = {
          finalUrl: new URL(page.url()).pathname + new URL(page.url()).search,
          responseStatus,
          ...layout,
          horizontalOverflow: layout.documentWidth > viewport.width + 1,
          errors: [...pathErrors],
        };
      } catch (error) {
        const debugText = await page
          .evaluate(() => document.body.innerText.slice(0, 5000))
          .catch(() => '');
        entry.viewports[viewport.name] = {
          responseStatus,
          bodyText: debugText,
          errors: [...pathErrors, error.stack || error.message],
        };
      }
    }
    entry.apiCalls = [...new Set(apiCalls)];
    report.push(entry);
    const states = Object.entries(entry.viewports)
      .map(
        ([name, v]) =>
          `${name}:${v.responseStatus ?? 'ERR'}${v.horizontalOverflow ? ':overflow' : ''}${v.errors?.length ? `:errors=${v.errors.length}` : ''}`
      )
      .join(' ');
    console.log(`${item.route}\t${states}\t${(entry.viewports.desktop?.h1 || []).join(' | ')}`);
    await page.close();
  }
  fs.writeFileSync(
    path.join(OUTPUT, 'route-audit.json'),
    JSON.stringify(
      { baseUrl: BASE, routeCount: routes.length, registry, routes: report },
      null,
      2
    ) + '\n'
  );
  await browser.close();
  const summary = report.reduce((acc, r) => {
    for (const [viewport, result] of Object.entries(r.viewports)) {
      acc[viewport] ||= { routes: 0, overflows: 0, errors: 0, badHttp: 0 };
      acc[viewport].routes += 1;
      acc[viewport].overflows += Number(Boolean(result.horizontalOverflow));
      acc[viewport].errors += result.errors?.length || 0;
      acc[viewport].badHttp += Number((result.responseStatus ?? 0) >= 400);
    }
    return acc;
  }, {});
  console.log('SUMMARY', JSON.stringify({ routeCount: routes.length, summary }));
  const failed =
    Object.values(summary).some(
      (viewport) => viewport.errors > 0 || viewport.badHttp > 0 || viewport.overflows > 0
    ) ||
    (process.env.UI_AUDIT_VERIFY_INDEPENDENT_TRANSACTION_FINDINGS === '1' &&
      !independentTransactionFindingsFlowExercised) ||
    (validSaleLifecycleFlow && !validSaleLifecycleFlowExercised) ||
    (automatedCloseFixture && !automatedCloseFlowExercised) ||
    (process.env.UI_AUDIT_VERIFY_STORE_DAY_SOURCE_INTAKE === '1' && !sourceIntakeFlowExercised) ||
    (process.env.UI_AUDIT_AGENT_PROPOSALS === '1' && !agentProposalFlowExercised) ||
    (process.env.UI_AUDIT_SUBMIT_AGENT_PROPOSAL_APPROVAL === '1' &&
      !agentProposalApprovalFlowExercised);
  if (
    process.env.UI_AUDIT_VERIFY_INDEPENDENT_TRANSACTION_FINDINGS === '1' &&
    !independentTransactionFindingsFlowExercised
  ) {
    console.error(
      'The independent transaction-findings assertion did not run on transaction detail'
    );
  }
  if (validSaleLifecycleFlow && !validSaleLifecycleFlowExercised) {
    console.error('The valid-sale lifecycle assertion did not reach its linked Store Day totals');
  }
  if (automatedCloseFixture && !automatedCloseFlowExercised) {
    console.error('The automatic-close assertion did not inspect the Store Day closure evidence');
  }
  if (process.env.UI_AUDIT_VERIFY_STORE_DAY_SOURCE_INTAKE === '1' && !sourceIntakeFlowExercised) {
    console.error('The source-intake assertion did not inspect the Store Day source controls');
  }
  if (process.env.UI_AUDIT_AGENT_PROPOSALS === '1' && !agentProposalFlowExercised) {
    console.error(
      'The agent-proposal assertion did not inspect the Finance proposal evidence table'
    );
  }
  if (
    process.env.UI_AUDIT_SUBMIT_AGENT_PROPOSAL_APPROVAL === '1' &&
    !agentProposalApprovalFlowExercised
  ) {
    console.error('The agent-proposal approval assertion did not verify the recorded decision');
  }
  if (failed) process.exitCode = 1;
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
