import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { Suspense } from 'react';
import userEvent from '@testing-library/user-event';
import {
  CaseReviewFocus,
  caseReviewFocus,
  caseReviewFocuses,
} from '@/components/cases/CaseReviewFocus';
import CaseDetailPage, {
  appliedSnapshotAbsenceRevision,
  recommendationTimelineEvidence,
  groupRepeatedFindings,
  groupAgentHypotheses,
  fullFindingRationale,
  conciseAgentObservation,
  agentRunSummary,
  agentObservationEvidenceTypes,
  groupAgentEvidenceObservations,
  agentRunNoResultMessage,
  citedEvidenceType,
  evidenceAgentLabel,
  evidenceSourceRecordSummary,
  conciseEvidenceRequirement,
  canApproveRecommendation,
  canReviewClearedRule,
  exceptionFamilyLabel,
  findingVariant,
  isEvidenceCoverageSummary,
  isConfiguredRuleCleared,
  hasPriorInvestigation,
  hasMissingAgentRecordCounts,
  latestAgentRunFailureSummary,
  latestAgentRunHasNoResult,
  latestProductCatalogChecks,
  latestProductSourceChecks,
  specialistDisagreements,
  specialistInconclusiveFindings,
  specialistFallback,
  specialistStatusLabel,
  specialistDisplayName,
  specialistPlanGuidance,
  agentStepOutcome,
  agentStepLabel,
  agentLookupInputDetail,
  sharedAgentLookupScope,
  storeReferenceLookupSummary,
  registerCashierLookupSummary,
  tenderReferenceLookupSummary,
  taxReferenceLookupSummary,
  transactionDetailLookupSummaries,
  caseHeaderTitle,
} from '@/app/cases/[id]/page';
import {
  caseTimelineDescription,
  caseTimelineEventDescription,
  caseTimelineEventTitle,
} from '@/lib/caseTimeline';
import { apiFailure, calls, ME, renderAs, WithHeaders } from '@/test/utils';
import type { Routes } from '@/test/utils';
import type { EvidenceItem, TimelineItem } from '@/lib/api';

describe('recommendation evidence run ownership', () => {
  const timelineEvent = (
    id: string,
    seq: number,
    kind: 'routing_plan' | 'specialist_run' | 'agent_run',
    cause?: string,
    citedId?: string
  ) =>
    ({
      id,
      seq,
      event_type: kind,
      actor: 'investigation-agent',
      description: id,
      created_at: '2026-12-01T10:00:00Z',
      specialist_activity:
        kind === 'routing_plan'
          ? {
              kind,
              selected: [],
              deferred_exception_types: [],
              deferred_specialist_reviews: [],
            }
          : {
              kind,
              specialist: 'Product agent',
              exception_types: ['SKU_NOT_FOUND'],
              status: 'Completed',
              summary: id,
              hypotheses:
                cause && citedId
                  ? [{ cause, verdict: 'supported', reasoning: 'Checked', cited_ids: [citedId] }]
                  : [],
              contradictions: [],
              missing_evidence: [],
            },
    }) as TimelineItem;

  it('keeps same-cause citations scoped to the recommendation investigation', () => {
    const timeline = [
      timelineEvent('current-run', 4, 'agent_run'),
      timelineEvent('current-specialist', 3, 'specialist_run', 'Product absent', 'current-source'),
      timelineEvent('current-plan', 2, 'routing_plan'),
      timelineEvent('old-run', 1, 'agent_run', 'Product absent', 'stale-source'),
    ];

    const currentEvidence = recommendationTimelineEvidence(timeline, 'current-run');
    const citedIds = currentEvidence.flatMap((event) =>
      event.specialist_activity?.kind === 'routing_plan'
        ? []
        : (event.specialist_activity?.hypotheses
            .filter((hypothesis) => hypothesis.cause === 'Product absent')
            .flatMap((hypothesis) => hypothesis.cited_ids) ?? [])
    );

    expect(currentEvidence.map((event) => event.id)).toEqual(['current-specialist', 'current-run']);
    expect(citedIds).toEqual(['current-source']);
    expect(recommendationTimelineEvidence(timeline, 'missing-run')).toEqual([]);
  });

  it('finds evidence by the investigation ID recorded on its completion event', () => {
    const timeline = [
      timelineEvent('old-plan', 1, 'routing_plan'),
      timelineEvent('old-run', 2, 'specialist_run', 'Product absent', 'stale-source'),
      {
        ...timelineEvent('old-complete', 3, 'agent_run'),
        event_type: 'INVESTIGATION_COMPLETED',
        investigation_id: 'investigation-old',
        specialist_activity: undefined,
      } as TimelineItem,
      timelineEvent('current-plan', 4, 'routing_plan'),
      timelineEvent(
        'current-specialist',
        5,
        'specialist_run',
        'Product exists now',
        'current-catalog'
      ),
      {
        ...timelineEvent('current-complete', 6, 'agent_run'),
        event_type: 'INVESTIGATION_COMPLETED',
        investigation_id: 'investigation-current',
        agent_run_id: 'current-run',
        specialist_activity: undefined,
      } as TimelineItem,
    ];

    expect(
      recommendationTimelineEvidence(timeline, 'investigation-current').map((event) => event.id)
    ).toEqual(['current-specialist']);
  });
});

describe('repeated agent findings', () => {
  it('groups identical conclusions and retains the latest finding record', () => {
    const grouped = groupRepeatedFindings([
      {
        id: 'older',
        investigation_id: 'run-1',
        created_at: '2026-12-01T10:00:00Z',
        conclusion: ' Product absent from current catalog ',
        finding_type: 'Supported Finding',
        confidence: 'Medium',
      },
      {
        id: 'newer',
        investigation_id: 'run-2',
        created_at: '2026-12-02T10:00:00Z',
        conclusion: 'product   absent from current catalog',
        finding_type: 'Supported Finding',
        confidence: 'High',
      },
    ]);

    expect(grouped).toHaveLength(1);
    expect(grouped[0]).toMatchObject({ count: 2, finding: { id: 'newer' } });
  });
});

describe('agent evidence observations', () => {
  it('shows the first two evidence sentences within the observation length limit', () => {
    expect(
      conciseAgentObservation(
        'POS code was SKU-NEW. The historical catalog snapshot is unavailable. Confirm the approved mapping before changing the transaction.'
      )
    ).toBe('POS code was SKU-NEW. The historical catalog snapshot is unavailable.');
    expect(conciseAgentObservation(' '.repeat(400))).toBe('');
    expect(conciseAgentObservation('A'.repeat(400))).toHaveLength(260);
    expect(conciseAgentObservation('A'.repeat(400))).toMatch(/…$/);
  });

  it('groups same-verdict agent observations while preserving disagreements and citations', () => {
    const evidence = [
      {
        id: 'product-evidence',
        evidence_type: 'Product table',
        status: 'Complete',
        source_system: 'Product table',
        retrieved_at: '2026-12-08T10:00:00Z',
        source_record_ids: [],
        findings: [
          {
            cause: 'Product missing from the Product table',
            verdict: 'inconclusive' as const,
            observation: 'The current snapshot does not establish sale-date status.',
            cited_ids: ['POS-1', 'CATALOG-1'],
            producer: 'specialist:product_catalog',
          },
        ],
      },
      {
        id: 'transaction-evidence',
        evidence_type: 'Transaction detail',
        status: 'Complete',
        source_system: 'POS',
        retrieved_at: '2026-12-08T10:00:00Z',
        source_record_ids: [],
        findings: [
          {
            cause: ' product   missing from the Product table ',
            verdict: 'inconclusive' as const,
            observation: 'The historical Product state is unknown.',
            cited_ids: ['POS-1', 'LINE-1'],
            producer: 'investigation-agent',
          },
          {
            cause: 'Product missing from the Product table',
            verdict: 'supported' as const,
            observation: 'An older rule result claimed the Product was missing.',
            cited_ids: ['OLD-CATALOG-1'],
            producer: 'rule-review-agent',
          },
        ],
      },
    ] as EvidenceItem[];

    const grouped = groupAgentEvidenceObservations(evidence);

    expect(grouped).toHaveLength(2);
    expect(grouped[0]).toMatchObject({
      verdict: 'inconclusive',
      producers: ['specialist:product_catalog', 'investigation-agent'],
      evidenceTypes: ['Product table', 'Transaction detail'],
      cited_ids: ['POS-1', 'CATALOG-1', 'LINE-1'],
    });
    expect(grouped[1]).toMatchObject({
      verdict: 'supported',
      producers: ['rule-review-agent'],
      cited_ids: ['OLD-CATALOG-1'],
    });
  });
});

describe('finding rationale display', () => {
  it('preserves the complete rationale while normalizing whitespace', () => {
    const rationale = `${'A grounded summary with relevant evidence, '.repeat(8)}which remains in one sentence. Additional detailed hypothesis analysis. ${'More agent detail. '.repeat(20)}`;
    const full = fullFindingRationale(rationale);
    expect(full).toContain('Additional detailed hypothesis analysis.');
    expect(full).toContain('More agent detail. More agent detail.');
    expect(full).not.toMatch(/…$/);
    expect(fullFindingRationale('  ')).toBe('');
  });

  it('keeps structured finding and missing-evidence lines separate', () => {
    const full = fullFindingRationale(
      'Summary.\n- Register reference: supported (2 cited)\nMissing: sale-date reference history'
    );
    expect(full).toBe(
      'Summary.\n- Register reference: supported (2 cited)\nMissing: sale-date reference history'
    );
  });
});

describe('evidence-conditioned Product guidance', () => {
  const baseActivity = {
    kind: 'evidence_fallback',
    specialist: 'Evidence validation fallback',
    exception_types: ['SKU_NOT_FOUND'],
    status: 'Completed',
    summary: 'Snapshot lookup completed.',
    hypotheses: [
      {
        cause: 'Product code absent from applied Product snapshot',
        verdict: 'supported',
        reasoning: 'Exact code absent from the applied snapshot.',
        cited_ids: ['snapshot-7'],
      },
    ],
    contradictions: [],
    missing_evidence: [],
    step_statuses: [
      {
        tool: 'lookup_item_catalog',
        status: 'completed',
        observation: {
          catalog_status: 'applied_snapshot',
          catalog_revision: 7,
          items: [
            {
              item_code: 'SKU-NEW',
              status: 'not_found_in_applied_snapshot',
              catalog_snapshot_id: 'snapshot-7',
            },
          ],
        },
      },
    ],
  };
  const event = (activityOverrides: Record<string, unknown> = {}) =>
    ({
      id: 'catalog-check',
      seq: 2,
      event_type: 'AGENT_EVIDENCE_FALLBACK',
      actor: 'evidence-validation-fallback',
      description: 'Product snapshot lookup',
      created_at: '2026-12-01T10:00:00Z',
      specialist_activity: { ...baseActivity, ...activityOverrides },
    }) as unknown as TimelineItem;

  it('requires a current supported finding and a completed applied-snapshot lookup for the exact code', () => {
    expect(appliedSnapshotAbsenceRevision([event()], 'SKU-NEW')).toBe(7);
    expect(appliedSnapshotAbsenceRevision([event()], 'SKU-OTHER')).toBeUndefined();
    expect(appliedSnapshotAbsenceRevision([event()], undefined)).toBeUndefined();
    const unsupported = event({
      hypotheses: [
        {
          cause: 'Product code absent from applied Product snapshot',
          verdict: 'inconclusive',
          reasoning: 'Unable to verify.',
          cited_ids: [],
        },
      ],
    });
    expect(appliedSnapshotAbsenceRevision([unsupported], 'SKU-NEW')).toBeUndefined();
    const uncited = event({
      hypotheses: [
        {
          cause: 'Product code absent from applied Product snapshot',
          verdict: 'supported',
          reasoning: 'The snapshot is not cited.',
          cited_ids: [],
        },
      ],
    });
    expect(appliedSnapshotAbsenceRevision([uncited], 'SKU-NEW')).toBeUndefined();
    const incomplete = event({ step_statuses: [] });
    expect(appliedSnapshotAbsenceRevision([incomplete], 'SKU-NEW')).toBeUndefined();
    expect(appliedSnapshotAbsenceRevision([event({ kind: 'agent_run' })], 'SKU-NEW')).toBe(7);
  });

  it('shows Product evidence from an LLM run, including batched source records and catalog recheck', () => {
    const agentEvent = {
      ...event({ kind: 'agent_run', step_statuses: [] }),
      specialist_activity: {
        ...baseActivity,
        kind: 'specialist_run',
        step_statuses: [
          {
            tool: 'get_source_record',
            status: 'completed',
            records_returned: 1,
            observation: {
              source_records: [
                {
                  source_record_id: 'POS-RECEIPT-17',
                  source_system: 'POS',
                  status: 'Processed',
                  source_context: {
                    lines: [{ item_code: 'SKU-NEW' }],
                    item_status: 'NOT_FOR_SALE',
                    item_status_effect: 'Product code omitted from normalized transaction',
                  },
                },
              ],
              catalog_recheck: {
                catalog_status: 'applied_snapshot',
                catalog_source: 'Applied Product catalog',
                catalog_revision: 12,
                effective_date_support: 'not_recorded',
                items: [
                  {
                    item_code: 'SKU-NEW',
                    status: 'not_found_in_applied_snapshot',
                    catalog_snapshot_id: 'PRODUCT-CATALOG-12',
                    source_record_ids: ['POS-RECEIPT-17'],
                    transaction_line_ids: ['LINE-17'],
                  },
                ],
              },
            },
          },
        ],
      },
    } as unknown as TimelineItem;

    expect(latestProductSourceChecks([agentEvent])).toEqual([
      {
        sourceRecordId: 'POS-RECEIPT-17',
        sourceSystem: 'POS',
        status: 'Processed',
        productCode: 'SKU-NEW',
        itemStatus: 'NOT_FOR_SALE',
        statusEffect: 'Product code omitted from normalized transaction',
        mapping: undefined,
        truncated: undefined,
      },
    ]);
    expect(latestProductCatalogChecks([agentEvent])).toEqual([
      {
        itemCode: 'SKU-NEW',
        status: 'not_found_in_applied_snapshot',
        catalogStatus: 'applied_snapshot',
        catalogSource: 'Applied Product catalog',
        catalogRevision: 12,
        effectiveDateSupport: 'not_recorded',
        validOnBusinessDate: undefined,
        snapshotId: 'PRODUCT-CATALOG-12',
        sourceRecordIds: ['POS-RECEIPT-17'],
        transactionLineIds: ['LINE-17'],
      },
    ]);
  });
});

describe('case header titles', () => {
  it('uses the specific finding for a single configured transaction rule case', () => {
    expect(caseHeaderTitle('Configured transaction rule', ['HIGH_VALUE_ORDER'])).toBe(
      'High value order'
    );
  });

  it('uses the configured register-event finding label when the case has one finding', () => {
    expect(caseHeaderTitle('Configured transaction rule', ['EXCESSIVE_VOIDS'])).toBe(
      'Excessive voids'
    );
  });

  it('keeps the generic case title when configured transaction findings are mixed', () => {
    expect(
      caseHeaderTitle('Configured transaction rule', ['HIGH_VALUE_ORDER', 'EXCESSIVE_VOIDS'])
    ).toBe('Configured transaction rule');
  });

  it('uses the transaction discount error label in a configured-rule case heading', () => {
    expect(caseHeaderTitle('Configured transaction rule', ['DISCOUNT_EXCEEDS_TRANSACTION'])).toBe(
      'Discount exceeds transaction amount'
    );
  });

  it('preserves established titles for other case types', () => {
    expect(caseHeaderTitle('Product not found', ['SKU_NOT_FOUND'])).toBe('Product not found');
  });

  it('preserves EOD capitalization in source-provided case titles', () => {
    expect(caseHeaderTitle('Shopify eod total mismatch', ['SHOPIFY_EOD_TOTAL_MISMATCH'])).toBe(
      'Shopify EOD total mismatch'
    );
  });

  it('uses the single configured finding label in the rendered case heading', async () => {
    const caseId = 'case-high-value-heading';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-HIGH-VALUE-001',
            status: 'Open',
            case_type: 'Configured transaction rule',
            business_date: '2026-10-01',
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '1500.00',
            total_exposure: '1500.00',
            investigation_status: 'Awaiting Evidence',
            evidence_completeness: 100,
            assigned_to: null,
            priority: 'High',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-10-01T10:00:00Z',
          },
          exceptions: [
            {
              id: 'exception-high-value',
              case_id: caseId,
              exception_type: 'HIGH_VALUE_ORDER',
              exception_family: 'Configured transaction rule',
              source_system: 'POS',
              detection_rule_id: 'rule-high-value',
              detection_rule_name: 'High-value transaction review',
              balance_level: 'Store',
              balance_dimension: 'S1',
              exception_amount: '1500.00',
              estimated_exposure: '1500.00',
              severity: 'High',
              close_impact: 'Yes',
              status: 'Open',
            },
          ],
          findings: [],
          recommendations: [],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [],
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No linked records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
        'GET /api/reconciliation/matches?status=Proposed': [],
      }
    );

    expect(await screen.findByRole('heading', { name: /High value order/ })).toBeInTheDocument();
    expect(screen.getByText('Investigation: Awaiting source data')).toBeInTheDocument();
    expect(screen.queryByText('Investigation: Awaiting evidence')).not.toBeInTheDocument();
    const ruleCell = screen.getByText('High value transaction review');
    const exceptionRow = ruleCell.closest('tr');
    expect(exceptionRow).not.toBeNull();
    expect(within(exceptionRow as HTMLElement).getByText('High', { exact: true })).toBeVisible();
  });

  it('does not repeat an empty agent-findings card after a completed no-result investigation', async () => {
    const caseId = 'case-no-result-empty-findings';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-NO-RESULT-001',
            status: 'Open',
            case_type: 'Product not found',
            business_date: '2026-10-01',
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '12.00',
            total_exposure: '12.00',
            investigation_status: 'Awaiting Evidence',
            evidence_completeness: 0,
            assigned_to: null,
            priority: 'High',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-10-01T10:00:00Z',
          },
          exceptions: [],
          findings: [],
          recommendations: [],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [
          {
            id: 'no-result-run',
            seq: 1,
            event_type: 'AGENT_RUN',
            actor: 'investigation-agent',
            description: 'Investigation completed',
            created_at: '2026-10-01T11:00:00Z',
            specialist_activity: {
              kind: 'agent_run',
              specialist: 'Investigation agent',
              exception_types: ['SKU_NOT_FOUND'],
              status: 'No result returned',
              summary: '',
              hypotheses: [],
              contradictions: [],
              missing_evidence: [],
            },
          },
        ],
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No linked records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
        'GET /api/reconciliation/matches?status=Proposed': [],
      }
    );

    expect(
      await screen.findByText(
        'No finding returned. Keep the case under human review; rerun when new evidence arrives or a failed lookup is fixed.'
      )
    ).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Agent findings' })).not.toBeInTheDocument();
  });
});

describe('Case detail navigation', () => {
  it.each([
    [403, 'You do not have access to this case.'],
    [404, 'Case not found'],
  ])('shows the correct case state for HTTP %s', async (status, message) => {
    const value = { id: `case-${status}` };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('viewer'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/case-${status}`]: apiFailure('request failed', status),
      }
    );

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  it('offers retry when case investigation data fails to load temporarily', async () => {
    const value = { id: 'retry-case' };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    let attempts = 0;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('viewer'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        'GET /api/cases/retry-case': () => {
          attempts += 1;
          return apiFailure('Temporary outage', 503);
        },
        'GET /api/workflows?case_id=retry-case': [],
        'GET /api/validations?case_id=retry-case': [],
        'GET /api/policy-evaluations?case_id=retry-case': [],
        'GET /api/cases/retry-case/evidence': [],
        'GET /api/cases/retry-case/evidence-conflicts': [],
        'GET /api/cases/retry-case/timeline': [],
        'GET /api/cases/retry-case/collaboration': { notes: [], evidence_requests: [] },
        'GET /api/cases/retry-case/reconciliation': {
          linked: false,
          message: 'No records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
      }
    );

    expect(
      await screen.findByText('Could not load this case. Check your connection and retry.')
    ).toBeInTheDocument();
    const attemptsBeforeRetry = attempts;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(attempts).toBeGreaterThan(attemptsBeforeRetry));
    expect(
      await screen.findByText('Could not load this case. Check your connection and retry.')
    ).toBeInTheDocument();
  });

  it('adds a case note and shows the saved author and comment in Activity & notes', async () => {
    const caseId = 'case-note-flow';
    const noteBody = 'Store contact reviewed the receipt and confirmed the Product code.';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    let saved = false;
    let failNextNote = false;
    const detail = {
      case: {
        id: caseId,
        case_number: 'CASE-NOTE-001',
        status: 'Open',
        case_type: 'Product not found',
        business_date: '2026-12-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '8.00',
        total_exposure: '8.00',
        investigation_status: 'Not Started',
        evidence_completeness: 0,
        assigned_to: null,
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-12-01T10:00:00Z',
      },
      exceptions: [],
      findings: [],
      recommendations: [],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: detail,
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [],
        [`GET /api/cases/${caseId}/collaboration`]: () => ({
          notes: saved
            ? [
                {
                  id: 'note-1',
                  author: 'finance.one',
                  body: noteBody,
                  created_at: '2026-12-01T11:00:00Z',
                },
              ]
            : [],
          evidence_requests: [],
        }),
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No linked records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
        'GET /api/reconciliation/matches?status=Proposed': [],
        [`POST /api/cases/${caseId}/notes`]: () => {
          if (failNextNote) return apiFailure('Unable to save note', 503);
          saved = true;
          return { id: 'note-1' };
        },
      }
    );

    expect(
      await screen.findByText(
        'No audit exception records are linked. Review Records & evidence and Activity & notes for context.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByText(/synthetic demo case/i)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    const noteInput = screen.getByRole('textbox', { name: 'Note' });
    await userEvent.type(noteInput, noteBody);
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));

    expect(await screen.findByText(noteBody)).toBeInTheDocument();
    expect(screen.getByText('finance.one')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Note' })).toHaveValue('');
    expect(calls('post', `/api/cases/${caseId}/notes`)).toHaveLength(1);
    expect(calls('post', `/api/cases/${caseId}/notes`)[0][1]).toEqual({ body: noteBody });

    const unsavedDraft = 'Follow-up still needed from the store.';
    failNextNote = true;
    await userEvent.type(screen.getByRole('textbox', { name: 'Note' }), unsavedDraft);
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));

    expect(await screen.findByText('Unable to save note')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Note' })).toHaveValue(unsavedDraft);
    expect(calls('post', `/api/cases/${caseId}/notes`)).toHaveLength(2);
  });

  it('keeps every repeated system update in Activity & notes after condensing the Overview', async () => {
    const caseId = 'case-repeated-system-updates';
    const updateDescription = 'Automated reconciliation refreshed the case evidence.';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    const events = [
      {
        id: 'update-2',
        seq: 3,
        event_type: 'CASE_UPDATED',
        actor: 'reconciliation-engine',
        description: updateDescription,
        created_at: '2026-12-01T10:07:00Z',
      },
      {
        id: 'update-1',
        seq: 2,
        event_type: 'CASE_UPDATED',
        actor: 'reconciliation-engine',
        description: updateDescription,
        created_at: '2026-12-01T10:06:00Z',
      },
      {
        id: 'created',
        seq: 1,
        event_type: 'CASE_CREATED',
        actor: 'reconciliation-engine',
        description: 'Reconciliation raised Bank Deposit Variance',
        created_at: '2026-12-01T10:00:00Z',
      },
    ];
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-REPEAT-001',
            status: 'Open',
            case_type: 'Bank deposit variance',
            business_date: '2026-12-01',
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '100.00',
            total_exposure: '100.00',
            investigation_status: 'Not Started',
            evidence_completeness: 0,
            assigned_to: null,
            priority: 'High',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-12-01T10:00:00Z',
          },
          exceptions: [],
          findings: [],
          recommendations: [],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: new WithHeaders(events, { 'x-has-more': 'true' }),
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No linked records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
        'GET /api/reconciliation/matches?status=Proposed': [],
      }
    );

    const detected = await screen.findByRole('list', { name: 'Detected activity' });
    expect(within(detected).getAllByText(updateDescription)).toHaveLength(1);
    expect(
      within(detected).getByText(/2 identical updates in loaded history · older activity/)
    ).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    const timelineCard = (await screen.findByRole('heading', { name: 'Timeline' })).closest(
      '.case-section'
    ) as HTMLElement;
    const timeline = within(timelineCard).getByRole('list', { name: 'Case activity timeline' });
    expect(within(timeline).getAllByText(updateDescription)).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Load older activity' })).toBeVisible();
  });

  it('hides legacy evidence follow-up records and actions from case users', async () => {
    const caseId = 'case-evidence-override';
    const request: {
      id: string;
      requirement: string;
      requested_from: string;
      requested_by: string;
      status: string;
      created_at: string;
      rejection_reason?: string;
      override_reason?: string;
      override_financial_impact?: number;
      override_requested_by?: string;
      override_approved_by?: string;
    } = {
      id: 'evidence-request-1',
      requirement: 'POS source-owner confirmation',
      requested_from: 'Store operations',
      requested_by: 'finance.one',
      status: 'Open',
      created_at: '2026-12-01T10:00:00Z',
    };
    const caseState = { status: 'Open', investigation_status: 'Awaiting Evidence' };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    const detail = {
      case: {
        id: caseId,
        case_number: 'CASE-EVIDENCE-OVERRIDE',
        status: caseState.status,
        case_type: 'Missing source evidence',
        business_date: '2026-12-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '125.00',
        total_exposure: '125.00',
        investigation_status: caseState.investigation_status,
        evidence_completeness: 50,
        assigned_to: 'finance.one',
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-12-01T09:00:00Z',
      },
      exceptions: [],
      findings: [],
      recommendations: [],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    const routes: Routes = {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      [`GET /api/cases/${caseId}`]: () => ({
        ...detail,
        case: { ...detail.case, ...caseState },
      }),
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [],
      [`GET /api/cases/${caseId}/collaboration`]: () => ({
        notes: [],
        evidence_requests: [{ ...request }],
      }),
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: false,
        message: 'No linked records.',
        sources: [],
        records: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
    };

    const financeView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(screen.queryByRole('heading', { name: 'Evidence follow-up history' })).toBeNull();
    expect(screen.queryByText(request.requirement)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Provide evidence' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Mark unavailable' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Override' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Approve override' })).toBeNull();
    expect(
      calls('post', `/api/cases/${caseId}/evidence-requests/${request.id}/reject`)
    ).toHaveLength(0);
    expect(
      calls('post', `/api/cases/${caseId}/evidence-requests/${request.id}/override`)
    ).toHaveLength(0);
    financeView.unmount();
  });

  it('ignores the earlier case response when navigation moves to another case', async () => {
    let finishFirst!: (value: unknown) => void;
    let finishEvidence!: (value: unknown) => void;
    const paramsFor = (id: string) => {
      const value = { id };
      return Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    };
    const caseResponse = (id: string, number: string) => ({
      case: {
        id,
        case_number: number,
        status: 'Open',
        case_type: 'ITEM_NOT_FOUND',
        business_date: '2026-12-02',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '12.00',
        total_exposure: '12.00',
        investigation_status: 'Not Started',
        evidence_completeness: 0,
        assigned_to: null,
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-12-02T10:00:00Z',
      },
      exceptions: [],
      findings: [],
      recommendations: [],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    });
    const routes: Routes = {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/cases/case-1': () =>
        new Promise((resolve) => {
          finishFirst = resolve;
        }),
      'GET /api/cases/case-2': caseResponse('case-2', 'CASE-2'),
      'GET /api/workflows?case_id=case-1': [],
      'GET /api/validations?case_id=case-1': [],
      'GET /api/policy-evaluations?case_id=case-1': [],
      'GET /api/cases/case-1/evidence': [],
      'GET /api/cases/case-1/evidence-conflicts': [],
      'GET /api/cases/case-1/timeline': [],
      'GET /api/cases/case-1/collaboration': { notes: [], evidence_requests: [] },
      'GET /api/cases/case-1/reconciliation': {
        linked: false,
        message: 'No records.',
        sources: [],
        records: [],
        next_cursor: null,
      },
      'GET /api/workflows?case_id=case-2': [],
      'GET /api/validations?case_id=case-2': [],
      'GET /api/policy-evaluations?case_id=case-2': [],
      'GET /api/cases/case-2/evidence': (config) =>
        (config?.params as { skip?: number } | undefined)?.skip
          ? new Promise((resolve) => {
              finishEvidence = resolve;
            })
          : new WithHeaders(
              [
                {
                  id: 'evidence-2',
                  evidence_type: 'Current source snapshot',
                  status: 'Complete',
                  source_system: 'POS',
                  retrieved_at: '2026-12-02T11:00:00Z',
                  source_record_ids: ['current-record'],
                },
              ],
              { 'x-has-more': 'true' }
            ),
      'GET /api/cases/case-2/evidence-conflicts': [],
      'GET /api/cases/case-2/timeline': [],
      'GET /api/cases/case-2/collaboration': { notes: [], evidence_requests: [] },
      'GET /api/cases/case-2/reconciliation': {
        linked: false,
        message: 'No records.',
        sources: [],
        records: [],
        next_cursor: null,
      },
      'GET /api/cases/case-3': caseResponse('case-3', 'CASE-3'),
      'GET /api/workflows?case_id=case-3': [],
      'GET /api/validations?case_id=case-3': [],
      'GET /api/policy-evaluations?case_id=case-3': [],
      'GET /api/cases/case-3/evidence': [],
      'GET /api/cases/case-3/evidence-conflicts': [],
      'GET /api/cases/case-3/timeline': [],
      'GET /api/cases/case-3/collaboration': { notes: [], evidence_requests: [] },
      'GET /api/cases/case-3/reconciliation': {
        linked: false,
        message: 'No records.',
        sources: [],
        records: [],
        next_cursor: null,
      },
    };
    const view = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={paramsFor('case-1')} />
      </Suspense>,
      ME('viewer'),
      routes
    );

    view.rerender(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={paramsFor('case-2')} />
      </Suspense>
    );
    expect(await screen.findByText(/CASE-2 · Store/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Product not found/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View Store Day' })).toHaveAttribute(
      'href',
      '/store-days/S1/2026-12-02'
    );
    finishFirst(caseResponse('case-1', 'CASE-1'));
    await waitFor(() => expect(screen.queryByText(/CASE-1 · Store/)).not.toBeInTheDocument());
    expect(screen.getByText(/CASE-2 · Store/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByText('Current source snapshot')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Load more evidence' }));
    view.rerender(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={paramsFor('case-3')} />
      </Suspense>
    );
    expect(await screen.findByText(/CASE-3 · Store/)).toBeInTheDocument();
    finishEvidence(
      new WithHeaders(
        [
          {
            id: 'old-evidence',
            evidence_type: 'Prior case source snapshot',
            status: 'Complete',
            source_system: 'POS',
            retrieved_at: '2026-12-02T10:00:00Z',
            source_record_ids: ['old-record'],
          },
        ],
        { 'x-has-more': 'false' }
      )
    );
    await waitFor(() =>
      expect(screen.queryByText('Prior case source snapshot')).not.toBeInTheDocument()
    );
  });
});

describe('Case source record pagination', () => {
  it('keeps the first page available and retries a failed next-page load', async () => {
    const caseId = 'case-source-record-pages';
    let nextPageAttempts = 0;
    const firstRecord = {
      transaction_id: 'TX-PAGE-1',
      source_record_id: 'POS-PAGE-1',
      source_system: 'POS',
      transaction_type: 'Sale',
      business_date: '2026-10-01',
      event_timestamp: '2026-10-01T10:00:00Z',
      amount: '12.00',
      currency: 'USD',
      payment_reference: 'PAY-PAGE-1',
      settlement_reference: null,
      settlement_date: null,
      reconciliation_status: 'Exception',
      source_lineage: 'pos-map-v1',
      lines: [],
      tenders: [],
    };
    const secondRecord = {
      ...firstRecord,
      transaction_id: 'TX-PAGE-2',
      source_record_id: 'POS-PAGE-2',
      event_timestamp: '2026-10-01T11:00:00Z',
      amount: '18.00',
      payment_reference: 'PAY-PAGE-2',
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-SOURCE-PAGES',
            status: 'Open',
            case_type: 'Balancing Variance',
            business_date: '2026-10-01',
            store_id: 'STORE-1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '6.00',
            total_exposure: '6.00',
            investigation_status: 'Not Started',
            evidence_completeness: 0,
            assigned_to: null,
            priority: 'Medium',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-10-01T12:00:00Z',
          },
          exceptions: [],
          findings: [],
          recommendations: [],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [],
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'Additional source records are available.',
          sources: ['POS'],
          records: [firstRecord],
          has_more: true,
          next_cursor: {
            event_timestamp: firstRecord.event_timestamp,
            transaction_id: firstRecord.transaction_id,
          },
        },
        [`GET /api/cases/${caseId}/reconciliation?cursor_timestamp=2026-10-01T10%3A00%3A00Z&cursor_id=TX-PAGE-1`]:
          () => {
            nextPageAttempts += 1;
            if (nextPageAttempts === 1) return apiFailure('Temporary source page unavailable', 503);
            return {
              linked: false,
              message: 'All source records are shown.',
              sources: ['POS', 'Processor'],
              records: [secondRecord],
              has_more: false,
              next_cursor: null,
            };
          },
        [`GET /api/cases/${caseId}/related`]: {
          linked: false,
          items: [],
          has_more: false,
          next_cursor: null,
        },
        'GET /api/reconciliation/matches?status=Proposed': [],
      }
    );

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(
      await screen.findByRole('link', { name: 'Open source transaction POS-PAGE-1' })
    ).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Load more source records' }));

    expect(await screen.findByText('Temporary source page unavailable')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open source transaction POS-PAGE-1' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Load more source records' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Load more source records' }));

    expect(
      await screen.findByRole('link', { name: 'Open source transaction POS-PAGE-2' })
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open source transaction POS-PAGE-1' })).toBeVisible();
    expect(
      calls(
        'get',
        `/api/cases/${caseId}/reconciliation?cursor_timestamp=2026-10-01T10%3A00%3A00Z&cursor_id=TX-PAGE-1`
      )
    ).toHaveLength(2);
    expect(
      screen.queryByRole('button', { name: 'Load more source records' })
    ).not.toBeInTheDocument();
  });

  it('loads more related cases from the case record lineage', async () => {
    const caseId = 'case-related-pages';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-RELATED-PAGES',
            status: 'Open',
            case_type: 'Missing Tender',
            business_date: '2026-10-01',
            store_id: 'STORE-1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '12.00',
            total_exposure: '12.00',
            investigation_status: 'Not Started',
            evidence_completeness: 0,
            assigned_to: null,
            priority: 'High',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-10-01T12:00:00Z',
          },
          exceptions: [],
          findings: [],
          recommendations: [],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [],
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No source records.',
          sources: [],
          records: [],
          has_more: false,
          next_cursor: null,
        },
        [`GET /api/cases/${caseId}/related`]: {
          case_id: caseId,
          linked: true,
          items: [
            {
              case_id: 'related-case-1',
              case_number: 'CASE-RELATED-001',
              case_type: 'Missing Tender',
              status: 'Open',
              shared_transaction_count: 1,
              exception_types: ['TENDER_MISSING'],
            },
          ],
          has_more: true,
          next_cursor: { case_number: 'CASE-RELATED-001', case_id: 'related-case-1' },
        },
        [`GET /api/cases/${caseId}/related?cursor_case_number=CASE-RELATED-001&cursor_case_id=related-case-1`]:
          {
            case_id: caseId,
            linked: true,
            items: [
              {
                case_id: 'related-case-2',
                case_number: 'CASE-RELATED-002',
                case_type: 'Unmatched Sale',
                status: 'In Review',
                shared_transaction_count: 1,
                exception_types: ['UNMATCHED_SALE'],
              },
            ],
            has_more: false,
            next_cursor: null,
          },
        'GET /api/reconciliation/matches?status=Proposed': [],
      }
    );

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByRole('link', { name: 'CASE-RELATED-001' })).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Load more related cases' }));

    expect(await screen.findByRole('link', { name: 'CASE-RELATED-002' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'CASE-RELATED-001' })).toBeVisible();
    expect(
      calls(
        'get',
        `/api/cases/${caseId}/related?cursor_case_number=CASE-RELATED-001&cursor_case_id=related-case-1`
      )
    ).toHaveLength(1);
    expect(
      screen.queryByRole('button', { name: 'Load more related cases' })
    ).not.toBeInTheDocument();
  });
});

describe('Evidence requirement display', () => {
  it('keeps long review requirements concise and available on demand', () => {
    const requirement =
      'Transaction record for the $1 item not found exception from POS, Shopify, or other sales system';
    expect(conciseEvidenceRequirement(requirement)).toBe('Source transaction record');
    expect(
      conciseEvidenceRequirement('Item code, sku, or reference used in the failed transaction')
    ).toBe('Product identifier from source');
    expect(
      conciseEvidenceRequirement(
        'Product table catalog data confirming item existence and active status'
      )
    ).toBe('Product catalog record');
    expect(conciseEvidenceRequirement('Transaction detail')).toBeNull();
  });
});

const scenarios = [
  {
    name: 'duplicate sale',
    caseType: 'Duplicate Sales',
    exceptionType: 'DUPLICATE_SALES_TRANSACTION',
    focus: 'Confirm which sale belongs in the day total',
    evidence: 'Complete header, item, discount, tax, and tender fingerprint',
  },
  {
    name: 'duplicate sales ontology case',
    caseType: 'Duplicate Sales',
    exceptionType: 'DUPLICATE_SALES',
    focus: 'Confirm which sale belongs in the day total',
    evidence: 'Complete header, item, discount, tax, and tender fingerprint',
  },
  {
    name: 'exact duplicate Shopify order',
    caseType: 'Shopify Duplicate Order',
    exceptionType: 'SHOPIFY_DUPLICATE_ORDER',
    focus: 'Confirm the exact duplicate before excluding a copy',
    evidence: 'Complete line, tax, tender, and amount fingerprint',
  },
  {
    name: 'possible duplicate Shopify order',
    caseType: 'Shopify Possible Duplicate Order',
    exceptionType: 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
    focus: 'Review the possible duplicate order without excluding either sale',
    evidence: 'Both order IDs and order timelines',
  },
  {
    name: 'changed Shopify order revision',
    caseType: 'Shopify Order Financial Revision Requires Review',
    exceptionType: 'SHOPIFY_ORDER_REVISION_REVIEW',
    focus: 'Review the changed Shopify order state',
    evidence: 'Original and revised order amounts and financial statuses',
  },
  {
    name: 'duplicate source record',
    caseType: 'Duplicate Transaction',
    exceptionType: 'DUP_REC',
    focus: 'Confirm which sale belongs in the day total',
    evidence: 'Complete header, item, discount, tax, and tender fingerprint',
  },
  {
    name: 'duplicate transaction number',
    caseType: 'Duplicate Transaction Number',
    exceptionType: 'DUP_TRAN',
    focus: 'Confirm which sale belongs in the day total',
    evidence: 'Complete header, item, discount, tax, and tender fingerprint',
  },
  {
    name: 'settlement timing',
    caseType: 'Settlement Timing',
    exceptionType: 'SETTLEMENT_TIMING',
    focus: 'Match the delayed payment or refund',
    evidence: 'Explicit cutoff and processor settlement status',
  },
  {
    name: 'timing difference ontology case',
    caseType: 'Timing Difference',
    exceptionType: 'TIMING_DIFFERENCE',
    focus: 'Match the delayed payment or refund',
    evidence: 'Explicit cutoff and processor settlement status',
  },
  {
    name: 'missing refund',
    caseType: 'Missing Refund',
    exceptionType: 'MISSING_REFUND',
    focus: 'Trace the refund back to its sale',
    evidence: 'Processor and bank settlement',
  },
  {
    name: 'unmatched Shopify refund',
    caseType: 'Shopify Unmatched Refund',
    exceptionType: 'SHOPIFY_UNMATCHED_REFUND',
    focus: 'Link the Shopify refund to its original sale',
    evidence: 'Shopify order and refund IDs',
  },
  {
    name: 'Shopify partial refund',
    caseType: 'Shopify Partial Refund',
    exceptionType: 'SHOPIFY_PARTIAL_REFUND',
    focus: 'Reconcile the partial refund and remaining balance',
    evidence: 'Requested and processed refund amounts',
  },
  {
    name: 'Shopify refund overage',
    caseType: 'Shopify Overage Refund',
    exceptionType: 'SHOPIFY_OVERAGE_REFUND',
    focus: 'Investigate the refund amount above the supported return',
    evidence: 'Original sold amount and item quantity',
  },
  {
    name: 'Shopify refund manual review',
    caseType: 'Shopify Refund Manual Review',
    exceptionType: 'SHOPIFY_REFUND_MANUAL_REVIEW',
    focus: 'Route the Shopify refund for human review',
    evidence: 'Prior decision for the exact Shopify order, including conflicts',
  },
  {
    name: 'Shopify EOD total mismatch',
    caseType: 'Shopify EOD Total Mismatch',
    exceptionType: 'SHOPIFY_EOD_TOTAL_MISMATCH',
    focus: 'Reconcile the Shopify day total to its order events',
    evidence: 'Shopify day-total snapshot and source revision',
  },
  {
    name: 'card mismatch',
    caseType: 'Card Tender Variance',
    exceptionType: 'AMOUNT_MISMATCH',
    focus: 'Compare the POS tender with its processor capture',
    evidence: 'Processor base, tip/surcharge, capture amount, and currency',
  },
  {
    name: 'cash over short',
    caseType: 'Cash Over Short',
    exceptionType: 'CASH_OVER_SHORT',
    focus: 'Reconcile the count to the deposit',
    evidence: 'Paid-outs and safe drops',
  },
  {
    name: 'tax mismatch',
    caseType: 'Tax Mismatch',
    exceptionType: 'TAX_MISMATCH',
    focus: 'Trace the tax total to source lines',
    evidence: 'Line taxable base, rate, exemption, and rounded tax amount',
  },
  {
    name: 'transaction out of balance',
    caseType: 'Transaction Out of Balance',
    exceptionType: 'TRAN_OUT_BAL',
    focus: 'Find what makes the receipt out of balance',
    evidence: 'Exact tender row and its source or settlement evidence',
  },
  {
    name: 'manual discount missing a reason',
    caseType: 'Discount Reason Required',
    exceptionType: 'DISC_REASON_REQ',
    focus: 'Verify the manual discount',
    evidence: 'Promotion or coupon reference',
  },
  {
    name: 'discount allocation exceeds item price',
    caseType: 'Discount exceeds item price',
    exceptionType: 'DISCOUNT_EXCEEDS_ITEM_PRICE',
    focus: 'Check the discount allocation against the item line',
    evidence: 'Affected Product line and recorded gross amount',
  },
  {
    name: 'discount total exceeds transaction amount',
    caseType: 'Discount exceeds transaction amount',
    exceptionType: 'DISCOUNT_EXCEEDS_TRANSACTION',
    focus: 'Compare total discounts with the transaction amount',
    evidence: 'Sale amount and transaction-level discount rows',
  },
  {
    name: 'negative Sale line price',
    caseType: 'Negative Selling Price',
    exceptionType: 'NEGATIVE_SELLING_PRICE',
    focus: 'Verify the negative Sale price against the POS source',
    evidence: 'Transaction ID, line number, Product code, unit price, and gross amount',
  },
  {
    name: 'excessive post-void activity',
    caseType: 'Excessive Post-Voids',
    exceptionType: 'EXCESSIVE_VOIDS',
    focus: 'Review the configured risk-pattern finding',
    evidence: 'Affected transactions and source records in scope',
  },
  {
    name: 'excessive refund activity',
    caseType: 'Excessive Refund Activity',
    exceptionType: 'EXCESSIVE_REFUNDS',
    focus: 'Review the configured risk-pattern finding',
    evidence: 'Affected transactions and source records in scope',
  },
  {
    name: 'unknown item',
    caseType: 'Unknown Item',
    exceptionType: 'SKU_NOT_FOUND',
    focus: 'Identify the missing or unknown product',
    evidence: 'Product status and setup timing',
  },
  {
    name: 'store not found',
    caseType: 'Store Not Found',
    exceptionType: 'STORE_NOT_FOUND',
    focus: 'Verify the POS store identifier',
    evidence: 'Store reference status and effective dates',
  },
  {
    name: 'future-dated transaction',
    caseType: 'Future-dated transaction',
    exceptionType: 'FUTURE_DATED_TRANSACTION',
    focus: 'Check the source business date',
    evidence: 'Processing timestamp and Store timezone from the synced Store reference',
  },
  {
    name: 'register not found',
    caseType: 'Register Not Found',
    exceptionType: 'REGISTER_NOT_FOUND',
    focus: 'Verify the POS register or cashier identifier',
    evidence: 'POS transaction and source-record register/cashier IDs',
  },
  {
    name: 'cashier not found',
    caseType: 'Cashier Not Found',
    exceptionType: 'CASHIER_NOT_FOUND',
    focus: 'Verify the POS register or cashier identifier',
    evidence: 'POS transaction and source-record register/cashier IDs',
  },
  {
    name: 'missing item detail',
    caseType: 'Item Detail Missing',
    exceptionType: 'ITEM_DETAIL_MISSING',
    focus: 'Recover the missing item detail',
    evidence: 'Source-declared and loaded line counts, when provided',
  },
  {
    name: 'return exceeds original sale',
    caseType: 'Return Exceeds Original Sale',
    exceptionType: 'RETURN_OVER_SOLD',
    focus: 'Check returned quantity against the original sale',
    evidence: 'Cumulative quantity across all linked returns',
  },
  {
    name: 'return reference required',
    caseType: 'Return reference required',
    exceptionType: 'RETURN_REF_REQ',
    focus: 'Recover the original-sale reference for this return',
    evidence: 'Return transaction ID, register, and transaction number',
  },
  {
    name: 'return sale link unresolved',
    caseType: 'Return sale link unresolved',
    exceptionType: 'RETURN_LINK_UNRESOLVED',
    focus: 'Resolve the original-sale link',
    evidence: 'Supplied original-sale reference and Return source record',
  },
  {
    name: 'store day not ready',
    caseType: 'Store Day Not Ready',
    exceptionType: 'STORE_DAY_NOT_READY',
    focus: 'Check the missing close requirement',
    evidence: 'Required feed or marker',
  },
  {
    name: 'sales clearing',
    caseType: 'Remote Sales Clearing',
    exceptionType: 'SALES_CLEARING_MISMATCH',
    focus: 'Check the sales clearing components',
    evidence: 'Merchandise versus non-merchandise',
  },
  {
    name: 'unmapped scenario',
    caseType: 'Unclassified Exception',
    exceptionType: 'CUSTOM_RULE_1',
    focus: 'Trace the variance before deciding',
    evidence: 'Source records and evidence',
  },
  {
    name: 'missing tender detail',
    caseType: 'Missing Tender',
    exceptionType: 'TENDER_MISSING',
    focus: 'Find the missing tender record',
    evidence: 'Tender rows in the POS receipt and linked payment evidence',
  },
  {
    name: 'unknown tender mapping',
    caseType: 'Unknown Tender',
    exceptionType: 'TENDER_NOT_FOUND',
    focus: 'Verify the tender is configured for this source',
    evidence: 'Reference status, update time, and effective date for the sale',
  },
  {
    name: 'required tender reference',
    caseType: 'Tender Reference Required',
    exceptionType: 'TENDER_REF_REQ',
    focus: 'Find the required tender reference',
    evidence: 'Whether the source recorded a required reference',
  },
  {
    name: 'tender over configured limit',
    caseType: 'Tender Over Limit',
    exceptionType: 'TENDER_OVER_LIMIT',
    focus: 'Check the tender amount against its configured limit',
    evidence: 'Configured tender limit',
  },
  {
    name: 'incomplete source feed',
    caseType: 'Incomplete Feed',
    exceptionType: 'INCOMPLETE_FEED',
    focus: 'Confirm source delivery counts and rejected records',
    evidence: 'Expected, received, and stored record counts',
  },
  {
    name: 'connector timeout',
    caseType: 'Connector Timeout',
    exceptionType: 'CONNECTOR_TIMEOUT',
    focus: 'Confirm the source feed is complete',
    evidence: 'Scoped connector failure and recovery status',
  },
  {
    name: 'Shopify incomplete feed',
    caseType: 'Shopify Incomplete Feed',
    exceptionType: 'SHOPIFY_INCOMPLETE_FEED',
    focus: 'Confirm source delivery counts and rejected records',
    evidence: 'Register poll or Shopify page/window evidence',
  },
  {
    name: 'large transaction gap',
    caseType: 'Large Transaction Gap',
    exceptionType: 'MISSING_TRAN_BIG_GAP',
    focus: 'Confirm the source feed is complete',
    evidence: 'Expected date and transaction range',
  },
  {
    name: 'register sequence gap',
    caseType: 'Missing Transaction',
    exceptionType: 'MISSING_TRAN',
    focus: 'Resolve the register transaction-number gap',
    evidence: 'Register and exact missing number between observed boundaries',
  },
  {
    name: 'unmatched sale',
    caseType: 'Unmatched Sale',
    exceptionType: 'UNMATCHED_SALE',
    focus: 'Find the payment for the unmatched sale',
    evidence: 'Matching processor capture',
  },
  {
    name: 'orphan processor payment',
    caseType: 'Orphan Payment',
    exceptionType: 'ORPHAN_PAYMENT',
    focus: 'Identify the sale for the unmatched payment',
    evidence: 'Unique POS tender reference, amount, currency, and event time',
  },
  {
    name: 'bank deposit variance',
    caseType: 'Bank Variance',
    exceptionType: 'BANK_VARIANCE',
    focus: 'Match the bank movement to the declared deposit',
    evidence: 'Processor gross settlement, fees, chargebacks, and net amount',
  },
  {
    name: 'missing bank deposit',
    caseType: 'Missing Deposit',
    exceptionType: 'MISSING_DEPOSIT',
    focus: 'Match the bank movement to the declared deposit',
    evidence: 'Exact settlement reference, posting amount, and currency',
  },
  {
    name: 'GL variance',
    caseType: 'GL Variance',
    exceptionType: 'GL_VARIANCE',
    focus: 'Provide audited totals to Finance',
    evidence: 'Audited totals export status and reference',
  },
  {
    name: 'missing GL posting',
    caseType: 'Missing GL Posting',
    exceptionType: 'MISSING_GL_POSTING',
    focus: 'Provide audited totals to Finance',
    evidence: 'Audited totals export status and reference',
  },
  {
    name: 'display or export usage configuration',
    caseType: 'Total Export Configuration',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Separate total calculation from display and export setup',
    evidence: 'Calculated total and matching result',
  },
  {
    name: 'no applicable rule for the source scope',
    caseType: 'No Applicable Rule for Source Scope',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Confirm whether an active audit rule covers this transaction',
    evidence: 'Active rule definitions and effective dates for that scope',
  },
  {
    name: 'rule evaluation failed on incomplete evidence',
    caseType: 'Rule Evaluation Failed: Truncated Evidence',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Resolve the incomplete rule evaluation before disposition',
    evidence: 'Missing, stale, or truncated inputs and affected scope',
  },
  {
    name: 'configured rule breach',
    caseType: 'Configured Rule Breach',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Review the configured audit rule and its source rows',
    evidence: 'Rule definition and effective dates',
  },
  {
    name: 'POS declared and calculated total variance',
    caseType: 'Store Day Total Variance',
    exceptionType: 'BALANCING_VARIANCE',
    focus: 'Compare declared and calculated totals at the same level',
    evidence: 'POS-declared total and source control',
  },
  {
    name: 'Accountable versus accounted-for over/short',
    caseType: 'Accountable For Over Short',
    exceptionType: 'BALANCING_VARIANCE',
    focus: 'Rebuild the accountable and accounted-for totals',
    evidence: 'Accountable-for components and operator signs',
  },
  {
    name: 'missing POS declared total',
    caseType: 'Missing POS Declaration',
    exceptionType: 'MISSING_SOURCE_SIDE',
    focus: 'Find the missing POS declaration',
    evidence: 'Missing POS-declared total identity and source mapping',
  },
  {
    name: 'missing calculated total',
    caseType: 'Missing Calculated Total',
    exceptionType: 'MISSING_SOURCE_SIDE',
    focus: 'Find why the calculated total is missing',
    evidence: 'Required source rows, joins, parameters, and balancing level',
  },
  {
    name: 'ambiguous total mapping',
    caseType: 'Ambiguous Total Mapping',
    exceptionType: 'AMBIGUOUS_MATCH',
    focus: 'Resolve the ambiguous total mapping before comparing values',
    evidence: 'Candidate total IDs and active revisions',
  },
  {
    name: 'stale total revision',
    caseType: 'Stale Total Calculation',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Refresh the total comparison after a revision change',
    evidence: 'Prior and current definition/source revisions',
  },
  {
    name: 'total effective-date boundary',
    caseType: 'Total Effective-Date Mismatch',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Check whether the total applies to this store and business date',
    evidence: 'Business date and inclusive definition start/end dates',
  },
  {
    name: 'total location trait scope',
    caseType: 'Total Location Trait Scope Mismatch',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Check whether the total applies to this store and business date',
    evidence: 'Store area and matching location traits',
  },
  {
    name: 'overlapping location traits',
    caseType: 'Overlapping Location Traits',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Check overlapping location traits without treating them as duplicate sales',
    evidence: 'Contribution count for this store and total revision',
  },
  {
    name: 'count versus sum and signed zero inclusion',
    caseType: 'Count vs Sum Aggregation Sign Boundary',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Verify how this total counts or sums signed values',
    evidence: 'Sign/zero predicate and qualifying row count',
  },
  {
    name: 'raw total definition restrictions and joins',
    caseType: 'Raw Total Definition Source Row Predicate',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Inspect how the total definition selects source rows',
    evidence: 'Included and excluded source row IDs with predicate outcomes',
  },
  {
    name: 'combined total formula arithmetic',
    caseType: 'Combined Total Formula Arithmetic',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Trace the combined total formula and operands',
    evidence: 'Ordered formula terms and plus/minus signs',
  },
  {
    name: 'missing system-required over-short definition',
    caseType: 'System-Required Total Missing OVRSHT_S or OVRSHT_B',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Check required over/short definitions',
    evidence: 'Active global balancing level and the option that requires the total',
  },
  {
    name: 'configured rule stop order',
    caseType: 'Configured Rule Stopped; Later Rules Skipped',
    exceptionType: 'CONFIGURED_RULE_VARIANCE',
    focus: 'Resolve the stop rule before reviewing skipped totals',
    evidence: 'Stopping rule ID, order, and current result',
  },
  {
    name: 'offsetting register variances hidden by store total',
    caseType: 'Offsetting Register Variances',
    exceptionType: 'BALANCING_VARIANCE',
    focus: 'Compare totals at the active register or cashier grain',
    evidence: 'Declared, calculated, and signed variance for each key',
  },
  {
    name: 'invalid discount type',
    caseType: 'Invalid Discount Type',
    exceptionType: 'INVLD_SADT',
    focus: 'Verify the discount type against the receipt',
    evidence: 'Active discount type and effective date',
  },
  {
    name: 'UPC not found',
    caseType: 'UPC Not Found',
    exceptionType: 'UPC_NOT_FOUND',
    focus: 'Identify the missing or unknown product',
    evidence: 'Product status and setup timing',
  },
  {
    name: 'invalid tender type',
    caseType: 'Invalid Tender Type',
    exceptionType: 'TTEND_TTI_STIN',
    focus: 'Match the tender type to its tender group',
    evidence: 'Tender group membership and active state',
  },
  {
    name: 'post void after export',
    caseType: 'Post Void After Export',
    exceptionType: 'PVOID_AFTER_EXPORT',
    focus: 'Reverse the exported sale downstream',
    evidence: 'Reversal reference from the receiving system',
  },
  {
    name: 'void without original transaction',
    caseType: 'Void Without Original Transaction',
    exceptionType: 'VOID_NO_ORIG',
    focus: 'Find the original transaction for this void',
    evidence: 'Void and original transaction numbers',
  },
  {
    name: 'paid-in or paid-out missing reason',
    caseType: 'Missing Paid-In/Out Reason',
    exceptionType: 'PAIDOUT_REASON_REQ',
    focus: 'Confirm why cash moved in or out of the register',
    evidence: 'Source reason code',
  },
  {
    name: 'excessive no-sales',
    caseType: 'Excessive No-Sales',
    exceptionType: 'NOSALE_EXCESS',
    focus: 'Review the register drawer openings without a sale',
    evidence: 'Count and limit for each register',
  },
];

describe('Case evidence permissions', () => {
  it('keeps evidence and recommendation actions unavailable to Viewer users', async () => {
    const caseId = 'role-gated-evidence-case';
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('viewer', 'internal.audit'),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        [`GET /api/cases/${caseId}`]: {
          case: {
            id: caseId,
            case_number: 'CASE-EVIDENCE-ROLE',
            status: 'In Review',
            case_type: 'Sales audit exception',
            business_date: '2026-10-01',
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            total_exception_amount: '12.00',
            total_exposure: '12.00',
            investigation_status: 'Ready for Decision',
            evidence_completeness: 100,
            assigned_to: null,
            priority: 'High',
            sla_due_at: null,
            snoozed_until: null,
            created_at: '2026-10-01T10:00:00Z',
          },
          exceptions: [],
          findings: [],
          recommendations: [
            {
              id: 'analyst-recommendation',
              disposition_type: 'Correction',
              action_class: 'Manual Review',
              expected_workflow: 'Review source evidence and escalate if more input is needed.',
              financial_impact: '12.00',
              confidence: 'High',
              status: 'Proposed',
            },
          ],
          decisions: [],
          truncated: {
            exceptions: false,
            findings: false,
            recommendations: false,
            decisions: false,
          },
          next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
        },
        [`GET /api/workflows?case_id=${caseId}`]: [],
        [`GET /api/validations?case_id=${caseId}`]: [],
        [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
        [`GET /api/cases/${caseId}/evidence`]: [
          {
            id: 'unavailable-evidence',
            evidence_type: 'Transaction detail',
            status: 'Unavailable',
            source_system: 'Unavailable',
            retrieved_at: '2026-10-01T10:00:00Z',
            source_record_ids: [],
          },
        ],
        [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
        [`GET /api/cases/${caseId}/timeline`]: [
          {
            id: 'agent-evidence-gap',
            seq: 1,
            event_type: 'SPECIALIST_AGENT_RUN',
            actor: 'specialist:source_completeness',
            description: 'Source Completeness completed a scoped investigation',
            created_at: '2026-10-01T10:20:00Z',
            specialist_activity: {
              kind: 'specialist_run',
              specialist: 'source_completeness',
              exception_types: ['INCOMPLETE_FEED'],
              status: 'Completed',
              summary: 'The source manifest is incomplete.',
              steps: ['list_control_manifests'],
              failed_steps: [],
              hypotheses: [],
              contradictions: [],
              missing_evidence: ['Source transaction record'],
            },
          },
        ],
        [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
        [`GET /api/cases/${caseId}/reconciliation`]: {
          linked: false,
          message: 'No records.',
          sources: [],
          records: [],
          next_cursor: null,
        },
      }
    );

    const approve = await screen.findByRole('button', { name: 'Approve manual review' });
    expect(approve).toBeDisabled();
    expect(approve).toHaveAttribute(
      'title',
      'Finance or an administrator must approve recommendations.'
    );
    expect(screen.getByText('Finance or administrator approval required.')).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Request missing evidence' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const row = (await screen.findByText('Transaction detail')).closest('tr') as HTMLElement;
    expect(within(row).queryByRole('button', { name: 'Provide evidence' })).not.toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Next step' })).toBeInTheDocument();
    expect(within(row).queryByText('Finance / IT can record')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(screen.queryByLabelText('Note')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence requirement')).not.toBeInTheDocument();
    expect(screen.getByText('Source data gaps')).toBeVisible();
    expect(screen.getByText('Source transaction record')).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Prepare evidence request: Source transaction record' })
    ).not.toBeInTheDocument();
  });

  it('lets Finance approve a ready recommendation and shows the recorded decision', async () => {
    const caseId = 'finance-approval-case';
    const recommendation = {
      id: 'finance-approval-recommendation',
      disposition_type: 'Manual Review',
      action_class: 'Manual Review',
      expected_workflow:
        'Review the current source evidence. Record the rationale for the approved action. Rerun the audit and confirm that the case is resolved.',
      financial_impact: '12.00',
      confidence: 'High',
      status: 'Proposed',
    };
    let currentDetail = {
      case: {
        id: caseId,
        case_number: 'CASE-FINANCE-APPROVAL',
        status: 'In Review',
        case_type: 'Sales audit exception',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '12.00',
        total_exposure: '12.00',
        investigation_status: 'Ready for Decision',
        evidence_completeness: 100,
        assigned_to: 'finance.user',
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [],
      findings: [],
      recommendations: [recommendation],
      decisions: [] as {
        id: string;
        decision: string;
        decision_type: string;
        actor: string;
        authority_check: string;
        override_reason: string | null;
        created_at: string;
      }[],
      truncated: {
        exceptions: false,
        findings: false,
        recommendations: false,
        decisions: false,
      },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    const rationale = 'Current source evidence supports the recommendation.';
    let decisionPostAttempts = 0;
    const routes: Routes = {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      [`GET /api/cases/${caseId}`]: () => currentDetail,
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/evidence-conflicts`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: false,
        message: 'No linked records.',
        sources: [],
        records: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      [`POST /api/decisions`]: (config) => {
        decisionPostAttempts += 1;
        if (decisionPostAttempts === 1) {
          return apiFailure(
            'Sales Audit configuration is unavailable: Ontology context refresh failed: HTTPStatusError',
            503
          );
        }
        currentDetail = {
          ...currentDetail,
          case: { ...currentDetail.case, status: 'Resolving', investigation_status: 'Resolving' },
          recommendations: [{ ...recommendation, status: 'Approved' }],
          decisions: [
            {
              id: 'finance-decision-1',
              decision: 'Approved',
              decision_type: 'Finance',
              actor: 'finance.user',
              authority_check: 'Passed',
              override_reason: (config?.data as { rationale: string }).rationale,
              created_at: '2026-10-01T11:00:00Z',
            },
          ],
        };
        return { id: 'finance-decision-1' };
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.user'),
      routes
    );

    const approve = await screen.findByRole('button', { name: 'Approve manual review' });
    expect(approve).toBeEnabled();
    const workflow = screen.getByRole('list', { name: 'Recommendation steps' });
    const workflowSteps = within(workflow).getAllByRole('listitem');
    expect(workflowSteps).toHaveLength(3);
    expect(workflowSteps[0]).toHaveTextContent('On approval: Review the current source evidence.');
    expect(
      within(workflow).getByText('Record the rationale for the approved action.')
    ).toBeVisible();
    expect(
      within(workflow).getByText('Rerun the audit and confirm that the case is resolved.')
    ).toBeVisible();
    await userEvent.click(approve);
    expect(screen.getByText('Add a rationale before approving.')).toBeInTheDocument();
    const rationaleField = screen.getByRole('textbox', { name: /Decision rationale/ });
    await userEvent.type(rationaleField, rationale);
    await userEvent.click(screen.getByRole('button', { name: 'Approve manual review' }));

    expect(
      await screen.findByText(
        'Decision was not recorded because Sales Audit configuration could not be verified. Resolve the configuration issue, then try again.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review System Health' })).toHaveAttribute(
      'href',
      '/diagnostics/health'
    );
    expect(rationaleField).toHaveValue(rationale);
    expect(screen.getByRole('button', { name: 'Approve manual review' })).toBeEnabled();
    expect(screen.queryByText('Authority: Passed')).not.toBeInTheDocument();
    expect(calls('post', '/api/decisions')).toHaveLength(1);

    await userEvent.click(screen.getByRole('button', { name: 'Approve manual review' }));

    await screen.findByText('Recommendation approved.');
    expect(document.querySelector('.toast-stack .toast')).toBeNull();
    expect(calls('post', '/api/decisions')).toHaveLength(2);
    expect(calls('post', '/api/decisions')[0][1]).toEqual({
      case_id: caseId,
      recommendation_id: recommendation.id,
      decision_type: 'Finance',
      decision: 'Approved',
      rationale,
    });
    expect(await screen.findAllByText('finance.user')).not.toHaveLength(0);
    expect(screen.getByText('Authority: Passed')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve manual review' })).not.toBeInTheDocument();
    expect(
      screen.getByText(/Current source evidence supports the recommendation/)
    ).toBeInTheDocument();
  });
});

describe('Case detail: specialist conflict decision gate', () => {
  it('labels ontology-generated dispositions as recorded recommendations', () => {
    expect(
      caseTimelineEventTitle({
        id: 'recommendation-event',
        seq: 2,
        event_type: 'INVESTIGATION_COMPLETED',
        actor: 'investigation-agent',
        description: 'Investigation INV-1 produced Escalation recommendation (ontology-v1.0)',
        created_at: '2026-10-01T10:00:00Z',
      })
    ).toBe('Recommendation recorded');
    expect(
      caseTimelineEventTitle({
        id: 'fallback-event',
        seq: 3,
        event_type: 'AGENT_EVIDENCE_FALLBACK',
        actor: 'evidence-validation-fallback',
        description: 'Read-only evidence validation fallback ran',
        created_at: '2026-10-01T10:01:00Z',
      })
    ).toBe('Source data recheck');
  });

  it('shows the previous and new owner in case assignment activity', () => {
    expect(
      caseTimelineEventDescription({
        id: 'assignment-event',
        seq: 1,
        event_type: 'CASE_UPDATED',
        actor: 'manager@example.test',
        description: 'Assign case CASE-1',
        created_at: '2026-10-01T10:00:00Z',
        action_detail: {
          kind: 'assignment_change',
          previous_owner: 'alice@example.test',
          new_owner: 'marcus@example.test',
        },
      })
    ).toBe('Case assignment changed from alice@example.test to marcus@example.test.');
  });

  it('explains deferred AI review while keeping deterministic checks visible', () => {
    const event = {
      id: 'ai-review-deferred',
      seq: 4,
      event_type: 'AI_REVIEW_DEFERRED',
      actor: 'investigation-agent',
      description: 'AI review deferred after a provider rate limit',
      created_at: '2026-10-01T10:02:00Z',
    };
    expect(caseTimelineEventTitle(event)).toBe('AI review deferred');
    expect(caseTimelineEventDescription(event)).toBe(
      'The automatic batch hit a provider rate limit, so AI investigation was deferred for this case. Deterministic checks remained active. Review the case and rerun its investigation after provider recovery.'
    );
  });

  it('does not treat not-applicable evidence checks as missing record counts', () => {
    expect(
      hasMissingAgentRecordCounts([
        { status: 'completed', records_returned: 0 },
        { status: 'not_applicable', records_returned: null },
      ])
    ).toBe(false);
    expect(
      hasMissingAgentRecordCounts([
        { status: 'completed', records_returned: null },
        { status: 'not_applicable', records_returned: null },
      ])
    ).toBe(true);
    expect(agentStepOutcome({ status: 'completed', records_returned: 0 })).toEqual({
      label: 'No records',
      variant: 'warning',
    });
    expect(agentStepOutcome({ status: 'completed', records_returned: 2 })).toEqual({
      label: 'Completed',
      variant: 'success',
    });
    expect(agentStepOutcome({ status: 'failed' })).toEqual({
      label: 'Failed',
      variant: 'error',
    });
    expect(agentStepLabel('lookup_ontology')).toBe('Check audit rule definitions');
    expect(agentStepLabel('list_transactions')).toBe('List transactions');
    expect(
      sharedAgentLookupScope([
        {
          status: 'completed',
          input_summary: 'Case store and business date; no additional filters',
        },
        { status: 'not_applicable', input_summary: 'Skipped: no scoped transactions' },
        {
          status: 'completed',
          input_summary: 'Case store and business date; Term: SKU_NOT_FOUND',
        },
      ])
    ).toBe('Case store and business date');
    expect(
      agentLookupInputDetail(
        'Case store and business date; Term: SKU_NOT_FOUND',
        'Case store and business date'
      )
    ).toBe('Term: SKU_NOT_FOUND');
    expect(
      agentLookupInputDetail(
        'Case store and business date; no additional filters',
        'Case store and business date'
      )
    ).toBeNull();
    expect(
      sharedAgentLookupScope([
        { status: 'completed', input_summary: 'Store S1 and business date' },
        { status: 'completed', input_summary: 'Store S2 and business date' },
      ])
    ).toBeNull();
  });

  it('shows the exact POS Store lookup result and keeps catalog gaps distinct', () => {
    expect(
      storeReferenceLookupSummary({
        transaction_id: 'tx-1',
        source_store_id: 'STORE-UNKNOWN',
        source_record_id: 'pos-1',
        status: 'not_found',
        business_date: '2026-10-01',
      })
    ).toBe('POS Store STORE-UNKNOWN · No exact Store match · Business date 2026-10-01');
    expect(
      storeReferenceLookupSummary({ source_store_id: 'STORE-UNKNOWN', status: 'not_configured' })
    ).toBe('POS Store STORE-UNKNOWN · Store references not configured');
    expect(
      storeReferenceLookupSummary({
        source_store_id: 'STORE-1',
        status: 'active',
        effective_on_transaction_date: false,
      })
    ).toBe('POS Store STORE-1 · Store reference active · not effective on business date');
  });

  it('shows Register and Cashier lookup outcomes and date validity independently', () => {
    expect(
      registerCashierLookupSummary({
        transaction_id: 'tx-1',
        register: {
          code: 'REG-9',
          status: 'active',
          effective_on_transaction_date: true,
          reference_id: 'register-ref-9',
        },
        cashier: { code: 'CASH-4', status: 'not_found' },
      })
    ).toBe(
      'Register REG-9 · active · effective on business date · Reference register-ref-9 ; Cashier CASH-4 · no exact match'
    );
    expect(
      registerCashierLookupSummary({
        register: { code: 'REG-9', status: 'not_configured' },
        cashier: { status: 'not_recorded' },
      })
    ).toBe('Register REG-9 · reference list not configured ; Cashier · ID not recorded');
  });

  it('explains Tender reference status and flags setup updated after detection', () => {
    expect(
      tenderReferenceLookupSummary({
        tender_type: 'CARD-NEW',
        status: 'active',
        reference_id: 'tender-ref-9',
        name: 'Card payment',
        updated_after_case_detection: true,
      })
    ).toBe(
      'Tender CARD-NEW · Active · Reference name Card payment · Reference tender-ref-9 · Reference updated after case detection; sale-date validity is unverified'
    );
    expect(
      tenderReferenceLookupSummary({
        tender_type: 'POS-CODE-9',
        status: 'not_found_in_available_references',
      })
    ).toBe('Tender POS-CODE-9 · Not found in available references');
  });

  it('summarizes Tax status without interpreting the stored rate', () => {
    expect(
      taxReferenceLookupSummary({
        tax_code: 'VAT-7',
        status: 'active',
        reference_id: 'tax-ref-7',
        name: 'Standard VAT',
        rate_status: 'present',
        effective_date_status: 'applicable',
        configuration: { tax_rate: '0.07' },
      })
    ).toBe(
      'Tax code VAT-7 · Active · Reference name Standard VAT · Reference tax-ref-7 · Rate 0.07 · effective on business date'
    );
    expect(
      taxReferenceLookupSummary({
        tax_code: 'VAT-OLD',
        status: 'inactive',
        rate_status: 'not_recorded',
        effective_date_status: 'not_applicable',
      })
    ).toBe('Tax code VAT-OLD · Inactive · Rate not recorded · not effective on business date');
  });

  it('summarizes transaction detail counts, source line counts, and balances', () => {
    expect(
      transactionDetailLookupSummaries({
        transaction_ids: ['TX-1'],
        component_counts: [
          {
            transaction_id: 'TX-1',
            lines: 1,
            taxes: 0,
            discounts: 0,
            tenders: 1,
            truncated_components: ['lines'],
          },
        ],
        line_count_checks: [
          {
            transaction_id: 'TX-1',
            expected_line_count: 2,
            canonical_line_count: 1,
            comparison: 'Source-declared line count exceeds loaded line count',
          },
        ],
        balance_checks: [
          {
            transaction_id: 'TX-1',
            status: 'incomplete_detail',
            header_amount: '12.00',
            tendered: '12.00',
          },
        ],
      })
    ).toEqual([
      'Transaction TX-1 · Lines 1 · Taxes 0 · Discounts 0 · Tenders 1 · 2 source-declared lines · 1 loaded · Source declared line count exceeds loaded line count · Balance Incomplete detail · header 12.00, tendered 12.00 · Sample truncated: Lines',
    ]);
  });

  it('summarizes a later evidence recheck without repeating the full system description', () => {
    expect(
      caseTimelineDescription(
        'Read-only case-scoped evidence pass recorded missing lookup outcomes'
      )
    ).toBe('Read-only evidence recheck.');
  });

  it('flags the latest investigation when it returned no result, summary, or findings', () => {
    const event = {
      id: 'agent-run-no-result',
      seq: 3,
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Investigation agent run failed',
      created_at: '2026-10-01T10:00:00Z',
      specialist_activity: {
        kind: 'agent_run' as const,
        specialist: 'Investigation agent',
        exception_types: [],
        status: 'No result returned',
        summary: '',
        hypotheses: [],
        contradictions: [],
        missing_evidence: [],
      },
    };
    expect(hasPriorInvestigation([])).toBe(false);
    expect(hasPriorInvestigation([event])).toBe(true);
    expect(latestAgentRunHasNoResult([event])).toBe(true);
    const deterministicEvidenceReview = {
      ...event,
      id: 'evidence-review-with-finding',
      seq: 4,
      event_type: 'AGENT_EVIDENCE_FALLBACK',
      actor: 'evidence-validation-fallback',
      specialist_activity: {
        ...event.specialist_activity,
        kind: 'evidence_fallback' as const,
        specialist: 'Evidence validation fallback',
        status: 'Completed',
        summary: 'Product sale-date availability is unverified.',
        hypotheses: [
          {
            cause: 'Product exists now; sale-date availability is unverified',
            verdict: 'inconclusive',
            reasoning: 'No effective-date history is recorded.',
            cited_ids: ['product-ref-1'],
          },
        ],
      },
    };
    expect(agentRunNoResultMessage([event, deterministicEvidenceReview], false)).toBe(
      'The agent returned no conclusion. Evidence checks found cited records; review the findings below before deciding.'
    );
    const providerFailure = {
      ...event,
      specialist_activity: {
        ...event.specialist_activity,
        failure_summary:
          'Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.',
      },
    };
    expect(latestAgentRunFailureSummary([providerFailure])).toBe(
      'Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.'
    );
    const unavailableSpecialist = {
      ...event,
      id: 'specialist-run-unavailable',
      specialist_activity: {
        ...event.specialist_activity,
        kind: 'specialist_run' as const,
        specialist: 'item_master',
        status: 'Agent unavailable; deterministic investigation remains active',
      },
    };
    expect(latestAgentRunHasNoResult([unavailableSpecialist])).toBe(true);
    expect(agentRunNoResultMessage([unavailableSpecialist], false)).toBe(
      'Agent review unavailable. Automated checks found no cause.'
    );
    expect(agentRunNoResultMessage([unavailableSpecialist], false, true)).toBe(
      'AI specialist unavailable. Required source data is missing, so the cause remains unconfirmed. Review source checks under Activity & notes.'
    );
    const specialistNoFinding = {
      ...unavailableSpecialist,
      id: 'specialist-run-no-finding',
      specialist_activity: {
        ...unavailableSpecialist.specialist_activity,
        status: 'Agent returned no grounded result',
      },
    };
    expect(agentRunNoResultMessage([specialistNoFinding], false)).toBe(
      'No finding returned. Keep the case under human review; rerun when new evidence arrives or a failed lookup is fixed.'
    );
    const fallbackFinding = {
      ...event,
      id: 'fallback-finding',
      seq: 4,
      specialist_activity: {
        kind: 'evidence_fallback' as const,
        specialist: 'Evidence validation fallback',
        exception_types: ['SKU_NOT_FOUND'],
        status: 'Completed',
        summary: 'The linked POS status explains why the normalized Product code is blank.',
        hypotheses: [
          {
            cause: 'POS status or source mapping suppressed the Product code',
            verdict: 'supported',
            reasoning: 'The linked source record says NOT_FOR_SALE.',
            cited_ids: ['pos-record-17'],
          },
        ],
        contradictions: [],
        missing_evidence: [],
        steps: ['get_source_record'],
        step_statuses: [],
      },
    };
    expect(agentRunNoResultMessage([unavailableSpecialist, fallbackFinding], false)).toBe(
      'Agent review unavailable. Product catalog specialist checks recorded findings; review them before deciding.'
    );
    expect(agentRunNoResultMessage([specialistNoFinding, fallbackFinding], false)).toBe(
      'The agent returned no conclusion. Evidence checks found cited records; review the findings below before deciding.'
    );
    expect(agentRunNoResultMessage([event], true)).toBe(
      'The latest agent run returned no result. Existing findings remain below; review their cited evidence before relying on them.'
    );
    expect(agentRunNoResultMessage([providerFailure], true)).toBe(
      'Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.'
    );
    expect(
      agentRunSummary(
        '',
        'No result returned',
        [],
        providerFailure.specialist_activity.failure_summary
      )
    ).toBe('Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.');
    expect(agentRunSummary('', 'No result returned')).toBe(
      'Review the source records or rerun when new evidence is available.'
    );
    expect(
      agentRunSummary(
        'A long narrative with multiple details that repeat the checks below. More explanation.',
        'Completed',
        [
          { cause: 'POS retransmission', verdict: 'inconclusive' },
          { cause: 'Duplicate sale', verdict: 'inconclusive' },
        ]
      )
    ).toBe('No cause confirmed; 2 candidate causes remain inconclusive.');
    expect(
      agentRunSummary('A long narrative that is redundant.', 'Completed', [
        { cause: 'POS retransmission', verdict: 'supported' },
      ])
    ).toBe('Evidence supports POS retransmission. Review the cited records before deciding.');
    expect(
      latestAgentRunHasNoResult([
        event,
        {
          ...event,
          id: 'agent-run-complete',
          seq: 4,
          specialist_activity: {
            ...event.specialist_activity,
            status: 'Completed',
            summary: 'Evidence was reviewed and a result was returned.',
          },
        },
      ])
    ).toBe(false);
  });

  const plan = (seq: number) => ({
    id: `plan-${seq}`,
    seq,
    event_type: 'SPECIALIST_ROUTING_PLAN',
    actor: 'specialist-orchestrator',
    description: 'Specialists selected',
    created_at: '2026-10-01T10:00:00Z',
    specialist_activity: {
      kind: 'routing_plan' as const,
      selected: [],
      deferred_exception_types: [],
      deferred_specialist_reviews: [],
    },
  });
  const run = (seq: number, specialist: string, verdict: string) => ({
    id: `run-${seq}`,
    seq,
    event_type: 'SPECIALIST_AGENT_RUN',
    actor: `specialist:${specialist}`,
    description: 'Specialist review completed',
    created_at: '2026-10-01T10:01:00Z',
    specialist_activity: {
      kind: 'specialist_run' as const,
      specialist,
      exception_types: ['DUPLICATE_SALES'],
      status: 'Completed',
      summary: 'Review completed',
      hypotheses: [
        {
          cause: 'POS retransmission',
          verdict,
          reasoning: 'Compared the cited source records.',
          cited_ids: ['POS-1'],
        },
      ],
      contradictions: [],
      missing_evidence: [],
    },
  });

  it('blocks only direct contradictions, while inconclusive reviews remain visible warnings', () => {
    const priorConflict = [
      run(50, 'duplicate_identity', 'supported'),
      run(51, 'source_completeness', 'inconclusive'),
    ];
    const currentConflict = [
      ...priorConflict,
      plan(100),
      run(110, 'duplicate_identity', 'supported'),
      run(111, 'source_completeness', 'inconclusive'),
    ];
    const conflicts = specialistDisagreements(currentConflict);

    expect(conflicts).toHaveLength(0);
    expect(specialistInconclusiveFindings(currentConflict)).toHaveLength(1);
    expect(canApproveRecommendation('Ready for Decision', conflicts)).toBe(true);
    expect(canApproveRecommendation('Ready for Decision', [])).toBe(true);
    expect(canApproveRecommendation('Ready for Decision', [], 1)).toBe(false);
    expect(canApproveRecommendation('Awaiting Evidence', [])).toBe(false);

    const laterConsistentRun = [
      ...currentConflict,
      plan(200),
      run(210, 'duplicate_identity', 'supported'),
      run(211, 'source_completeness', 'supported'),
    ];
    expect(specialistDisagreements(laterConsistentRun)).toEqual([]);

    const directContradiction = [
      plan(200),
      run(210, 'duplicate_identity', 'supported'),
      run(211, 'source_completeness', 'contradicted'),
    ];
    const directConflicts = specialistDisagreements(directContradiction);
    expect(directConflicts).toHaveLength(1);
    expect(canApproveRecommendation('Ready for Decision', directConflicts)).toBe(false);
    expect(specialistDisagreements(directContradiction, ['pos RETRANSMISSION'])).toEqual([]);
    expect(
      canApproveRecommendation(
        'Ready for Decision',
        specialistDisagreements(directContradiction, ['POS retransmission'])
      )
    ).toBe(true);
  });

  it('uses the newest run when a specialist retries within the current routing plan', () => {
    const newestFirst = [
      run(212, 'source_completeness', 'supported'),
      run(211, 'duplicate_identity', 'supported'),
      run(210, 'duplicate_identity', 'inconclusive'),
      plan(200),
    ];

    expect(specialistDisagreements(newestFirst)).toEqual([]);
    expect(
      canApproveRecommendation('Ready for Decision', specialistDisagreements(newestFirst))
    ).toBe(true);
  });

  it('only permits recommendation approval after the investigation is decision-ready', () => {
    for (const status of [
      'Pending',
      'In Progress',
      'Awaiting Evidence',
      'Escalation Required',
      'Needs Review',
      'Resolved',
      'Unknown future status',
    ]) {
      expect(canApproveRecommendation(status, [])).toBe(false);
    }
    expect(canApproveRecommendation('Ready for Decision', [])).toBe(true);
    expect(canApproveRecommendation('Ready for Decision', [], 0, true)).toBe(false);
    expect(
      canApproveRecommendation('Ready for Decision', [
        { cause: 'Payment missing', specialists: [['bank_treasury', 'supported']] },
      ])
    ).toBe(false);
  });

  it('lets a Sales Auditor resolve a cited specialist conflict without granting Finance approval', async () => {
    const caseId = 'case-duplicate-specialist-conflict';
    let conflictResolved = false;
    const evidenceConflict = {
      id: 'conflict-specialist-1',
      investigation_id: 'investigation-1',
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
      status: 'Open',
      selected_side: null,
      resolution_reason: null,
      resolved_by: null,
      resolved_at: null,
      created_at: '2026-10-01T10:02:00Z',
    };
    const run = (
      id: string,
      seq: number,
      specialist: string,
      verdict: string,
      evidenceId: string
    ) => ({
      id,
      seq,
      event_type: 'SPECIALIST_AGENT_RUN',
      actor: `specialist:${specialist}`,
      description: 'Specialist review completed',
      created_at: '2026-10-01T10:01:00Z',
      specialist_activity: {
        kind: 'specialist_run',
        specialist,
        exception_types: ['DUPLICATE_SALES'],
        status: 'Completed',
        summary: `${specialist} reviewed the candidate pair.`,
        hypotheses: [
          {
            cause: 'POS retransmission',
            verdict,
            reasoning:
              verdict === 'supported'
                ? 'The source identity matches, but the item fingerprints differ.'
                : verdict === 'contradicted'
                  ? 'The source records have different identifiers and represent separate sales.'
                  : 'The differing amount means the records cannot yet be confirmed as copies.',
            cited_ids: [evidenceId],
          },
        ],
        contradictions: [],
        missing_evidence: [],
      },
    });
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: () => ({
        case: {
          id: caseId,
          case_number: 'CASE-DUP-CONFLICT',
          status: 'In Review',
          case_type: 'Duplicate Sales',
          business_date: '2026-10-01',
          store_id: 'S1',
          currency: 'USD',
          amount_needs_review: false,
          total_exception_amount: '40.00',
          total_exposure: '40.00',
          investigation_status: conflictResolved ? 'Ready for Decision' : 'Conflict',
          evidence_completeness: 100,
          assigned_to: 'finance.one',
          priority: 'High',
          sla_due_at: null,
          snoozed_until: null,
          created_at: '2026-10-01T10:00:00Z',
        },
        exceptions: [
          {
            id: 'exception-duplicate-conflict',
            case_id: caseId,
            exception_type: 'DUPLICATE_SALES',
            exception_family: 'Duplicate',
            source_system: 'POS',
            detection_rule_id: 'duplicate-source-identity',
            detection_rule_name: 'Repeated POS transaction identity',
            balance_level: 'Store',
            balance_dimension: 'S1',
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
      }),
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/evidence-conflicts`]: () => [
        { ...evidenceConflict, status: conflictResolved ? 'Resolved' : 'Open' },
      ],
      [`GET /api/cases/${caseId}/timeline`]: [
        {
          id: 'duplicate-plan',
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
        run('duplicate-review-1', 110, 'duplicate_identity', 'supported', 'POS-COPY-9'),
        run('duplicate-review-2', 111, 'pos_oms_integrity', 'contradicted', 'POS-ORIGINAL-4'),
      ],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        records: [],
        sources: ['POS'],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      [`POST /api/cases/${caseId}/evidence-conflicts/${evidenceConflict.id}/resolve`]: (config) => {
        conflictResolved = true;
        return {
          id: evidenceConflict.id,
          status: 'Resolved',
          selected_side: (config?.data as { side: string }).side,
          investigation_status: 'Ready for Decision',
        };
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst', 'manager.one'),
      routes
    );

    expect(
      await screen.findByText(/Specialists disagree on POS retransmission/)
    ).toBeInTheDocument();
    const nextStep = screen.getByRole('region', { name: 'Next step' });
    expect(within(nextStep).getAllByText('Manual review', { exact: true })).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Approve manual review' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(
      await screen.findByText('Conflicting evidence needs an analyst decision')
    ).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Select this finding' })[0]).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Resolution rationale'),
      'The register event and original receipt establish separate sales.'
    );
    await userEvent.click(screen.getAllByRole('button', { name: 'Select this finding' })[0]);
    await waitFor(() =>
      expect(
        calls('post', `/api/cases/${caseId}/evidence-conflicts/${evidenceConflict.id}/resolve`)
      ).toHaveLength(1)
    );
    expect(
      calls('post', `/api/cases/${caseId}/evidence-conflicts/${evidenceConflict.id}/resolve`)[0][1]
    ).toEqual({
      side: 'left',
      rationale: 'The register event and original receipt establish separate sales.',
    });
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));
    const approve = await screen.findByRole('button', { name: 'Approve manual review' });
    expect(approve).toBeDisabled();
    expect(approve).toHaveAttribute(
      'title',
      'Finance or an administrator must approve recommendations.'
    );
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(
      await screen.findByRole('link', { name: 'Open cited evidence POS-COPY-9' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Open cited evidence POS-ORIGINAL-4' })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/different identifiers and represent separate sales/)
    ).toBeInTheDocument();
    const citedEvidence = screen.getByRole('link', { name: 'Open cited evidence POS-COPY-9' });
    expect(citedEvidence).toHaveAttribute('href', '#records');
    await userEvent.click(citedEvidence);
    expect(screen.getByRole('button', { name: /Records & evidence/ })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });
});

describe('Case detail: scenario review guidance', () => {
  it.each(scenarios)(
    'selects review guidance for $name',
    ({ caseType, exceptionType, focus, evidence }) => {
      const guidance = caseReviewFocus(caseType, [exceptionType]);
      expect(guidance.title).toBe(focus);
      expect(guidance.checks.join(' ')).toContain(evidence);
    }
  );

  it.each(scenarios)(
    'shows scenario-specific guidance in the review panel for $name',
    async ({ caseType, exceptionType, focus, evidence }) => {
      render(<CaseReviewFocus focus={caseReviewFocus(caseType, [exceptionType])} />);
      const panel = screen.getByRole('region', { name: 'Review focus' });
      expect(within(panel).getByText(focus)).toBeInTheDocument();
      expect(
        within(panel).getByText(
          `Checks (${caseReviewFocus(caseType, [exceptionType]).checks.length})`
        )
      ).toBeVisible();
      expect(within(panel).getByText(evidence)).toBeInTheDocument();
    }
  );

  it('keeps every exception branch visible in a mixed case', () => {
    const focuses = caseReviewFocuses('Mixed reconciliation findings', [
      'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
      'MISSING_DEPOSIT',
      'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
    ]).map((item) => ({ ...item, label: item.exceptionType }));

    expect(focuses).toHaveLength(2);
    expect(focuses[0].count).toBe(2);
    render(<CaseReviewFocus focus={caseReviewFocus('', [])} focuses={focuses} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    expect(
      within(panel).getByRole('region', {
        name: 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER review focus',
      })
    ).toHaveTextContent('Review the possible duplicate order without excluding either sale');
    expect(
      within(panel).getByRole('region', { name: 'MISSING_DEPOSIT review focus' })
    ).toHaveTextContent('Match the bank movement to the declared deposit');
    expect(within(panel).getByText('SHOPIFY_POSSIBLE_DUPLICATE_ORDER (2)')).toBeInTheDocument();
  });

  it('distinguishes a POS-supplied unknown SKU from a blank POS item code', () => {
    const focus = caseReviewFocus('Unknown Item', ['SKU_NOT_FOUND']);
    expect(focus.detail).toContain('correct it to a confirmed active Product');
    expect(focus.detail).toContain('wait for approved setup, then re-audit');
    expect(focus.detail).toContain('correct the source record and sync it before re-audit');
    expect(focus.detail.toLowerCase()).not.toContain('request evidence');
    expect(focus.detail).toContain('Never guess a replacement');
    expect(focus.checks).toEqual([
      'POS product code and receipt line',
      'Product status and setup timing',
    ]);
  });

  it('keeps possible duplicate orders in review while exact copies require full fingerprint checks', () => {
    const possible = caseReviewFocus('Shopify Possible Duplicate Order', [
      'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
    ]);
    expect(possible.detail).toContain('only a candidate');
    expect(possible.detail).toContain('Keep both orders in the day total');
    expect(possible.checks).toContain(
      'Keep both orders counted until a Sales Auditor confirms the duplicate'
    );

    const exact = caseReviewFocus('Shopify Duplicate Order', ['SHOPIFY_DUPLICATE_ORDER']);
    expect(exact.detail).toContain('one unique original');
    expect(exact.detail).toContain('complete transaction fingerprint');
    expect(exact.detail).toContain(
      'Any difference or missing detail keeps the case in human review'
    );
  });

  it('treats a no-sale reason code as a recorded claim, not verified intent', () => {
    const focus = caseReviewFocus('Excessive No-Sales', ['NOSALE_EXCESS']);
    expect(focus.detail).toContain('recorded reason code is a source claim, not proof of intent');
    expect(focus.checks).toContain('Count and limit for each register');
    expect(focus.checks).toContain('Recorded reason codes and corroborating evidence');
  });

  it('keeps a possible Shopify duplicate on the manual-review path', async () => {
    const caseId = 'case-shopify-possible-duplicate';
    const caseDetail = {
      case: {
        id: caseId,
        case_number: 'DEMO-SC-SHOPIFY-42',
        status: 'In Review',
        case_type: 'Scenario demonstration',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '40.00',
        total_exposure: '40.00',
        investigation_status: 'Ready for Decision',
        evidence_completeness: 100,
        assigned_to: 'finance.one',
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [
        {
          id: 'exception-shopify-possible',
          case_id: caseId,
          exception_type: 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
          exception_family: 'Duplicate',
          source_system: 'Shopify',
          detection_rule_id: 'shopify-possible-duplicate',
          detection_rule_name: 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
          balance_level: 'Store',
          balance_dimension: 'S1',
          exception_amount: '40.00',
          estimated_exposure: '40.00',
          severity: 'Medium',
          close_impact: 'Yes',
          status: 'Open',
        },
        {
          id: 'exception-shopify-revision',
          case_id: caseId,
          exception_type: 'SHOPIFY_ORDER_REVISION_REVIEW',
          exception_family: 'Transaction Audit',
          source_system: 'Shopify',
          detection_rule_id: 'SHOPIFY_ORDER_REVISION',
          detection_rule_name: 'Shopify order financial revision',
          balance_level: 'Store',
          balance_dimension: 'S1',
          exception_amount: '0.00',
          estimated_exposure: '0.00',
          severity: 'Medium',
          close_impact: 'Yes',
          status: 'Open',
        },
      ],
      findings: [
        {
          id: 'finding-shopify-possible',
          investigation_id: 'investigation-shopify-possible',
          finding_type: 'Inconclusive',
          confidence: 'Low',
          conclusion: 'The order similarity does not prove that either order is a duplicate.',
          supporting_rationale:
            'The candidate orders have different Shopify IDs. Similar amount and customer fields are not proof of one purchase or a duplicate payment.',
        },
        {
          id: 'finding-old-investigation',
          investigation_id: 'investigation-old',
          finding_type: 'Supported Finding',
          confidence: 'High',
          conclusion: 'An older investigation found a separate payment timing issue.',
          supporting_rationale: 'This finding belongs to an earlier review.',
          created_at: '2026-09-30T10:05:00Z',
        },
      ],
      recommendations: [
        {
          id: 'recommendation-shopify-manual',
          investigation_id: 'investigation-shopify-possible',
          disposition_type: 'Escalation',
          action_class: 'Manual Review',
          expected_workflow: 'Confirm with the merchant before excluding either order.',
          financial_impact: '0',
          confidence: 'Medium',
          status: 'Proposed',
        },
      ],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: caseDetail,
      [`GET /api/demo-scenarios/${caseId}/comparison`]: {
        status: 'review',
        unsupported_claims: ['Payment retry created a second order'],
        missing_expected: [],
        unassessed_expected: ['Double checkout'],
        verdict_mismatches: ['Customer typo (expected contradicted, got inconclusive)'],
        state_mismatches: [
          'investigation status (expected Awaiting Evidence, got Ready for Decision)',
        ],
      },
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [
        {
          id: 'investigation-shopify-possible',
          seq: 1,
          event_type: 'agent_run',
          actor: 'Investigation agent',
          description: 'Reviewed candidate order records.',
          created_at: '2026-10-01T10:05:00Z',
          specialist_activity: {
            kind: 'agent_run',
            specialist: 'Investigation agent',
            exception_types: ['SHOPIFY_POSSIBLE_DUPLICATE_ORDER'],
            status: 'completed',
            summary: 'Order similarity remains inconclusive.',
            hypotheses: [
              {
                cause: 'The order similarity does not prove that either order is a duplicate.',
                verdict: 'inconclusive',
                reasoning: 'No payment evidence connects the two order records.',
                cited_ids: ['tx-order-1', 'tx-order-2'],
              },
            ],
            contradictions: [],
            missing_evidence: [],
          },
        },
      ],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: false,
        message: 'Source records from the Shopify orders under review.',
        sources: ['Shopify'],
        records: [
          {
            transaction_id: 'tx-order-1',
            source_record_id: 'source-record-101',
            source_system: 'Shopify',
            transaction_type: 'Order',
            business_date: '2026-10-01',
            event_timestamp: '2026-10-01T10:00:00Z',
            amount: '40.00',
            currency: 'USD',
            payment_reference: 'ORDER-101',
            settlement_reference: null,
            settlement_date: null,
            reconciliation_status: 'Exception',
            source_lineage: 'shopify-source',
          },
          {
            transaction_id: 'tx-order-2',
            source_record_id: 'source-record-102',
            source_system: 'Shopify',
            transaction_type: 'Order',
            business_date: '2026-10-01',
            event_timestamp: '2026-10-01T10:00:00Z',
            amount: '40.00',
            currency: 'USD',
            payment_reference: 'ORDER-102',
            settlement_reference: null,
            settlement_date: null,
            reconciliation_status: 'Exception',
            source_lineage: 'shopify-source',
          },
        ],
        next_cursor: null,
      },
      [`GET /api/cases/${caseId}/shopify-duplicates/candidates`]: {
        pairs: [
          {
            transaction_ids: ['tx-order-1', 'tx-order-2'],
            labels: ['Order 1001 · 10:00 · USD 40', 'Order 1002 · 10:03 · USD 40'],
          },
        ],
      },
      [`GET /api/cases/${caseId}/shopify-revisions`]: {
        revisions: [
          {
            transaction_id: 'tx-order-1',
            business_date: '2026-10-01',
            currency: 'USD',
            original: { amount: '40.00', currency: 'USD', financial_status: 'paid' },
            revision: {
              source_record_id: 'revision-record-1',
              received_at: '2026-10-02T10:00:00Z',
              amount: '40.00',
              currency: 'USD',
              financial_status: 'voided',
              cancelled_at: '2026-10-02T09:50:00Z',
              cancel_reason: 'customer',
              lines: [],
              discounts: [],
              taxes: [],
              tenders: [],
            },
          },
        ],
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      'POST /api/decisions': {},
      [`POST /api/cases/${caseId}/shopify-duplicates/confirm-distinct`]: {},
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );
    expect(
      await screen.findByText('Review the possible duplicate order without excluding either sale')
    ).toBeInTheDocument();
    const exceptionTable = screen.getByRole('columnheader', { name: 'Rule' }).closest('table');
    expect(
      within(exceptionTable!).getAllByRole('cell', {
        name: 'Shopify possible duplicate order',
      })
    ).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
    const duplicateFocus = screen.getByRole('region', {
      name: 'Shopify possible duplicate order review focus',
    });
    expect(
      within(duplicateFocus).getByText(
        'Keep both orders counted until a Sales Auditor confirms the duplicate'
      )
    ).toBeVisible();
    expect(
      screen.getByText('Agent result differs from the synthetic scenario labels.')
    ).toBeInTheDocument();
    expect(screen.getByText(/Payment retry created a second order/)).toBeInTheDocument();
    expect(screen.getByText(/Labeled cause not assessed/)).toHaveTextContent('Double checkout');
    expect(screen.getByText(/Labeled verdict mismatch/)).toHaveTextContent(
      'expected contradicted, got inconclusive'
    );
    expect(screen.getByText(/Workflow outcome mismatch/)).toHaveTextContent(
      'expected Awaiting Evidence, got Ready for Decision'
    );
    expect(
      screen.getAllByText('The order similarity does not prove that either order is a duplicate.')
    ).toHaveLength(1);
    expect(screen.getByText('Escalation')).toBeInTheDocument();
    expect(screen.getByText('Manual review', { exact: true })).toBeInTheDocument();
    expect(
      screen.getByText(/Confirm with the merchant before excluding either order/)
    ).toBeInTheDocument();
    const investigationFindings = screen.getByRole('region', {
      name: 'Investigation findings',
    });
    const approveManualReview = screen.getByRole('button', { name: 'Approve manual review' });
    expect(
      Boolean(
        approveManualReview.compareDocumentPosition(investigationFindings) &
        Node.DOCUMENT_POSITION_PRECEDING
      )
    ).toBe(true);
    expect(
      within(investigationFindings).getByRole('heading', { name: 'Investigation findings' })
    ).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Other agent findings' })).toBeVisible();
    expect(screen.getByText(/Investigation run investigation-old/)).toBeVisible();
    expect(investigationFindings.querySelector('details, summary')).toBeNull();
    expect(
      within(investigationFindings).getByText(
        /Similar amount and customer fields are not proof of one purchase or a duplicate payment/
      )
    ).toBeVisible();
    expect(within(investigationFindings).getByText(/Cited records:/)).toBeVisible();
    expect(
      within(investigationFindings).getByText('Shopify Order ORDER-101 · USD $40.00 · 2026-10-01')
    ).toBeVisible();
    expect(
      within(investigationFindings).getByText('Shopify Order ORDER-102 · USD $40.00 · 2026-10-01')
    ).toBeVisible();
    const citedRecordLink = within(investigationFindings).getByRole('link', {
      name: 'Open cited record source-record-101',
    });
    expect(citedRecordLink).toHaveAttribute('href', '/transactions/tx-order-1#source-record');
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const sourceTable = screen
      .getByRole('columnheader', { name: 'Source record ID' })
      .closest('table');
    expect(sourceTable).not.toBeNull();
    expect(
      within(sourceTable!).getByRole('columnheader', { name: 'References' })
    ).toBeInTheDocument();
    expect(within(sourceTable!).getByText('Payment ORDER-101')).toBeVisible();
    expect(within(sourceTable!).getByText('source-record-101')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));
    const currentInvestigationFindings = screen.getByRole('region', {
      name: 'Investigation findings',
    });
    expect(
      within(currentInvestigationFindings).queryByText(
        'An older investigation found a separate payment timing issue.'
      )
    ).toBeNull();
    expect(screen.getByRole('button', { name: 'Approve manual review' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Confirm the orders are distinct' })
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Shopify order revision' })).toBeInTheDocument();
    expect(
      screen.getByRole('link', {
        name: 'Propose correction for Shopify revision revision-record-1',
      })
    ).toHaveAttribute(
      'href',
      '/corrections/new?transaction_id=tx-order-1&source_record_id=revision-record-1'
    );
    expect(screen.getByText('Voided')).toBeInTheDocument();
    expect(screen.getByText(/original canonical order remains active/i)).toBeInTheDocument();
    await userEvent.type(
      screen.getByLabelText('Customer or merchant confirmation reference'),
      'merchant-ticket-1001'
    );
    await userEvent.type(
      screen.getByLabelText(/Review rationale/),
      'Merchant confirmed each order was an intentional separate purchase.'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Record confirmed distinct' }));
    await waitFor(() =>
      expect(
        calls('post', `/api/cases/${caseId}/shopify-duplicates/confirm-distinct`)
      ).toHaveLength(1)
    );
    expect(calls('post', `/api/cases/${caseId}/shopify-duplicates/confirm-distinct`)[0][1]).toEqual(
      {
        transaction_ids: ['tx-order-1', 'tx-order-2'],
        confirmation_reference: 'merchant-ticket-1001',
        rationale: 'Merchant confirmed each order was an intentional separate purchase.',
      }
    );
    expect(
      screen.queryByRole('button', { name: /exclude|merge|refund|cancel/i })
    ).not.toBeInTheDocument();

    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();
    expect(calls('post', '/api/decisions')).toHaveLength(0);
  }, 10_000);
});

describe('Case detail: POS-supplied unknown item evidence', () => {
  it('shows the POS and catalog record IDs and keeps correction behind review and re-audit', async () => {
    const caseId = 'case-pos-item-not-found';
    let finishOlderEvidence!: (value: unknown) => void;
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: {
        case: {
          id: caseId,
          case_number: 'CASE-ITEM-404',
          status: 'Open',
          case_type: 'Unknown Item',
          business_date: '2026-10-01',
          store_id: 'S1',
          currency: 'USD',
          amount_needs_review: false,
          total_exception_amount: '12.00',
          total_exposure: '12.00',
          investigation_status: 'In Investigation',
          evidence_completeness: 100,
          assigned_to: 'finance.one',
          priority: 'High',
          sla_due_at: null,
          snoozed_until: null,
          created_at: '2026-10-01T10:00:00Z',
        },
        exceptions: [
          {
            id: 'exception-item-404',
            case_id: caseId,
            exception_type: 'SKU_NOT_FOUND',
            exception_family: 'Item',
            source_system: 'POS',
            detection_rule_id: 'item-master-lookup',
            detection_rule_name: 'POS item not found in active catalog',
            balance_level: 'Store',
            balance_dimension: 'S1',
            exception_amount: '12.00',
            estimated_exposure: '12.00',
            severity: 'High',
            close_impact: 'Yes',
            status: 'Open',
          },
        ],
        findings: [],
        recommendations: [
          {
            id: 'recommendation-item-404',
            case_id: caseId,
            investigation_id: 'demo-scenario-item-404',
            disposition_type: 'Correction',
            action_class: 'Manual Review',
            expected_workflow: '',
            financial_impact: '12.00',
            confidence: 'Low',
            status: 'Proposed',
          },
        ],
        decisions: [],
        truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
        next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
      },
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: (config) =>
        config?.params?.skip
          ? new Promise((resolve) => {
              finishOlderEvidence = resolve;
            })
          : new WithHeaders(
              [
                {
                  id: 'item-catalog-evidence-1',
                  evidence_type: 'POS item code and active catalog snapshot',
                  status: 'Complete',
                  source_system: 'POS and Item Catalog',
                  retrieved_at: '2026-10-01T10:15:00Z',
                  source_record_ids: ['POS-LINE-17', 'CATALOG-SNAPSHOT-402'],
                  source_details: [
                    {
                      source_record_id: 'POS-LINE-17',
                      transaction_id: 'tx-item-17',
                      source_type: 'POS',
                      payment_reference: 'PAY-17',
                      authority_check: 'Authorized source match',
                      decision: 'Matched',
                      decision_type: 'Manual reconciliation',
                      actor: 'finance.one',
                      decided_at: '2026-10-01T10:30:00Z',
                      rationale: 'The receipt and catalog snapshot identify the same sale.',
                    },
                  ],
                  findings: [
                    {
                      cause: 'Item not yet in the Product table at transaction time',
                      verdict: 'inconclusive',
                      observation:
                        'POS sent item code D6F3EE54F1A-SKU-LATE. It is absent from the available Product table snapshot, but effective-date history is not recorded, so applicability on 2026-10-01 remains unverified.',
                      cited_ids: ['POS-LINE-17', 'CATALOG-SNAPSHOT-402'],
                      producer: 'item_master',
                    },
                  ],
                },
                {
                  id: 'item-catalog-evidence-2',
                  evidence_type: 'Product table lookup',
                  status: 'Complete',
                  source_system: 'Product table',
                  retrieved_at: '2026-10-01T10:16:00Z',
                  source_record_ids: ['CATALOG-SNAPSHOT-402', 'PRODUCT-RECORD-LOOKUP-4'],
                  findings: [
                    {
                      cause: 'Item not yet in the Product table at transaction time',
                      verdict: 'inconclusive',
                      observation:
                        'POS sent item code D6F3EE54F1A-SKU-LATE. It is absent from the available Product table snapshot, but effective-date history is not recorded, so applicability on 2026-10-01 remains unverified.',
                      cited_ids: ['CATALOG-SNAPSHOT-402', 'PRODUCT-RECORD-LOOKUP-4'],
                      producer: 'item_master',
                    },
                    {
                      cause: 'Item not yet in the Product table at transaction time',
                      verdict: 'inconclusive',
                      observation:
                        'The investigation agent also found that the Product is absent from the current snapshot, but sale-date status remains unverified.',
                      cited_ids: ['POS-LINE-17', 'PRODUCT-RECORD-LOOKUP-4', 'tx-item-17'],
                      producer: 'investigation-agent',
                    },
                  ],
                },
              ],
              { 'x-has-more': 'true' }
            ),
      [`GET /api/cases/${caseId}/timeline`]: [
        {
          id: 'item-catalog-agent-check',
          seq: 2,
          event_type: 'AGENT_EVIDENCE_FALLBACK',
          actor: 'evidence-validation-fallback',
          description: 'Read-only Product lookup recorded current status and setup timing.',
          created_at: '2026-10-02T10:05:00Z',
          specialist_activity: {
            kind: 'evidence_fallback',
            specialist: 'Evidence validation fallback',
            exception_types: ['SKU_NOT_FOUND'],
            status: 'Completed',
            summary:
              'The Product is currently active, but its update was after this case was raised and effective-date history is not recorded.',
            hypotheses: [
              {
                cause: 'POS status or source mapping suppressed the Product code',
                verdict: 'supported',
                reasoning:
                  'The linked POS record says NOT_FOR_SALE omitted the Product code; Product existence and sale-date status remain unverified.',
                cited_ids: ['pos-record-17'],
              },
            ],
            contradictions: [],
            missing_evidence: [],
            steps: ['lookup_item_catalog', 'get_source_record'],
            step_statuses: [
              {
                tool: 'lookup_item_catalog',
                status: 'completed',
                records_returned: 1,
                observation: {
                  catalog_status: 'applied_snapshot',
                  catalog_source: 'Applied Product catalog',
                  catalog_revision: 12,
                  effective_date_support: 'not_recorded',
                  items: [
                    {
                      item_code: 'D6F3EE54F1A-SKU-LATE',
                      status: 'active',
                      name: 'Catalog item added after detection',
                      updated_at: '2026-10-02T10:00:00Z',
                      updated_after_case_detection: true,
                      effective_date_support: 'not_recorded',
                      catalog_snapshot_id: 'PRODUCT-CATALOG-12',
                      source_record_ids: ['SOURCE-RECEIPT-17'],
                      transaction_line_ids: ['LINE-17'],
                    },
                  ],
                },
              },
              {
                tool: 'get_source_record',
                status: 'completed',
                records_returned: 1,
                observation: {
                  source_record_id: 'pos-record-17',
                  source_system: 'POS',
                  status: 'Processed',
                  source_context: {
                    item_code: 'POS-SKU-17',
                    item_status: 'NOT_FOR_SALE',
                    item_status_effect: 'Product code omitted from normalized transaction',
                  },
                },
              },
            ],
          },
        },
      ],
      [`GET /api/cases/${caseId}/collaboration`]: {
        notes: [],
        evidence_requests: [
          {
            id: 'manual-evidence-1',
            requirement: 'POS item code and active catalog snapshot',
            requested_from: 'Self-supplied',
            status: 'Fulfilled',
            created_at: '2026-10-01T10:20:00Z',
            response: 'Store journal confirms the barcode entered at POS.',
            fulfilled_by: 'finance.one',
            fulfilled_at: '2026-10-01T10:25:00Z',
          },
        ],
      },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        has_more: false,
        records: [
          {
            transaction_id: 'tx-item-17',
            source_system: 'POS',
            source_record_key: 'pos-record-17',
            source_record_id: 'POS-EXTERNAL-17',
            transaction_type: 'Sale',
            transaction_number: 'TX-17',
            register_id: 'R-14',
            cashier_id: 'C-4',
            business_date: '2026-10-01',
            event_timestamp: '2026-10-01T10:00:00Z',
            settlement_date: '2026-10-01',
            amount: '12.00',
            currency: 'USD',
            reconciliation_status: 'Exception',
            source_lineage: 'pos-map-v1',
            lines: [
              {
                line_no: 1,
                item_code: 'D6F3EE54F1A-SKU-LATE',
                description: 'Catalog item added after detection',
                quantity: '1',
                unit_price: '12.00',
                gross_amount: '12.00',
                tax_code: null,
                tax_amount: '0.00',
              },
            ],
            tenders: [{ tender_type: 'Cash', amount: '12.00', reference: 'PAY-17' }],
          },
        ],
        sources: ['POS', 'Item Catalog'],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    const financeView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    expect(await screen.findByText('Identify the missing or unknown product')).toBeInTheDocument();
    expect(screen.getByText(/Checks/)).toBeVisible();
    const itemRecommendation = screen.getByRole('region', { name: 'Next step' });
    expect(within(itemRecommendation).getByText('Scenario guidance')).toBeVisible();
    expect(
      within(itemRecommendation).queryByRole('region', { name: 'Product resolution paths' })
    ).not.toBeInTheDocument();
    const paths = screen.getByRole('region', {
      name: 'Product resolution paths',
    });
    expect(within(paths).getByRole('table', { name: 'Product resolution paths' })).toBeVisible();
    expect(
      within(paths).getByRole('heading', { name: /Conflicting Product evidence/ })
    ).toBeVisible();
    expect(
      within(paths).getByText(
        /POS reports Product code POS-SKU-17, while the normalized transaction line uses D6F3EE54F1A-SKU-LATE/
      )
    ).toBeVisible();
    expect(within(paths).queryByRole('row', { name: /POS code may be wrong/ })).toBeNull();
    expect(within(paths).queryByRole('row', { name: /Product may be missing/ })).toBeNull();
    expect(
      within(paths).getByRole('row', { name: /POS and normalized Product codes differ/ })
    ).toBeVisible();
    expect(
      within(paths).queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
    expect(
      within(paths).queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(within(paths).getByText('D6F3EE54F1A-SKU-LATE', { exact: true })).toBeVisible();
    expect(
      within(paths).queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(
      within(paths).getByRole('link', { name: 'Open Store Day' }).parentElement
    ).toHaveTextContent(
      /Next: rerun transaction audit.*re-total Store Day.*submit for Finance recheck/i
    );
    expect(
      within(paths).getByText(/all linked lines pass Product validation/).parentElement
    ).toHaveTextContent(
      'Close when: all linked lines pass Product validation, Store Day totals are current, Finance approves, and synced Products are valid on the sale date.'
    );
    expect(within(paths).getByRole('link', { name: 'Open Store Day' })).toHaveAttribute(
      'href',
      '/store-days/S1/2026-10-01'
    );
    const conflictRow = within(paths).getByRole('row', {
      name: /POS and normalized Product codes differ/,
    });
    expect(conflictRow.textContent).toMatch(
      /POS reports POS-SKU-17; the transaction line uses D6F3EE54F1A-SKU-LATE.*Do not propose Product setup or a correction until the codes are reconciled/i
    );
    expect(screen.getByRole('heading', { name: 'Recheck linked transactions' })).toBeVisible();
    expect(
      screen.getByText(
        'Recheck is unavailable until complete linked transaction records are loaded. Context-only records cannot support case closure.'
      )
    ).toBeVisible();
    expect(screen.queryByLabelText('Finance review rationale')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Recheck and close case' })).toBeNull();
    expect(screen.getAllByRole('button', { name: 'Run investigation' })).toHaveLength(1);
    const investigationButton = screen.getByRole('button', { name: 'Run investigation' });
    const investigationControls = investigationButton.closest('.case-hero-side') as HTMLElement;
    expect(await within(investigationControls).findByText('Rules-only review')).toBeVisible();
    expect(screen.getAllByText('Rules-only review')).toHaveLength(1);
    expect(screen.getByText('No agent findings yet.')).toBeInTheDocument();
    expect(screen.queryByText('No findings linked')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve manual review' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(screen.queryByRole('heading', { name: 'Next step' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Manual record match' })).not.toBeInTheDocument();
    // Hide a partial count: the tab number must represent the full evidence and record set.
    expect(screen.getByRole('button', { name: 'Records & evidence' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Evidence details' })).toBeInTheDocument();
    expect(screen.getByText('Transaction tx-item-17')).toBeInTheDocument();
    expect(screen.getByText('2026-10-01')).toBeInTheDocument();
    expect(screen.getByText('Register R-14 · Cashier C-4')).toBeVisible();
    expect(screen.getByText('Transaction number TX-17')).toBeVisible();
    expect(screen.getByRole('columnheader', { name: 'Reconciliation' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Item lines' })).toBeVisible();
    expect(screen.getAllByText('D6F3EE54F1A-SKU-LATE')).toHaveLength(2);
    expect(screen.getByRole('heading', { name: 'Tenders' })).toBeVisible();
    expect(screen.getByText('Cash')).toBeVisible();
    const sourceRecordRow = screen
      .getByRole('link', { name: 'Open source transaction POS-EXTERNAL-17' })
      .closest('tr') as HTMLElement;
    expect(within(sourceRecordRow).getByText('Exception')).toBeInTheDocument();
    expect(await screen.findAllByText('POS item code and active catalog snapshot')).toHaveLength(1);
    expect(screen.getAllByText('Complete')).toHaveLength(2);
    const completeEvidenceRow = screen
      .getAllByText('POS item code and active catalog snapshot')
      .map((element) => element.closest('tr'))
      .find((row) => row?.querySelector('.badge-success')) as HTMLElement;
    expect(
      within(completeEvidenceRow).getByText('Complete', { selector: 'span.badge' })
    ).toHaveClass('badge-success');
    expect(
      screen.getByRole('link', { name: 'Open linked source record POS-EXTERNAL-17' })
    ).toHaveAttribute('href', '/transactions/tx-item-17#source-record');
    const catalogRecord = within(completeEvidenceRow)
      .getByText('CATALOG-SNAPSHOT-402')
      .closest('li') as HTMLElement;
    expect(within(catalogRecord).getByText('Product catalog snapshot')).toBeInTheDocument();
    const agentObservations = screen.getByRole('region', { name: 'Agent observations' });
    const agentCatalogObservation = within(agentObservations)
      .getAllByRole('row')
      .find((row) =>
        row.textContent?.includes('Item not yet in the Product table at transaction time')
      );
    expect(agentCatalogObservation).toBeDefined();
    expect(
      within(agentCatalogObservation!).getByText(
        /POS item code and active catalog snapshot.*Product table lookup/
      )
    ).toBeVisible();
    expect(within(agentCatalogObservation!).getByText('Inconclusive')).toBeVisible();
    expect(
      within(agentCatalogObservation!).getByText(
        /POS sent item code D6F3EE54F1A-SKU-LATE.*effective-date history is not recorded/
      )
    ).toBeVisible();
    expect(within(agentCatalogObservation!).getByText('POS-EXTERNAL-17')).toBeVisible();
    expect(within(agentCatalogObservation!).getAllByText('POS-EXTERNAL-17')).toHaveLength(1);
    expect(within(agentCatalogObservation!).getByText('CATALOG-SNAPSHOT-402')).toBeVisible();
    expect(within(agentCatalogObservation!).getByText('PRODUCT-RECORD-LOOKUP-4')).toBeVisible();
    expect(
      within(agentCatalogObservation!).getByText('Product agent · Investigation agent')
    ).toBeVisible();
    expect(within(agentCatalogObservation!).queryByText('item_master')).not.toBeInTheDocument();
    expect(within(agentObservations).getAllByRole('row')).toHaveLength(2);
    expect(within(agentObservations).getByRole('columnheader', { name: 'Agents' })).toBeVisible();
    expect(
      within(agentCatalogObservation!).getByText('Product agent · Investigation agent')
    ).toBeVisible();
    expect(within(agentCatalogObservation!).getByText(/agents share this verdict/)).toBeVisible();
    expect(
      screen.queryByRole('list', {
        name: 'Findings for POS item code and active catalog snapshot',
      })
    ).not.toBeInTheDocument();
    expect(screen.queryByText('No matching source transaction')).not.toBeInTheDocument();
    expect(screen.getAllByText(/POS · Sale · \$12\.00 · 2026-10-01/)).toHaveLength(2);
    expect(
      within(completeEvidenceRow).getByRole('link', {
        name: 'Open linked source record POS-EXTERNAL-17',
      })
    ).toBeInTheDocument();
    expect(within(completeEvidenceRow).getByText('CATALOG-SNAPSHOT-402')).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Propose Product correction for POS-EXTERNAL-17' })
    ).not.toBeInTheDocument();
    expect(screen.queryByText('Store journal confirms the barcode entered at POS.')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Evidence decisions' })).toBeInTheDocument();
    expect(screen.getByText('Source: POS')).toBeInTheDocument();
    expect(screen.getByText('Payment: PAY-17')).toBeInTheDocument();
    expect(screen.getByText('Authority: Authorized source match')).toBeInTheDocument();
    expect(
      screen.getByText('The receipt and catalog snapshot identify the same sale.')
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Load more evidence' }));
    expect(screen.getByRole('button', { name: 'Loading…' })).toBeDisabled();
    expect(
      calls('get', `/api/cases/${caseId}/evidence`).filter(([, config]) => config?.params?.skip)
    ).toHaveLength(1);
    finishOlderEvidence(
      new WithHeaders(
        [
          {
            id: 'older-catalog',
            evidence_type: 'POS item code and active catalog snapshot',
            status: 'Unavailable',
            source_system: 'POS',
            retrieved_at: '2026-10-01T09:00:00Z',
            source_record_ids: [],
          },
          {
            id: 'other-evidence',
            evidence_type: 'Register journal',
            status: 'Complete',
            source_system: 'POS',
            retrieved_at: '2026-10-01T09:00:00Z',
            source_record_ids: [],
          },
        ],
        { 'x-has-more': 'false' }
      )
    );
    expect(await screen.findByText('Register journal')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Records & evidence, 4 items' })).toBeInTheDocument();
    const catalogChecks = screen.getByRole('region', { name: 'Product catalog checks' });
    expect(within(catalogChecks).getByText(/Applied product catalog.*revision 12/)).toBeVisible();
    expect(within(catalogChecks).getByText('History not recorded')).toBeVisible();
    expect(within(catalogChecks).getByText('Active', { exact: true })).toBeVisible();
    expect(within(catalogChecks).getByText('Source record SOURCE-RECEIPT-17')).toBeVisible();
    expect(within(catalogChecks).getByText('Transaction line LINE-17')).toBeVisible();
    expect(within(catalogChecks).getByText('Catalog snapshot PRODUCT-CATALOG-12')).toBeVisible();
    const posSourceDetails = screen.getByRole('region', { name: 'POS source Product details' });
    expect(within(posSourceDetails).getByText('Product status')).toBeInTheDocument();
    expect(within(posSourceDetails).queryByText('Item status')).not.toBeInTheDocument();
    const posSourceRecord = within(posSourceDetails).getByText(/POS · pos-record-17/);
    expect(posSourceRecord).toBeVisible();
    const posSourceStatus = within(posSourceDetails).getByText('Source status: Processed');
    expect(posSourceStatus).toHaveClass('case-evidence-subtable-meta');
    expect(within(posSourceDetails).getByText('POS-SKU-17')).toBeVisible();
    expect(within(posSourceDetails).getByText('not for sale')).toBeVisible();
    expect(
      within(posSourceDetails).getByText('Product code omitted from normalized transaction')
    ).toBeVisible();
    expect(screen.queryByText('Unavailable')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more evidence' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(screen.queryByText('No source reference supplied')).toBeNull();
    expect(
      screen.getByText(
        /Evidence supports POS status or source mapping suppressed the Product code/i
      )
    ).toBeVisible();
    expect(screen.getByText('Scope: Product not found')).toBeVisible();
    const catalogObservation = screen
      .getAllByText('D6F3EE54F1A-SKU-LATE')
      .find((element) => element.closest('.case-agent-observation'))
      ?.closest('.case-agent-observation') as HTMLElement;
    expect(catalogObservation).toBeInTheDocument();
    expect(catalogObservation).toHaveTextContent(/after the case was raised/);
    expect(catalogObservation).toHaveTextContent(/effective-date history not recorded/);
    expect(screen.getByLabelText('Source record evidence')).toHaveTextContent(
      'POS source · Product code: POS-SKU-17 · Product status: not for sale · Product status effect: Product code omitted from normalized transaction'
    );
    expect(
      screen.getByText(/POS status or source mapping suppressed the Product code/)
    ).toBeVisible();
    expect(
      screen.getByText(/Product existence and sale-date status remain unverified/)
    ).toBeVisible();
    expect(
      screen.getByRole('link', { name: /Open cited (?:record|evidence) pos-record-17/i })
    ).toBeVisible();

    expect(screen.getByRole('button', { name: 'Run investigation' })).toBeEnabled();
    financeView.unmount();
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('viewer', 'internal.audit'),
      routes
    );
    expect(await screen.findByText(/CASE-ITEM-404 · Store S1/)).toBeInTheDocument();
    expect(screen.queryByText(/Store scope/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));
    expect(
      screen.queryByRole('button', { name: /^(Re-run|Run) investigation$/ })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();
  });

  it('does not show override controls after a Product finding is resolved by recheck', async () => {
    const caseId = 'case-resolved-product-recheck';
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const baseCase = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...baseCase,
      case: { ...baseCase.case, status: 'Closed', investigation_status: 'Resolved' },
      exceptions: baseCase.exceptions.map((item: Record<string, any>) => ({
        ...item,
        exception_family: 'SKU',
      })),
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'product-recheck-result',
        evidence_type: 'Corrected detail recheck',
        status: 'Complete',
        source_system: 'Transaction Audit',
        retrieved_at: '2026-10-02T10:00:00Z',
        source_record_ids: ['source-product-1', 'source-product-2'],
        reviewer_rationale: 'Finance verified the corrected Product against the source receipt.',
        recheck_summary: {
          all_linked_transactions_passed: true,
          transactions_checked: 2,
          error_code: 'SKU_NOT_FOUND',
          store_day_audit_version: 4,
          product_codes_checked: ['SKU-NEW'],
        },
      },
      {
        id: 'product-history-unavailable',
        evidence_type: 'Product effective date history',
        status: 'Unavailable',
        source_system: 'Unavailable',
        retrieved_at: '2026-10-02T10:00:00Z',
        source_record_ids: [],
        next_action: 'After Product data sync, recheck.',
      },
    ];
    const firstAuditorView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.reviewer'),
      routes
    );

    expect(await screen.findByRole('button', { name: /Overview/ })).toBeInTheDocument();
    const exceptionRow = screen.getByRole('row', { name: /Product not found/ });
    expect(within(exceptionRow).getByText('Resolved')).toBeInTheDocument();
    expect(within(exceptionRow).queryByText('SKU', { exact: true })).not.toBeInTheDocument();
    expect(screen.getByText('Recheck passed:').closest('p')).toHaveTextContent(
      'Finance confirmed all 2 linked transactions passed Product validation against current Store Day totals v4.'
    );
    expect(screen.queryByRole('heading', { name: 'Override review' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const recheck = await screen.findByRole('region', { name: 'Corrected detail recheck outcome' });
    expect(recheck).toHaveTextContent('2 linked transactions passed Product validation');
    expect(recheck).toHaveTextContent('Products checked: SKU-NEW');
    expect(recheck).toHaveTextContent('Current Store Day totals version 4');
    expect(recheck).toHaveTextContent(
      'Finance review rationale: Finance verified the corrected Product against the source receipt.'
    );
    expect(screen.getByText('source-product-1')).toBeInTheDocument();
    const productHistory = screen.getByRole('row', { name: /Product effective date history/ });
    expect(productHistory).toHaveTextContent('Unavailable');
    expect(productHistory).toHaveTextContent(
      'Product issue resolved by the approved correction and audit recheck.'
    );
    expect(productHistory).not.toHaveTextContent('After Product data sync, recheck.');
  });

  it('keeps the original tender source gap distinct from a resolved correction', async () => {
    const caseId = 'case-resolved-tender-recheck';
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    const routes = pendingValidationScenario(caseId, 'generic', ['TENDER_MISSING']);
    const casePath = `GET /api/cases/${caseId}`;
    const baseCase = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...baseCase,
      case: {
        ...baseCase.case,
        case_type: 'Tender missing',
        status: 'Closed',
        investigation_status: 'Resolved',
        evidence_completeness: 67,
      },
      required_evidence: ['POS journal', 'Tender/payment evidence'],
      exceptions: baseCase.exceptions.map((item: Record<string, any>) => ({
        ...item,
        status: 'Resolved',
      })),
    };
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: true,
      sources: ['POS'],
      records: [
        {
          transaction_id: 'transaction-closed-tender',
          source_system: 'POS',
          source_record_id: 'source-tender-1',
          transaction_type: 'Sale',
          business_date: '2026-10-01',
          event_timestamp: '2026-10-01T10:00:00Z',
          amount: '10.00',
          currency: 'USD',
          reconciliation_status: 'Exception',
          lines: [],
          tenders: [],
        },
      ],
      next_cursor: null,
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'tender-recheck-result',
        evidence_type: 'Corrected detail recheck',
        status: 'Complete',
        source_system: 'Transaction Audit',
        retrieved_at: '2026-10-02T10:00:00Z',
        source_record_ids: ['source-tender-1'],
        reviewer_rationale: 'Finance approved the receipt-supported tender correction.',
        recheck_summary: {
          all_linked_transactions_passed: true,
          transactions_checked: 1,
          error_code: 'TENDER_MISSING',
          store_day_audit_version: 4,
        },
      },
      {
        id: 'pos-journal-evidence',
        evidence_type: 'POS journal',
        status: 'Complete',
        source_system: 'POS',
        retrieved_at: '2026-10-01T10:00:00Z',
        source_record_ids: ['source-tender-1'],
        source_details: [],
      },
      {
        id: 'tender-payment-evidence',
        evidence_type: 'Tender/payment evidence',
        status: 'Unavailable',
        source_system: 'Unavailable',
        retrieved_at: '2026-10-01T10:00:00Z',
        source_record_ids: [],
        reason: 'No tender rows or independent payment record were returned for this sale.',
        next_action: 'Await matching source data and revalidate the transaction.',
      },
    ];

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );

    expect(
      await screen.findByText('Remaining gaps reflect source records on file at closure.')
    ).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const evidenceTable = screen
      .getByRole('columnheader', { name: 'Requirement' })
      .closest('table');
    expect(evidenceTable).not.toBeNull();
    const tenderEvidence = within(evidenceTable!)
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('Tender/payment evidence'));
    expect(tenderEvidence).toBeDefined();
    expect(
      screen.getByRole('link', { name: 'Open source transaction source-tender-1' })
    ).toBeVisible();
    expect(
      screen.queryByRole('link', { name: 'Propose correction for source-tender-1' })
    ).not.toBeInTheDocument();
    expect(tenderEvidence).toHaveTextContent('Unavailable');
    expect(tenderEvidence).toHaveTextContent(
      'Tender issue resolved by the approved correction and audit recheck; original source evidence remains unavailable.'
    );
    expect(tenderEvidence).not.toHaveTextContent('Await matching source data and revalidate');
  });

  it('lets a Sales Auditor request an override for separate Finance approval', async () => {
    const caseId = 'case-product-override-eligibility';
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const baseCase = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...baseCase,
      exceptions: baseCase.exceptions.map((item: Record<string, any>) => ({
        ...item,
        status: 'Open',
        override_authority: 'HQ',
      })),
    };

    const firstAuditorView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst', 'store.analyst'),
      routes
    );
    expect(await screen.findByRole('button', { name: /Overview/ })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Override review' })).toBeInTheDocument();
    expect(
      screen.getByText('Any override requires approval by a different Finance user.')
    ).toBeVisible();
    expect(screen.getByLabelText('Override rationale')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request override' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve override' })).not.toBeInTheDocument();
    firstAuditorView.unmount();

    const secondAuditorView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst', 'manager.one'),
      routes
    );
    expect(await screen.findByRole('heading', { name: 'Override review' })).toBeInTheDocument();
    expect(screen.getByLabelText('Override rationale')).toBeInTheDocument();
    secondAuditorView.unmount();
  });
});

describe('Case detail: exact duplicate reopen UI', () => {
  it('lets a Sales Auditor reopen an exact duplicate resolution with a reason', async () => {
    const originalUrl = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    const caseId = 'case-exact-duplicate-resolved';
    const caseDetail = {
      case: {
        id: caseId,
        case_number: 'CASE-DUP-42',
        status: 'Closed',
        case_type: 'Duplicate Sales',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '40.00',
        total_exposure: '0.00',
        investigation_status: 'Auto-Resolved',
        evidence_completeness: 100,
        assigned_to: 'store-day-agent',
        priority: 'Medium',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [
        {
          id: 'exception-duplicate-42',
          case_id: caseId,
          exception_type: 'DUPLICATE_SALES',
          exception_family: 'Duplicate',
          source_system: 'POS',
          detection_rule_id: 'exact-duplicate',
          detection_rule_name: 'Exact POS duplicate',
          balance_level: 'Store',
          balance_dimension: 'S1',
          exception_amount: '40.00',
          estimated_exposure: '0.00',
          severity: 'Medium',
          close_impact: 'No',
          status: 'Resolved',
        },
      ],
      findings: [],
      recommendations: [],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    let currentCaseDetail = caseDetail;
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: () => currentCaseDetail,
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [
        {
          id: 'duplicate-exclusion-event',
          seq: 7,
          event_type: 'DUPLICATE_SALE_EXCLUDED',
          actor: 'store-day-agent',
          description: 'Exact copy of transaction tx-original excluded from totals; case closed',
          action_detail: {
            kind: 'duplicate_exclusion',
            excluded_transaction_id: 'tx-copy',
            retained_transaction_id: 'tx-original',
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
          created_at: '2026-10-01T10:05:00Z',
        },
      ],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: true,
        message: 'The exact copy was excluded and its original retained.',
        sources: ['POS'],
        records: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      [`POST /api/cases/${caseId}/reopen`]: () => {
        currentCaseDetail = {
          ...caseDetail,
          case: { ...caseDetail.case, status: 'Open', investigation_status: 'In Investigation' },
        };
        return {};
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    const managerView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst', 'manager.one'),
      routes
    );

    expect(
      await screen.findByText(
        /Resolved automatically by the store-day agent: the sale was an exact copy/
      )
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(screen.queryByLabelText('Evidence requirement')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Requested from')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Request evidence' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence needed')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request evidence' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Overview/ }));
    const reopenButton = screen.getByRole('button', { name: 'Reopen case' });
    expect(reopenButton).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    const duplicateEvidence = screen.getByLabelText('Duplicate resolution evidence');
    expect(within(duplicateEvidence).getByRole('link', { name: 'tx-copy' })).toHaveAttribute(
      'href',
      '/transactions/tx-copy'
    );
    expect(
      within(duplicateEvidence).getByRole('cell', { name: 'Copy excluded from Store Day totals' })
    ).toBeVisible();
    expect(within(duplicateEvidence).getByRole('link', { name: 'tx-original' })).toHaveAttribute(
      'href',
      '/transactions/tx-original'
    );
    expect(
      within(duplicateEvidence).getByRole('cell', { name: 'Original retained' })
    ).toBeVisible();
    expect(
      within(duplicateEvidence).getByText(/Exact match confirmed across 9 fingerprint checks/)
    ).toBeVisible();
    const fingerprintChecks = within(duplicateEvidence).getByRole('table', {
      name: 'Duplicate fingerprint checks',
    });
    expect(within(fingerprintChecks).getAllByRole('row')).toHaveLength(10);
    expect(
      within(fingerprintChecks).getByRole('row', {
        name: 'discount type, code, scope, and amount Matched',
      })
    ).toBeVisible();
    expect(within(fingerprintChecks).queryByRole('button')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));

    const currentReopenButton = screen.getByRole('button', { name: 'Reopen case' });
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Reason for reopening' }),
      'Fingerprint was not an exact match.'
    );
    expect(currentReopenButton).toBeEnabled();
    await userEvent.click(currentReopenButton);

    await waitFor(() => expect(calls('post', `/api/cases/${caseId}/reopen`)).toHaveLength(1));
    expect(calls('post', `/api/cases/${caseId}/reopen`)[0][1]).toEqual({
      reason: 'Fingerprint was not an exact match.',
    });
    expect(
      await screen.findByText('Agent resolution reversed. The case is open again.')
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Reopen case' })).not.toBeInTheDocument()
    );
    expect(screen.queryByText(/Resolved automatically by the store-day agent/)).toBeNull();
    // The status badge only: the progress timeline names its phases (Detected, Investigated, ...).
    expect(screen.getAllByText('Open')).toHaveLength(1);

    managerView.unmount();
    currentCaseDetail = caseDetail;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('viewer', 'internal.audit'),
      routes
    );
    expect(
      await screen.findByText(
        /Resolved automatically by the store-day agent: the sale was an exact copy/
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reopen case' })).not.toBeInTheDocument();
    window.history.replaceState(null, '', originalUrl || '/');
  });
});

describe('Case detail: stale recommendation recovery', () => {
  it('resumes a source-wait recommendation after matching data is synchronized', async () => {
    const caseId = 'case-stale-recommendation';
    const caseDetail = {
      case: {
        id: caseId,
        case_number: 'CASE-STALE-42',
        status: 'In Review',
        case_type: 'Balancing Variance',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '25.00',
        total_exposure: '25.00',
        investigation_status: 'Needs Review',
        evidence_completeness: 100,
        assigned_to: 'finance.one',
        priority: 'Medium',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [
        {
          id: 'exception-stale-42',
          case_id: caseId,
          exception_type: 'BALANCING_VARIANCE',
          exception_family: 'Balancing',
          source_system: 'POS',
          detection_rule_id: 'store-balance',
          detection_rule_name: 'Store balancing total',
          balance_level: 'Store',
          balance_dimension: 'S1',
          exception_amount: '25.00',
          estimated_exposure: '25.00',
          severity: 'Medium',
          close_impact: 'Yes',
          status: 'Open',
        },
      ],
      findings: [
        {
          id: 'finding-stale-42',
          finding_type: 'Supported Finding',
          confidence: 'Medium',
          conclusion: 'The prior evidence predates a source update.',
        },
      ],
      recommendations: [
        {
          id: 'recommendation-stale-42',
          disposition_type: 'Awaiting Source Data',
          action_class: 'Source Sync Recheck',
          expected_workflow: 'Matching source data was synchronized; recheck before disposition.',
          financial_impact: '0.00',
          confidence: 'Low',
          status: 'Needs Review',
        },
      ],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    let currentCaseDetail = caseDetail;
    let completeInvestigation!: () => void;
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: () => currentCaseDetail,
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: true,
        message: 'Current POS controls and source lines are available for review.',
        sources: ['POS'],
        records: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      [`POST /api/cases/${caseId}/investigate`]: () =>
        new Promise((resolve) => {
          completeInvestigation = () => {
            currentCaseDetail = {
              ...caseDetail,
              case: { ...caseDetail.case, investigation_status: 'Ready for Decision' },
              findings: [
                {
                  id: 'finding-current-42',
                  finding_type: 'Inconclusive',
                  confidence: 'Medium',
                  conclusion: 'The current source snapshot has been reviewed.',
                },
              ],
              recommendations: [
                {
                  ...caseDetail.recommendations[0],
                  disposition_type: 'Correction',
                  action_class: 'Manual Review',
                  expected_workflow: 'Review current source and declared totals.',
                  financial_impact: '25.00',
                  confidence: 'Medium',
                  status: 'Proposed',
                },
              ],
            };
            resolve({});
          };
        }),
      'POST /api/decisions': {},
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    expect(
      await screen.findByText(/Source data changed after this recommendation was made/)
    ).toBeInTheDocument();
    expect(screen.getByText('Needs review')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve manual review' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Re-run investigation' })).toBeEnabled();

    const investigateButton = screen.getByRole('button', { name: 'Re-run investigation' });
    await userEvent.click(investigateButton);
    await waitFor(() => expect(investigateButton).toBeDisabled());
    expect(investigateButton).toHaveTextContent('Investigating…');
    await userEvent.click(investigateButton);
    await waitFor(() => expect(calls('post', `/api/cases/${caseId}/investigate`)).toHaveLength(1));
    completeInvestigation();
    expect(await screen.findByText('Investigation run recorded.')).toBeVisible();
    expect(
      await screen.findAllByText('The current source snapshot has been reviewed.')
    ).toHaveLength(1);
    expect(screen.queryByText(/Source data changed after this recommendation was made/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Approve manual review' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Re-run investigation' })).toBeEnabled();
  });
});

const pendingValidationScenario = (
  caseId: string,
  validationRoute = 'generic',
  exceptionTypes = ['MISSING_TRAN']
): Routes => {
  const validationId = `validation-${caseId}`;
  const isUnmatchedSale = exceptionTypes.includes('UNMATCHED_SALE');
  const isAmountMismatch = exceptionTypes.includes('AMOUNT_MISMATCH');
  const isOrphanPayment = exceptionTypes.includes('ORPHAN_PAYMENT');
  const isGlVariance =
    exceptionTypes.length > 0 &&
    exceptionTypes.every((type) => ['GL_VARIANCE', 'MISSING_GL_POSTING'].includes(type));
  const isBankVariance = exceptionTypes.some((type) =>
    ['BANK_VARIANCE', 'MISSING_DEPOSIT'].includes(type)
  );
  const isSourceControlVariance = exceptionTypes.some((type) =>
    ['BALANCING_VARIANCE', 'INCOMPLETE_FEED', 'MISSING_TRAN_BIG_GAP'].includes(type)
  );
  const isShopifyDayTotal = exceptionTypes.some((type) =>
    ['SHOPIFY_EOD_TOTAL_MISMATCH', 'SHOPIFY_INCOMPLETE_FEED'].includes(type)
  );
  const isVoidNoOriginal = exceptionTypes.includes('VOID_NO_ORIG');
  const isPaymentMismatch = isUnmatchedSale || isAmountMismatch || isOrphanPayment;
  const guidanceByException: Record<string, string[]> = {
    MISSING_TRAN: [
      'Select a fresh POS transaction matching the register and sequence number.',
      'Every gap needs a matching record; dismissed gaps do not count.',
    ],
    VOID_NO_ORIG: [
      "Select a fresh POS sale matching the post-void's original register and transaction number.",
      'Each post-void needs exactly one match; similar or ambiguous sales do not count.',
    ],
    TIMING_DIFFERENCE: [
      'Select a fresh Processor refund matching reference, amount, and currency.',
      'Timing classification alone does not prove settlement.',
    ],
    MISSING_REFUND: [
      'Select a fresh Processor refund and Bank deposit matching the POS return by reference, amount, and currency.',
      'Both records must match; unrelated records do not clear the finding.',
    ],
    RETURN_OVER_SOLD: [
      'Select a fresh POS return linked to the investigated sale.',
      'Cumulative return quantity per item must not exceed the sold quantity.',
    ],
    UNMATCHED_SALE: [
      'Select a fresh Processor capture matching the POS sale by reference, card amount, and currency.',
      'Split tenders use the card amount; ambiguous matches remain open.',
    ],
    AMOUNT_MISMATCH: [
      'Select a fresh Processor capture matching the POS sale by reference and currency.',
      'Capture variance must be within the active currency tolerance.',
    ],
    ORPHAN_PAYMENT: [
      'Select a fresh POS/OMS sale or return matching the Processor record by reference, card amount, and currency.',
      'Exactly one match is required; ambiguous records remain open.',
    ],
    BANK_VARIANCE: [
      'Select a newly received Bank deposit for this settlement date and currency.',
      'Referenced and daily Bank totals must balance to matched Processor settlements.',
    ],
    MISSING_DEPOSIT: [
      'Select a newly received Bank deposit for this settlement date and currency.',
      'Referenced and daily Bank totals must balance to matched Processor settlements.',
    ],
    BALANCING_VARIANCE: [
      'Select a newly received POS or OMS control manifest for this store day and currency.',
      'Declared count and amount must match current source transactions, excluding identified duplicates.',
    ],
    INCOMPLETE_FEED: [
      'Select a newly received POS or OMS control manifest for this store day and currency.',
      'Feed count and declared amount must match; any remaining gap or variance keeps the case open.',
    ],
    MISSING_TRAN_BIG_GAP: [
      'Select a newly received POS or OMS control manifest for this store day and currency.',
      'Declared count and amount must match; a large sequence gap or incomplete feed keeps the case open.',
    ],
    SHOPIFY_EOD_TOTAL_MISMATCH: [
      'Select the newest Shopify day total for this store day and currency.',
      'Order/refund counts and amounts must match current transactions.',
    ],
    SHOPIFY_INCOMPLETE_FEED: [
      'Select the newest Shopify day total for this store day and currency.',
      'Every declared Shopify order and refund must be present.',
    ],
  };
  const base = {
    case: {
      id: caseId,
      case_number: 'CASE-VALIDATION-42',
      status: 'Pending Validation',
      case_type: isUnmatchedSale
        ? 'Unmatched Sale'
        : isAmountMismatch
          ? 'Amount Mismatch'
          : isOrphanPayment
            ? 'Orphan Payment'
            : isGlVariance
              ? 'GL Variance'
              : isBankVariance
                ? 'Bank Settlement Variance'
                : isSourceControlVariance
                  ? 'Source Control Variance'
                  : isVoidNoOriginal
                    ? 'Void Without Original Transaction'
                    : 'Missing Transaction Number',
      business_date: '2026-10-01',
      store_id: 'S1',
      currency: 'USD',
      amount_needs_review: false,
      total_exception_amount: isPaymentMismatch ? '40.00' : '0.00',
      total_exposure: isPaymentMismatch ? '40.00' : '0.00',
      investigation_status: 'Pending Validation',
      evidence_completeness: 100,
      assigned_to: 'finance.one',
      priority: 'Medium',
      sla_due_at: null,
      snoozed_until: null,
      created_at: '2026-10-01T10:00:00Z',
    },
    exceptions: exceptionTypes.map((exceptionType) => ({
      id: `exception-${caseId}-${exceptionType}`,
      case_id: caseId,
      exception_type: exceptionType,
      exception_family: isPaymentMismatch ? 'Payment Reconciliation' : 'Register Audit',
      source_system: 'POS',
      detection_rule_id: isUnmatchedSale
        ? 'UNMATCHED_SALE'
        : isAmountMismatch
          ? 'AMOUNT_MISMATCH'
          : isOrphanPayment
            ? 'ORPHAN_PAYMENT'
            : 'MISSING_TRAN',
      detection_rule_name: isUnmatchedSale
        ? 'Unmatched POS sale'
        : isAmountMismatch
          ? 'POS and processor amount mismatch'
          : isOrphanPayment
            ? 'Processor payment without a POS transaction'
            : 'Register sequence gap',
      balance_level: 'Store',
      balance_dimension: 'S1',
      exception_amount: isPaymentMismatch ? '40.00' : '0.00',
      estimated_exposure: isPaymentMismatch ? '40.00' : '0.00',
      severity: isPaymentMismatch ? 'High' : 'Medium',
      close_impact: isPaymentMismatch ? 'Yes' : 'No',
      status: 'Resolved',
    })),
    findings: [],
    recommendations: [],
    decisions: [],
    truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
    next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
  };
  let currentCaseDetail = base;
  const validationPass = isOrphanPayment
    ? 'PASS: fresh POS sale matches the earlier Processor capture by reference, card amount, and currency.'
    : 'PASS: sequence gap cleared and POS lineage preserved.';
  let currentValidation = {
    id: validationId,
    case_id: caseId,
    workflow_id: `workflow-${caseId}`,
    status: 'Pending',
    ...(validationRoute === 'missing' ? {} : { validation_route: validationRoute }),
    validation_guidance: exceptionTypes.flatMap(
      (exceptionType) => guidanceByException[exceptionType] ?? []
    ),
    expected_observation: isOrphanPayment
      ? 'The fresh POS sale matches the earlier Processor capture.'
      : 'The missing register transaction is now present in the POS feed.',
    verification_result: null as string | null,
  };
  return {
    [`GET /api/cases/${caseId}`]: () => currentCaseDetail,
    [`GET /api/workflows?case_id=${caseId}`]: [],
    [`GET /api/validations?case_id=${caseId}`]: () => [currentValidation],
    [`GET /api/validations/${validationId}/candidates`]: {
      items: [
        {
          source_record_id: `pos-fresh-${caseId}`,
          transaction_id: `pos-tx-${caseId}`,
          source_system: isSourceControlVariance
            ? 'POSControl'
            : isShopifyDayTotal
              ? 'Shopify'
              : isBankVariance
                ? 'Bank'
                : isGlVariance
                  ? 'ERP'
                  : 'POS',
          transaction_type: isSourceControlVariance
            ? 'Control Manifest'
            : isShopifyDayTotal
              ? 'Day Total'
              : isBankVariance
                ? 'Deposit'
                : 'Sale',
          register_id: 'R1',
          transaction_number: isVoidNoOriginal ? '17' : '2',
          amount: '40.00',
          currency: 'USD',
          received_at: '2026-10-02T10:00:00Z',
          payment_reference: 'PAY-ORIGINAL',
          settlement_reference: null,
          ...(isSourceControlVariance ? { manifest_declared_count: 1 } : {}),
          ...(isShopifyDayTotal
            ? { shopify_order_count: 1, shopify_refund_count: 1, shopify_refund_total: '5.00' }
            : {}),
        },
      ],
      has_more: false,
      next_cursor: null,
    },
    [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
    [`GET /api/cases/${caseId}/evidence`]: [],
    [`GET /api/cases/${caseId}/timeline`]: [],
    [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
    [`GET /api/cases/${caseId}/related`]: {
      items: [],
      total: 0,
      next_cursor: null,
    },
    [`GET /api/store-days/S1/2026-10-01/sequence-gaps`]: {
      summary: {
        active_gaps: 0,
        dismissed_gaps: 0,
        total_gaps: 0,
        observed_registers: 1,
        observed_numbers: 2,
        checked_registers: 1,
        uncheckable_registers: 0,
      },
      registers: [],
      pagination: { page: 1, page_size: 1, total: 0, pages: 1 },
    },
    [`GET /api/cases/${caseId}/reconciliation`]: {
      linked: true,
      message: 'The exact duplicate was excluded; the original remains in the store day.',
      sources: ['POS'],
      records: [],
      next_cursor: null,
    },
    'GET /api/reconciliation/matches?status=Proposed': [],
    'GET /api/agent/config': {
      settings: { investigator_enabled: false },
      llm_key_configured: false,
    },
    [`POST /api/validations/${validationId}/run`]: () => {
      currentValidation = {
        ...currentValidation,
        status: 'Complete',
        verification_result: validationPass,
      };
      currentCaseDetail = {
        ...base,
        case: { ...base.case, status: 'Closed', investigation_status: 'Resolved' },
      };
      return { status: 'Complete', case_status: 'Closed' };
    },
    [`POST /api/validations/${validationId}/waive`]: () => {
      currentValidation = {
        ...currentValidation,
        status: 'Complete',
        verification_result: 'WAIVED: Finance recorded a reviewed exception.',
      };
      currentCaseDetail = {
        ...base,
        case: { ...base.case, status: 'Closed', investigation_status: 'Evidence Overridden' },
      };
      return { status: 'Complete', case_status: 'Closed' };
    },
  };
};

describe('Case detail: source-data override boundary', () => {
  const sourceWaitingOverrideCase = (caseId: string, pendingOverride = false): Routes => {
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const detail = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...detail,
      exceptions: detail.exceptions.map((exception: Record<string, any>) => ({
        ...exception,
        status: 'Open',
        override_authority: 'HQ',
        override_requested_by: pendingOverride ? 'sales.auditor' : null,
        override_reason: pendingOverride ? 'Request entered before source gap was found.' : null,
      })),
      recommendations: [
        {
          id: `recommendation-${caseId}`,
          disposition_type: 'Awaiting Source Data',
          action_class: 'Source Sync Recheck',
          expected_workflow: 'Wait for matching source data and recheck the case.',
          financial_impact: '12.00',
          confidence: 'Low',
          status: 'Proposed',
        },
      ],
    };
    return routes;
  };

  const pageParams = (id: string) =>
    Object.assign(Promise.resolve({ id }), { status: 'fulfilled' as const, value: { id } });

  it('does not offer a new exception override while source data is awaited', async () => {
    const caseId = 'case-source-wait-override-request';
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={pageParams(caseId)} />
      </Suspense>,
      ME('analyst', 'store.auditor'),
      sourceWaitingOverrideCase(caseId)
    );

    expect(await screen.findByRole('heading', { name: 'Override review' })).toBeVisible();
    expect(
      screen.getByText(
        'New override requests and approvals are blocked until source data are synchronized and the case is rechecked.'
      )
    ).toBeVisible();
    expect(screen.queryByLabelText('Override rationale')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request override' })).not.toBeInTheDocument();
  });

  it('blocks Finance approval but allows rejection of a pending override while source data is awaited', async () => {
    const caseId = 'case-source-wait-override-approval';
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={pageParams(caseId)} />
      </Suspense>,
      ME('finance', 'finance.reviewer'),
      sourceWaitingOverrideCase(caseId, true)
    );

    expect(await screen.findByRole('heading', { name: 'Override review' })).toBeVisible();
    expect(
      screen.getByText(
        'New override requests and approvals are blocked until source data are synchronized and the case is rechecked.'
      )
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Approve override' })).not.toBeInTheDocument();
    await userEvent.type(
      screen.getByLabelText('Reason for rejection'),
      'Keep the case open until source data arrive.'
    );
    expect(screen.getByRole('button', { name: 'Reject with reason' })).toBeEnabled();
  });
});

describe('Case detail: validation agent UI', () => {
  const mount = async (
    caseId: string,
    role: string,
    validationRoute = 'generic',
    exceptionTypes = ['MISSING_TRAN'],
    overrides: Routes = {}
  ) => {
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME(role, `${role}.reviewer`),
      { ...pendingValidationScenario(caseId, validationRoute, exceptionTypes), ...overrides }
    );
  };

  it('shows when a missing-transaction gap fills and keeps the case open for source review', async () => {
    const caseId = 'case-filled-register-gap';
    let summary = {
      active_gaps: 1,
      dismissed_gaps: 0,
      total_gaps: 1,
      observed_registers: 1,
      observed_numbers: 2,
      checked_registers: 1,
      uncheckable_registers: 0,
    };
    const routes: Routes = {
      ...pendingValidationScenario(caseId),
      [`GET /api/store-days/S1/2026-10-01/sequence-gaps`]: () => ({
        summary,
        registers: [],
        pagination: { page: 1, page_size: 1, total: summary.total_gaps, pages: 1 },
      }),
    };
    await mount(caseId, 'finance', 'generic', ['MISSING_TRAN'], routes);

    expect(await screen.findByText(/1 transaction-number gap remains/)).toBeVisible();
    summary = { ...summary, active_gaps: 0, total_gaps: 0, observed_numbers: 3 };
    await userEvent.click(screen.getByRole('button', { name: 'Refresh sequence status' }));
    expect(await screen.findByText(/No transaction-number gaps remain/)).toBeVisible();
    expect(screen.getByText(/then revalidate; the case stays open/)).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Review case records' }));
    expect(screen.getByRole('button', { name: /^Records & evidence/ })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(
      within(screen.getByRole('heading', { name: /Missing transaction number/i })).getByText(
        'Pending validation'
      )
    ).toBeVisible();
  });

  it('records a user-reported action and states that Sales Audit Studio did not execute it', async () => {
    const caseId = 'case-action-completion-report';
    const routes: Routes = {
      ...pendingValidationScenario(caseId),
      [`GET /api/workflows?case_id=${caseId}`]: [
        {
          id: 'workflow-action-report',
          case_id: caseId,
          workflow_type: 'Correction',
          state: 'Pending',
          current_step: 'Record approved action completion',
        },
      ],
      'POST /api/workflows/workflow-action-report/report-completion': {
        state: 'Reported',
        action_execution: 'user_reported_external_completion',
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.reviewer'),
      routes
    );

    expect(await screen.findByText('Record completion: Correction')).toBeInTheDocument();
    expect(screen.getByText(/Sales Audit Studio does not perform that external action/)).toBeInTheDocument();
    expect(screen.getByText(/Fresh, in-scope evidence is still required/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Mark action complete' }));
    await waitFor(() =>
      expect(calls('post', '/api/workflows/workflow-action-report/report-completion')).toHaveLength(
        1
      )
    );
    expect(
      await screen.findByText(/Action completion reported; awaiting validation/)
    ).toBeInTheDocument();
  });

  it('lets Finance cite fresh records and shows the verifier result after the rerun', async () => {
    const caseId = 'case-validation-finance';
    await mount(caseId, 'finance');

    expect(
      await screen.findByText('The missing register transaction is now present in the POS feed.')
    ).toBeInTheDocument();
    const sequenceCandidate = await screen.findByRole('checkbox', { name: /POS Sale/ });
    expect(sequenceCandidate.closest('label')).toHaveTextContent('Register R1 · #2');
    const run = screen.getByRole('button', { name: 'Run validation' });
    expect(run).toBeDisabled();
    await userEvent.click(sequenceCandidate);
    await userEvent.type(
      screen.getByLabelText('Verification rationale'),
      'Fresh POS record confirms the missing register transaction arrived.'
    );
    expect(run).toBeEnabled();
    await userEvent.click(run);

    await waitFor(() =>
      expect(calls('post', `/api/validations/validation-${caseId}/run`)).toHaveLength(1)
    );
    expect(calls('post', `/api/validations/validation-${caseId}/run`)[0][1]).toEqual({
      source_record_ids: [`pos-fresh-${caseId}`],
      rationale: 'Fresh POS record confirms the missing register transaction arrived.',
    });
    expect(
      await screen.findByText(/Result: PASS: sequence gap cleared and POS lineage preserved/)
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
  });

  it('lets Sales Auditors run shared validation but keeps Finance-only waiver unavailable', async () => {
    const caseId = 'case-validation-analyst';
    await mount(caseId, 'analyst');

    expect(
      await screen.findByText('The missing register transaction is now present in the POS feed.')
    ).toBeInTheDocument();
    expect(screen.getByText('Only Finance can waive validation.')).toBeInTheDocument();
    const candidate = await screen.findByRole('checkbox', { name: /POS Sale/ });
    await userEvent.click(candidate);
    await userEvent.type(
      screen.getByLabelText('Verification rationale'),
      'Fresh POS record confirms the missing register transaction arrived.'
    );
    const run = screen.getByRole('button', { name: 'Run validation' });
    expect(run).toBeEnabled();
    await userEvent.click(run);

    await waitFor(() =>
      expect(calls('post', `/api/validations/validation-${caseId}/run`)).toHaveLength(1)
    );
    expect(
      await screen.findByText(/Result: PASS: sequence gap cleared and POS lineage preserved/)
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
  });

  it('shows the exact original transaction requirements for a post-void', async () => {
    const caseId = 'case-validation-void-original-guidance';
    await mount(caseId, 'finance', 'generic', ['VOID_NO_ORIG']);

    expect(
      await screen.findByText(
        "Select a fresh POS sale matching the post-void's original register and transaction number."
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Each post-void needs exactly one match; similar or ambiguous sales do not count.'
      )
    ).toBeInTheDocument();
    const original = await screen.findByRole('checkbox', { name: /POS Sale/ });
    expect(original.closest('label')).toHaveTextContent('Register R1 · #17');
  });

  it('shows the exact evidence required by the missing-refund verifier', async () => {
    const caseId = 'case-validation-missing-refund-guidance';
    await mount(caseId, 'finance', 'generic', ['MISSING_REFUND']);

    expect(await screen.findByText('Checks')).toBeVisible();
    expect(
      screen.getByText(
        'Select a fresh Processor refund and Bank deposit matching the POS return by reference, amount, and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Both records must match; unrelated records do not clear the finding.')
    ).toBeInTheDocument();
    expect(
      screen.queryByText('Choose fresh evidence that proves the outcome.')
    ).not.toBeInTheDocument();
  });

  it('shows the governed re-audit and settlement sequence for a Shopify revision', async () => {
    const caseId = 'case-validation-shopify-revision';
    await mount(caseId, 'finance', 'shopify_revision_review', ['SHOPIFY_ORDER_REVISION_REVIEW']);

    expect(
      await screen.findByText('Review and re-audit the Shopify order revision')
    ).toBeInTheDocument();
    expect(
      screen.getByText('Compare order versions; confirm payment or refund evidence.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('button', { name: /waive/i })).toBeNull();
  });

  it('shows GL posting records as read-only Finance references outside the Sales Audit case lifecycle', async () => {
    const caseId = 'case-validation-gl-variance-guidance';
    await mount(caseId, 'finance', 'generic', ['GL_VARIANCE']);

    expect(await screen.findByRole('heading', { name: /Finance posting reference/ })).toBeVisible();
    expect(
      screen.getByText(/Finance owns general-ledger posting and reconciliation/)
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open audited totals' })).toHaveAttribute(
      'href',
      '/exports?dataset=audited_totals'
    );
    expect(screen.getByText('Managed in Finance')).toBeVisible();
    expect(screen.queryByRole('group', { name: 'Case sections' })).toBeNull();
    expect(screen.queryByText('Exception amount')).toBeNull();
    expect(screen.queryByText('Estimated exposure')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'What happened' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run investigation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: /ERP Sale/ })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Error override' })).toBeNull();
  });

  it('offers the generic bank verifier and audited Finance override for a bank variance', async () => {
    const caseId = 'case-validation-bank-variance-guidance';
    await mount(caseId, 'finance', 'generic', ['BANK_VARIANCE']);

    expect(
      await screen.findByText(
        'Select a newly received Bank deposit for this settlement date and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Referenced and daily Bank totals must balance to matched Processor settlements.'
      )
    ).toBeInTheDocument();
    expect(await screen.findByRole('checkbox', { name: /Bank Deposit/ })).toBeInTheDocument();
    const runValidation = await screen.findByRole('button', { name: 'Run validation' });
    expect(runValidation).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox', { name: /Bank Deposit/ }));
    await userEvent.type(
      screen.getByLabelText('Verification rationale'),
      'The bank deposit is linked to the processor settlement.'
    );
    expect(runValidation).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Waive validation' })).toBeEnabled();
  });

  it.each(['BALANCING_VARIANCE', 'INCOMPLETE_FEED', 'MISSING_TRAN_BIG_GAP'])(
    'shows fresh source-control manifest evidence for %s',
    async (exceptionType) => {
      const caseId = 'case-validation-control-variance-guidance';
      await mount(caseId, 'finance', 'generic', [exceptionType]);

      expect(
        await screen.findByText(
          'Select a newly received POS or OMS control manifest for this store day and currency.'
        )
      ).toBeInTheDocument();
      expect(
        screen.getByText(
          exceptionType === 'BALANCING_VARIANCE'
            ? 'Declared count and amount must match current source transactions, excluding identified duplicates.'
            : exceptionType === 'INCOMPLETE_FEED'
              ? 'Feed count and declared amount must match; any remaining gap or variance keeps the case open.'
              : 'Declared count and amount must match; a large sequence gap or incomplete feed keeps the case open.'
        )
      ).toBeInTheDocument();
      const candidate = await screen.findByRole('checkbox', {
        name: /POS control Control Manifest/,
      });
      expect(candidate.closest('label')).toHaveTextContent('Declared count 1');
    }
  );

  it.each(['SHOPIFY_EOD_TOTAL_MISMATCH', 'SHOPIFY_INCOMPLETE_FEED'])(
    'shows fresh Shopify day-total evidence for %s',
    async (exceptionType) => {
      const caseId = 'case-validation-shopify-total';
      await mount(caseId, 'finance', 'generic', [exceptionType]);

      expect(
        await screen.findByText(
          'Select the newest Shopify day total for this store day and currency.'
        )
      ).toBeInTheDocument();
      const candidate = await screen.findByRole('checkbox', {
        name: /Shopify Day Total/,
      });
      expect(candidate.closest('label')).toHaveTextContent('Shopify orders 1');
      expect(candidate.closest('label')).toHaveTextContent('Shopify refunds 1');
    }
  );

  it('explains the card amount and identity check for an unmatched sale', async () => {
    const caseId = 'case-validation-unmatched-sale-guidance';
    await mount(caseId, 'finance', 'generic', ['UNMATCHED_SALE']);

    expect(
      await screen.findByText(
        'Select a fresh Processor capture matching the POS sale by reference, card amount, and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Split tenders use the card amount; ambiguous matches remain open.')
    ).toBeInTheDocument();
  });

  it('explains the active policy tolerance for an amount mismatch', async () => {
    const caseId = 'case-validation-amount-mismatch-guidance';
    await mount(caseId, 'finance', 'generic', ['AMOUNT_MISMATCH']);

    expect(
      await screen.findByText(
        'Select a fresh Processor capture matching the POS sale by reference and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Capture variance must be within the active currency tolerance.')
    ).toBeInTheDocument();
    expect(screen.queryByText(/GL totals must be acknowledged/i)).toBeNull();
  });

  it('explains the unique POS match required for an orphan payment', async () => {
    const caseId = 'case-validation-orphan-payment-guidance';
    await mount(caseId, 'finance', 'generic', ['ORPHAN_PAYMENT']);

    expect(
      await screen.findByText(
        'Select a fresh POS/OMS sale or return matching the Processor record by reference, card amount, and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Exactly one match is required; ambiguous records remain open.')
    ).toBeInTheDocument();
  });

  it('lets Finance select and validate a fresh POS sale for an orphan capture', async () => {
    const caseId = 'case-validation-orphan-payment-run';
    await mount(caseId, 'finance', 'generic', ['ORPHAN_PAYMENT']);

    const candidate = await screen.findByRole('checkbox', { name: /POS Sale/ });
    expect(candidate.closest('label')).toHaveTextContent('PAY-ORIGINAL');
    await userEvent.click(candidate);
    await userEvent.type(
      screen.getByLabelText('Verification rationale'),
      'The POS sale matches the earlier processor capture.'
    );
    const run = screen.getByRole('button', { name: 'Run validation' });
    expect(run).toBeEnabled();
    await userEvent.click(run);

    await waitFor(() =>
      expect(calls('post', `/api/validations/validation-${caseId}/run`)).toHaveLength(1)
    );
    expect(calls('post', `/api/validations/validation-${caseId}/run`)[0][1]).toEqual({
      source_record_ids: [`pos-fresh-${caseId}`],
      rationale: 'The POS sale matches the earlier processor capture.',
    });
    expect(
      await screen.findByText(
        /Result: PASS: fresh POS sale matches the earlier Processor capture by reference, card amount, and currency/
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
  });

  it('keeps an orphan payment pending while no POS candidate has arrived', async () => {
    const caseId = 'case-validation-orphan-payment-no-pos';
    await mount(caseId, 'finance', 'generic', ['ORPHAN_PAYMENT'], {
      [`GET /api/validations/validation-${caseId}/candidates`]: {
        items: [],
        has_more: false,
        next_cursor: null,
      },
    });

    expect(
      await screen.findByText('No new source records have arrived for this store day yet.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.getByRole('button', { name: 'Run validation' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Waive validation' })).toBeDisabled();
  });

  it('shows every verifier check when a case has multiple generic exception types', async () => {
    const caseId = 'case-validation-mixed-generic-guidance';
    await mount(caseId, 'finance', 'generic', ['MISSING_TRAN', 'MISSING_REFUND']);

    expect(await screen.findByText('Checks')).toBeVisible();
    expect(
      screen.getByText('Select a fresh POS transaction matching the register and sequence number.')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Select a fresh Processor refund and Bank deposit matching the POS return by reference, amount, and currency.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Every gap needs a matching record; dismissed gaps do not count.')
    ).toBeInTheDocument();
    expect(
      screen.getByText('Both records must match; unrelated records do not clear the finding.')
    ).toBeInTheDocument();
  });

  it('allows IT to run the verifier but not waive it', async () => {
    const caseId = 'case-validation-it';
    await mount(caseId, 'it');

    expect(await screen.findByRole('button', { name: 'Run validation' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
    expect(screen.getByText('Only Finance can waive validation.')).toBeInTheDocument();
    expect(calls('get', `/api/validations/validation-${caseId}/candidates`)).toHaveLength(1);
  });

  it('requires Finance rationale and explicit confirmation before waiving validation', async () => {
    const caseId = 'case-validation-waive-finance';
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await mount(caseId, 'finance');

    const waive = await screen.findByRole('button', { name: 'Waive validation' });
    expect(waive).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Verification rationale'),
      'No eligible source evidence will arrive for this case.'
    );
    expect(waive).toBeEnabled();
    await userEvent.click(waive);

    expect(confirm).toHaveBeenCalledWith(
      'Close this case without fresh source evidence? The override and your reason are audited.'
    );
    await waitFor(() =>
      expect(calls('post', `/api/validations/validation-${caseId}/waive`)).toHaveLength(1)
    );
    expect(calls('post', `/api/validations/validation-${caseId}/waive`)[0][1]).toEqual({
      rationale: 'No eligible source evidence will arrive for this case.',
    });
    expect(await screen.findByText('Validation waived and recorded.')).toBeInTheDocument();
    confirm.mockRestore();
  });

  it('keeps validation read-only for roles without verifier permission', async () => {
    const caseId = 'case-validation-auditor';
    await mount(caseId, 'viewer');

    expect(
      await screen.findByText('Finance or IT can validate; Finance can waive.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
    expect(calls('get', `/api/validations/validation-${caseId}/candidates`)).toHaveLength(0);
  });

  it.each([
    'DUPLICATE_SALES',
    'NOSALE_EXCESS',
    'PVOID_AFTER_EXPORT',
    'EXCESSIVE_VOIDS',
    'EXCESSIVE_REFUNDS',
    'SHOPIFY_DUPLICATE_ORDER',
    'SHOPIFY_OVERAGE_REFUND',
    'SHOPIFY_PARTIAL_REFUND',
    'SHOPIFY_REFUND_MANUAL_REVIEW',
  ])('routes waiver-only %s away from the generic verifier', async (exceptionType) => {
    const caseId = `case-validation-waiver-route-${exceptionType.toLowerCase()}`;
    await mount(caseId, 'finance', 'finance_waiver', [exceptionType]);

    expect(
      await screen.findByText('Finance review and an audited waiver are required.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(await screen.findByRole('button', { name: 'Waive validation' })).toBeInTheDocument();
    expect(calls('get', `/api/validations/validation-${caseId}/candidates`)).toHaveLength(0);
  });

  it.each(['PAIDOUT_REASON_REQ', 'NOSALE_EXCESS', 'VOID_NO_ORIG', 'EXCESSIVE_VOIDS'])(
    'links an open %s case to its scoped register events before validation',
    async (exceptionType) => {
      const caseId = `case-register-event-${exceptionType.toLowerCase()}`;
      await mount(
        caseId,
        'finance',
        exceptionType === 'PAIDOUT_REASON_REQ' ? 'register_event_correction' : 'finance_waiver',
        [exceptionType],
        {
          [`GET /api/validations?case_id=${caseId}`]: [],
        }
      );

      expect(screen.getByRole('link', { name: 'Review matching register events' })).toHaveAttribute(
        'href',
        `/register-events?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&q=${exceptionType}`
      );
      const guidance: Record<string, string> = {
        PAIDOUT_REASON_REQ:
          'Correct the missing reason through the audited maker-checker workflow.',
        NOSALE_EXCESS:
          'Review the event count and recorded reason codes; a code alone does not establish intent.',
        EXCESSIVE_VOIDS:
          'Review the scoped post-void count against its applied rule and source events; the threshold is a review signal, not proof of intent.',
        VOID_NO_ORIG:
          'Find the exact original sale by store, register, transaction number, and business date.',
      };
      expect(screen.getByText(guidance[exceptionType])).toBeInTheDocument();
    }
  );

  it('routes paid-in/out reason findings to maker-checker correction instead of waiver', async () => {
    const caseId = 'case-paidout-reason-correction-route';
    await mount(caseId, 'finance', 'register_event_correction', ['PAIDOUT_REASON_REQ']);

    expect(await screen.findByText('Correct the paid-in/out reason')).toBeInTheDocument();
    expect(
      screen.getByText('IT or Finance proposes the correction; another Finance user approves it.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Review matching register events' })).toHaveAttribute(
      'href',
      '/register-events?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&q=PAIDOUT_REASON_REQ'
    );
  });

  it('routes possible Shopify duplicates to customer-confirmed human review', async () => {
    const caseId = 'case-possible-shopify-duplicate-route';
    await mount(caseId, 'finance', 'shopify_duplicate_review', [
      'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
    ]);

    expect(await screen.findByText('Review the possible Shopify duplicate')).toBeInTheDocument();
    expect(
      screen.getByText('Confirm the order pair before marking the orders distinct.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
  });

  it('fails closed when the validation response omits its scenario route', async () => {
    const caseId = 'case-validation-route-missing';
    await mount(caseId, 'finance', 'missing', ['BANK_VARIANCE']);

    expect(
      await screen.findByText('Finance must review this case before action.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
    expect(calls('get', `/api/validations/validation-${caseId}/candidates`)).toHaveLength(0);
  });

  it('routes corrected-detail and mixed findings away from generic candidates', async () => {
    const detailCaseId = 'case-validation-detail-route';
    await mount(detailCaseId, 'finance', 'corrected_detail', ['SKU_NOT_FOUND']);
    expect(
      await screen.findByText('Finance reviews corrected details, then reruns the rules.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Waive validation' })).toBeNull();
    expect(calls('get', `/api/validations/validation-${detailCaseId}/candidates`)).toHaveLength(0);

    const mixedCaseId = 'case-validation-mixed-route';
    await mount(mixedCaseId, 'finance', 'finance_review', ['SKU_NOT_FOUND', 'GL_VARIANCE']);
    expect(await screen.findAllByText('Finance review required')).not.toHaveLength(0);
    expect(screen.queryByRole('heading', { name: 'Finance posting reference' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(calls('get', `/api/validations/validation-${mixedCaseId}/candidates`)).toHaveLength(0);
  });

  it('lets Finance run the corrected-detail recheck from the case validation step', async () => {
    const caseId = 'case-operator-reference-recheck';
    const routes = pendingValidationScenario(caseId, 'corrected_detail', ['REGISTER_NOT_FOUND']);
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: true,
      message: 'Records recorded by the reconciliation run that created this case.',
      sources: ['POS'],
      records: [
        {
          transaction_id: 'txn-operator-reference-recheck',
          source_system: 'POS',
          source_record_id: 'pos-operator-reference-recheck',
          transaction_type: 'SALE',
          business_date: '2026-10-01',
          event_timestamp: '2026-10-01T10:00:00Z',
          amount: '10.00',
          currency: 'USD',
          payment_reference: null,
          settlement_reference: null,
          settlement_date: '2026-10-01',
          reconciliation_status: 'Matched',
          source_lineage: 'POS',
        },
      ],
      has_more: false,
      next_cursor: null,
    };
    const caseRoute = routes[`GET /api/cases/${caseId}`];
    if (typeof caseRoute !== 'function') throw new Error('Case fixture must be mutable');
    const casePayload = caseRoute() as {
      exceptions: { status: string }[];
    };
    casePayload.exceptions[0].status = 'Open';
    routes[`POST /api/cases/${caseId}/review-corrected-detail`] = {
      case_id: caseId,
      status: 'Closed',
      transaction_count: 1,
    };
    await mount(caseId, 'finance', 'corrected_detail', ['REGISTER_NOT_FOUND'], routes);

    const rationale = await screen.findByLabelText('Finance review rationale');
    const recheck = screen.getByRole('button', { name: 'Recheck and close case' });
    expect(recheck).toBeDisabled();
    await userEvent.type(rationale, 'Verified effective dates and fresh Store Day totals');
    expect(recheck).toBeEnabled();
    await userEvent.click(recheck);
    await waitFor(() =>
      expect(calls('post', `/api/cases/${caseId}/review-corrected-detail`)).toHaveLength(1)
    );
    expect(calls('post', `/api/cases/${caseId}/review-corrected-detail`)[0][1]).toEqual({
      rationale: 'Verified effective dates and fresh Store Day totals',
    });
    expect(await screen.findByText('Corrected details reviewed; case closed.')).toBeInTheDocument();
  });
});

describe('Case detail: ready investigation without recommendation', () => {
  it('keeps a missing currency note separate from case amounts', async () => {
    const caseId = 'case-amount-with-unknown-currency';
    const casePath = `GET /api/cases/${caseId}`;
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: {
        ...existing.case,
        currency: null,
        status: 'Pending',
        investigation_status: 'Open',
        total_exception_amount: '3420',
        total_exposure: '3420',
      },
      findings: [],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const amountCard = screen.getByText('Exception amount').parentElement;
    expect(amountCard).not.toBeNull();
    expect(within(amountCard!).getByText('3,420', { exact: true })).toBeVisible();
    expect(within(amountCard!).getByText('Currency unknown')).toBeVisible();
  });

  it('offers the investigation action in Next step when no findings are recorded', async () => {
    const caseId = 'case-open-without-investigation-findings';
    const casePath = `GET /api/cases/${caseId}`;
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: { ...existing.case, status: 'Pending', investigation_status: 'Open' },
      findings: [],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    routes[`POST /api/cases/${caseId}/investigate`] = {};
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const nextStep = await screen.findByRole('region', { name: 'Next step' });
    expect(within(nextStep).getByText('No investigation findings yet')).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Agent findings' })).not.toBeInTheDocument();
    await userEvent.click(within(nextStep).getByRole('button', { name: 'Run investigation' }));
    await waitFor(() => expect(calls('post', `/api/cases/${caseId}/investigate`)).toHaveLength(1));
    expect(await screen.findByText('Investigation run recorded.')).toBeVisible();
    expect(
      within(nextStep).queryByText(/Evidence is checked for supported, contradicted/)
    ).not.toBeInTheDocument();
  });

  const mountWithoutRecommendation = async (caseId: string, investigationStatus: string) => {
    const casePath = `GET /api/cases/${caseId}`;
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: {
        ...existing.case,
        status: ['Pending', 'In Progress', 'Awaiting Evidence', 'Escalation Required'].includes(
          investigationStatus
        )
          ? 'Open'
          : 'In Review',
        investigation_status: investigationStatus,
        evidence_completeness: investigationStatus === 'Awaiting Evidence' ? 33 : 100,
      },
      findings: [
        {
          id: `finding-${caseId}`,
          conclusion: 'Current source evidence does not confirm a cause.',
          finding_type: 'Inconclusive',
          confidence: 'Low',
        },
      ],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    routes[`POST /api/cases/${caseId}/investigate`] = {};
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );
    return screen.findByRole('region', { name: 'Next step' });
  };

  it('tells the reviewer what to do when no agent recommendation was recorded', async () => {
    const caseId = 'case-ready-without-recommendation';
    const casePath = `GET /api/cases/${caseId}`;
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: { ...existing.case, status: 'In Review', investigation_status: 'Ready for Decision' },
      findings: [
        {
          id: 'finding-ready-without-recommendation',
          conclusion: 'The current evidence does not identify a confirmed cause.',
          finding_type: 'Inconclusive',
          confidence: 'Low',
        },
      ],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    let investigationAttempts = 0;
    routes[`POST /api/cases/${caseId}/investigate`] = () =>
      investigationAttempts++ === 0
        ? apiFailure('Investigation service is temporarily unavailable.', 503)
        : {};

    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const nextStep = await screen.findByRole('region', { name: 'Next step' });
    expect(within(nextStep).getByText(/No recommendation was recorded/)).toBeVisible();
    const rerun = within(nextStep).getByRole('button', { name: 'Re-run investigation' });
    expect(rerun).toBeEnabled();
    await userEvent.click(rerun);
    expect(
      await screen.findByText('Investigation service is temporarily unavailable.')
    ).toBeVisible();
    expect(screen.queryByText('Investigation run recorded.')).not.toBeInTheDocument();
    expect(rerun).toBeEnabled();
    await userEvent.click(rerun);
    await waitFor(() => expect(calls('post', `/api/cases/${caseId}/investigate`)).toHaveLength(2));
    expect(await screen.findByText('Investigation run recorded.')).toBeVisible();
    expect(investigationAttempts).toBe(2);
  });

  it('lets an analyst rerun an overdue evidence case without requesting evidence', async () => {
    const caseId = 'case-overdue-evidence-rerun';
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const casePath = `GET /api/cases/${caseId}`;
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: {
        ...existing.case,
        status: 'Open',
        investigation_status: 'Escalation Required',
        evidence_completeness: 33,
      },
      findings: [],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    routes[`POST /api/cases/${caseId}/investigate`] = {};
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const nextStep = await screen.findByRole('region', { name: 'Next step' });
    expect(within(nextStep).getByText(/Keep the case open/)).toBeVisible();
    expect(
      within(nextStep).queryByText(/follow up on missing evidence|request evidence/i)
    ).not.toBeInTheDocument();
    await userEvent.click(within(nextStep).getByRole('button', { name: 'Re-run investigation' }));
    await waitFor(() => expect(calls('post', `/api/cases/${caseId}/investigate`)).toHaveLength(1));
    expect(await screen.findByText('Investigation run recorded.')).toBeVisible();
  });

  it('routes an evidence wait to review without exposing a request action', async () => {
    const caseId = 'case-evidence-waiting-without-recommendation';
    const casePath = `GET /api/cases/${caseId}`;
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    const existing = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...existing,
      case: {
        ...existing.case,
        status: 'Open',
        investigation_status: 'Awaiting Evidence',
        evidence_completeness: 33,
        required_evidence: ['Source transaction record'],
      },
      findings: [
        {
          id: 'finding-awaiting-evidence',
          conclusion: 'A source transaction record is missing.',
          finding_type: 'Inconclusive',
          confidence: 'Low',
        },
      ],
      recommendations: [],
    });
    routes[`GET /api/validations?case_id=${caseId}`] = [];
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'required-source-record',
        evidence_type: 'Source transaction record',
        status: 'Unavailable',
        source_system: 'POS',
        retrieved_at: '2026-10-01T10:00:00Z',
        source_record_ids: [],
      },
    ];

    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const nextStep = await screen.findByRole('region', { name: 'Next step' });
    expect(within(nextStep).getByText('Waiting for required source data')).toBeVisible();
    expect(within(nextStep).getByRole('button', { name: 'Review evidence' })).toBeEnabled();
    expect(
      within(nextStep).queryByRole('button', { name: 'Request missing evidence' })
    ).not.toBeInTheDocument();
  });

  it.each([
    ['Conflict', /Conflicting evidence needs review/, 'Review agent activity'],
    ['Needs Review', /Investigation needs a fresh review/, 'Re-run investigation'],
    ['Escalation Required', /Analyst follow-up required/, 'Review agent activity'],
    ['Pending', /Investigation has not run yet/, 'Run investigation'],
    ['In Progress', /Investigation in progress/, 'Review agent activity'],
    [
      'Investigated',
      /No current recommendation or validation action is available/,
      'Re-run investigation',
    ],
  ])(
    'gives the reviewer a state-specific next action for %s without a recommendation',
    async (status, message, action) => {
      const nextStep = await mountWithoutRecommendation(
        `case-no-recommendation-${status.toLowerCase().replaceAll(' ', '-')}`,
        status
      );
      expect(within(nextStep).getByText(message)).toBeVisible();
      expect(within(nextStep).getByRole('button', { name: action })).toBeEnabled();
    }
  );
});

describe('Case detail: missing Product source line', () => {
  it('labels an empty normalized Product code in the source-record table', async () => {
    const caseId = 'case-pos-line-without-product-code';
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const base = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...base,
      case: { ...base.case, case_type: 'Product not found', status: 'Open' },
      exceptions: base.exceptions.map((item: Record<string, any>) => ({
        ...item,
        status: 'Open',
        detection_rule_name: 'Product not found',
      })),
    };
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: true,
      sources: ['POS'],
      records: [
        {
          transaction_id: 'tx-empty-product',
          source_system: 'POS',
          source_record_id: 'pos-empty-product',
          transaction_type: 'Sale',
          business_date: '2026-10-01',
          amount: '8.00',
          currency: 'USD',
          reconciliation_status: 'Exception',
          lines: [
            {
              line_no: 1,
              item_code: '   ',
              quantity: '1',
              unit_price: '8.00',
              gross_amount: '8.00',
            },
          ],
          tenders: [],
        },
      ],
      next_cursor: null,
    };

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.reviewer'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Records & evidence/ }));

    const itemLines = screen.getByRole('region', {
      name: 'Item lines for transaction tx-empty-product',
    });
    expect(within(itemLines).getByRole('columnheader', { name: 'Product' })).toBeVisible();
    expect(within(itemLines).getByText('Not provided', { exact: true })).toBeVisible();
  });
});

describe('Case detail: cleared configured-rule review', () => {
  const cleared = [
    {
      exception_type: 'CONFIGURED_RULE_VARIANCE',
      status: 'Superseded',
      exception_amount: '0.00',
      estimated_exposure: '0.00',
    },
  ];

  it('offers the explicit review path only for a cleared rule case after amount review', () => {
    expect(isConfiguredRuleCleared('Rule breach: Donate', false, cleared)).toBe(true);
    expect(isConfiguredRuleCleared('Rule breach: Donate', true, cleared)).toBe(false);
    expect(
      isConfiguredRuleCleared('Rule breach: Donate', false, [
        ...cleared,
        {
          exception_type: 'BALANCING_VARIANCE',
          status: 'Open',
          exception_amount: '25.00',
          estimated_exposure: '25.00',
        },
      ])
    ).toBe(false);
    expect(canReviewClearedRule('Rule breach: Donate', false, 'Open', cleared)).toBe(true);
    expect(canReviewClearedRule('Rule breach: Donate', true, 'Open', cleared)).toBe(false);
    expect(canReviewClearedRule('Rule breach: Donate', false, 'Closed', cleared)).toBe(false);
    expect(canReviewClearedRule('Rule breach: Donate', false, 'Pending Validation', cleared)).toBe(
      true
    );
    expect(
      canReviewClearedRule('Rule breach: Donate', false, 'Open', [
        { ...cleared[0], status: 'Open' },
      ])
    ).toBe(false);
    expect(
      canReviewClearedRule('Rule breach: Donate', false, 'Open', [
        ...cleared,
        {
          exception_type: 'BALANCING_VARIANCE',
          status: 'Superseded',
          exception_amount: '0.00',
          estimated_exposure: '0.00',
        },
      ])
    ).toBe(false);
    expect(canReviewClearedRule('Rule breach: Donate', true, 'Pending Validation', cleared)).toBe(
      false
    );
    expect(canReviewClearedRule('Some other case', false, 'Pending Validation', cleared)).toBe(
      false
    );
  });

  it('validates a cleared total rule from current totals, not transaction candidates', async () => {
    const caseId = 'case-cleared-total-validation';
    const base = {
      case: {
        id: caseId,
        case_number: 'CASE-TOTAL-CLEAR-42',
        status: 'Pending Validation',
        case_type: 'Rule breach: Cash variance threshold',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '0.00',
        total_exposure: '0.00',
        investigation_status: 'Pending Validation',
        evidence_completeness: 100,
        assigned_to: 'finance.one',
        priority: 'Medium',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [
        {
          id: 'exception-cleared-total',
          case_id: caseId,
          exception_type: 'CONFIGURED_RULE_VARIANCE',
          exception_family: 'Rule',
          source_system: 'Store Day',
          detection_rule_id: 'cash-variance-threshold',
          detection_rule_name: 'Cash variance threshold',
          balance_level: 'Store',
          balance_dimension: 'S1',
          exception_amount: '0.00',
          estimated_exposure: '0.00',
          severity: 'Medium',
          close_impact: 'Yes',
          status: 'Superseded',
        },
      ],
      findings: [],
      recommendations: [],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    let currentCaseDetail = base;
    let currentValidation = {
      id: 'validation-cleared-total',
      case_id: caseId,
      workflow_id: 'workflow-cleared-total',
      status: 'Pending',
      expected_observation: 'The latest current store-day total clears the active rule.',
      verification_result: null as string | null,
    };
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: () => currentCaseDetail,
      [`GET /api/workflows?case_id=${caseId}`]: [
        {
          id: 'workflow-cleared-total',
          case_id: caseId,
          workflow_type: 'Configured total correction',
          state: 'Executed',
          current_step: 'Retotal completed',
        },
      ],
      [`GET /api/validations?case_id=${caseId}`]: () => [currentValidation],
      'GET /api/validations/validation-cleared-total/candidates': {
        items: [],
        has_more: false,
        next_cursor: null,
      },
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: true,
        message: 'Current Store Day totals are available.',
        sources: ['Store Day'],
        records: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      [`POST /api/cases/${caseId}/review-cleared-rule`]: () => {
        currentValidation = {
          ...currentValidation,
          status: 'Complete',
          verification_result: 'PASS: latest store-day total clears the approved rule.',
        };
        currentCaseDetail = {
          ...base,
          case: { ...base.case, status: 'Closed', investigation_status: 'Resolved' },
        };
        return currentCaseDetail.case;
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    expect(await screen.findByText('Validate cleared control')).toBeInTheDocument();
    expect(
      screen.getByText(/transaction record alone cannot validate this control/i)
    ).toBeInTheDocument();
    const close = screen.getByRole('button', { name: 'Review totals and validate' });
    expect(close).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Run validation' })).toBeNull();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(calls('get', '/api/validations/validation-cleared-total/candidates')).toHaveLength(0);

    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Latest Store Day retotal clears the approved threshold.'
    );
    expect(close).toBeEnabled();
    await userEvent.click(close);

    await waitFor(() =>
      expect(calls('post', `/api/cases/${caseId}/review-cleared-rule`)).toHaveLength(1)
    );
    expect(calls('post', `/api/cases/${caseId}/review-cleared-rule`)[0][1]).toEqual({
      rationale: 'Latest Store Day retotal clears the approved threshold.',
    });
    expect(await screen.findByText('Cleared control reviewed; case closed.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Review totals and validate' })).toBeNull();
  });
});

describe('Case detail: finding evidence state', () => {
  it('distinguishes the Product catalog specialist from the Product table evidence', () => {
    expect(specialistDisplayName('item_master')).toBe('Product catalog specialist');
    expect(specialistDisplayName('payment_settlement')).toBe('Payment settlement');
  });

  it('labels unlinked catalog snapshots as Product snapshot evidence', () => {
    expect(
      evidenceSourceRecordSummary('Product table lookup', 'item-catalog:Shopify:generation:2')
    ).toBe('Product catalog snapshot');
    expect(evidenceSourceRecordSummary('Transaction detail', 'source-record-17')).toBe(
      'Source record; no transaction link.'
    );
  });

  it('humanizes internal specialist identifiers in the evidence table', () => {
    expect(evidenceAgentLabel('item_master')).toBe('Product agent');
    expect(evidenceAgentLabel('specialist:payment_settlement')).toBe('Settlement agent');
  });

  it('omits family labels already contained in an exception name', () => {
    expect(exceptionFamilyLabel('SHOPIFY_POSSIBLE_DUPLICATE_ORDER', 'Shopify')).toBe('');
    expect(exceptionFamilyLabel('UNMATCHED_SALE', 'Payment Reconciliation')).toBe(
      'Payment reconciliation'
    );
  });

  it('labels a cited record from the evidence row even when its observation has no finding', () => {
    expect(
      citedEvidenceType(
        'catalog-snapshot-7',
        [{ cited_ids: ['catalog-snapshot-7'], evidenceTypes: ['Source record'] }],
        [
          {
            id: 'product-evidence',
            evidence_type: 'Product table lookup',
            status: 'Complete',
            source_system: 'Product table',
            retrieved_at: '2026-10-01T10:00:00Z',
            source_record_ids: ['catalog-snapshot-7'],
          },
        ]
      )
    ).toBe('Product table lookup');
  });

  it('labels Product record and snapshot citations from the fallback lookup trace', () => {
    const timeline = [
      {
        seq: 4,
        specialist_activity: {
          kind: 'evidence_fallback',
          specialist: 'Evidence validation fallback',
          exception_types: ['SKU_NOT_FOUND'],
          status: 'Completed',
          summary: 'Product sale-date availability is unverified.',
          hypotheses: [],
          contradictions: [],
          missing_evidence: [],
          step_statuses: [
            {
              tool: 'lookup_item_catalog',
              status: 'completed',
              observation: {
                items: [
                  {
                    item_code: 'SKU-LATE',
                    catalog_reference_id: 'product-ref-1',
                    catalog_snapshot_id: 'snapshot-9',
                  },
                ],
              },
            },
          ],
        },
      },
    ] as unknown as TimelineItem[];

    expect(citedEvidenceType('product-ref-1', [], [], timeline)).toBe('Product table lookup');
    expect(citedEvidenceType('snapshot-9', [], [], timeline)).toBe('Product table lookup');
    expect(
      agentObservationEvidenceTypes(
        { evidenceTypes: ['Source record'], cited_ids: ['product-ref-1', 'snapshot-9'] },
        timeline
      )
    ).toEqual(['Source record', 'Product table lookup']);
  });

  it('groups matching agent hypotheses by cause and verdict while merging citations', () => {
    const grouped = groupAgentHypotheses([
      {
        producer: 'Investigation agent',
        hypothesis: {
          cause: 'Product absent from current snapshot',
          verdict: 'supported',
          reasoning: 'The base investigator found one record.',
          cited_ids: ['POS-1', 'PRODUCT-1'],
        },
      },
      {
        producer: 'Product agent',
        hypothesis: {
          cause: ' product absent from current snapshot ',
          verdict: 'SUPPORTED',
          reasoning: 'The catalog specialist found another record.',
          cited_ids: ['POS-1', 'SNAPSHOT-2'],
        },
      },
      {
        producer: 'Product agent',
        hypothesis: {
          cause: 'Product absent from current snapshot',
          verdict: 'inconclusive',
          reasoning: 'The sale-date history is unavailable.',
          cited_ids: ['HISTORY-3'],
        },
      },
    ]);

    expect(grouped).toHaveLength(2);
    expect(grouped[0].hypothesis.cited_ids).toEqual(['POS-1', 'PRODUCT-1', 'SNAPSHOT-2']);
    expect(grouped[0].producers).toEqual(['Investigation agent', 'Product agent']);
    expect(grouped[1].hypothesis.verdict).toBe('inconclusive');
    expect(grouped[1].hypothesis.cited_ids).toEqual(['HISTORY-3']);
  });

  it('does not render evidence gaps or unsupported findings as positive', () => {
    expect(findingVariant('Supported Finding')).toBe('success');
    expect(findingVariant('Evidence Gap')).toBe('warning');
    expect(findingVariant('Inconclusive')).toBe('warning');
    expect(findingVariant('Contradicted Finding')).toBe('warning');
    expect(findingVariant('Operational Note')).toBe('secondary');
  });

  it('recognizes evidence coverage summaries without treating them as supported causes', () => {
    expect(
      isEvidenceCoverageSummary('Product not found has 2 linked evidence items covering 50.00.')
    ).toBe(true);
    expect(isEvidenceCoverageSummary('Product missing from the Product table')).toBe(false);
  });

  it('shows additional agent findings as a visible table with their cited records', async () => {
    const caseId = 'case-finding-rationale';
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: {
        case: {
          id: caseId,
          case_number: 'CASE-FINDING-1',
          status: 'In Review',
          case_type: 'Balancing Variance',
          business_date: '2026-10-01',
          store_id: 'S1',
          currency: 'USD',
          amount_needs_review: false,
          total_exception_amount: '15.00',
          total_exposure: '15.00',
          investigation_status: 'Ready for Decision',
          evidence_completeness: 100,
          assigned_to: 'finance.one',
          priority: 'Medium',
          sla_due_at: null,
          snoozed_until: null,
          created_at: '2026-10-01T10:00:00Z',
        },
        exceptions: [],
        findings: [
          {
            id: 'finding-rationale-1',
            investigation_id: 'investigation-rationale-1',
            conclusion: 'POS and processor amounts differ by 15.00 USD.',
            finding_type: 'Supported Finding',
            confidence: 'High',
            supporting_rationale:
              'POS record POS-101 declares 115.00 USD; processor capture CAP-88 records 100.00 USD in the same currency and business-day scope.',
          },
          {
            id: 'finding-rationale-older',
            investigation_id: 'investigation-rationale-older',
            created_at: '2026-09-30T10:00:00Z',
            conclusion: 'POS and processor amounts differ by 15.00 USD.',
            finding_type: 'Supported Finding',
            confidence: 'Medium',
            supporting_rationale: 'An earlier investigation reached the same conclusion.',
          },
        ],
        recommendations: [],
        decisions: [],
        truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
        next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
      },
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [
        {
          id: 'evidence-stale-1',
          evidence_type: 'Processor settlement',
          status: 'Stale',
          source_system: 'Processor',
          retrieved_at: '2026-10-01T10:00:00Z',
          source_record_ids: ['processor-1'],
          stale_reason: 'A late Processor delivery changed the Store Day evidence.',
          stale_at: '2026-10-01T11:00:00Z',
        },
      ],
      [`GET /api/cases/${caseId}/timeline`]: [
        {
          id: 'routing-rationale-1',
          seq: 1,
          event_type: 'AGENT_ROUTED',
          actor: 'investigation-agent',
          description: 'Case routed to focused agents',
          created_at: '2026-10-01T10:18:00Z',
          specialist_activity: {
            kind: 'routing_plan',
            selected: [],
            deferred_exception_types: [],
            deferred_specialist_reviews: [],
          },
        },
        {
          id: 'specialist-rationale-1',
          seq: 2,
          event_type: 'SPECIALIST_AGENT_RUN',
          actor: 'specialist:payment_settlement',
          description: 'Settlement specialist checked the processor capture',
          created_at: '2026-10-01T10:19:00Z',
          specialist_activity: {
            kind: 'specialist_run',
            specialist: 'payment_settlement',
            exception_types: ['AMOUNT_MISMATCH'],
            status: 'Completed',
            summary: 'The source capture exceeds the processor amount.',
            hypotheses: [
              {
                cause: 'POS capture exceeds processor capture.',
                verdict: 'supported',
                reasoning: 'The processor specialist found another POS source record.',
                cited_ids: ['POS-103'],
              },
            ],
            contradictions: [],
            missing_evidence: [],
          },
        },
        {
          id: 'investigation-rationale-1',
          seq: 3,
          investigation_id: 'investigation-rationale-1',
          event_type: 'AGENT_RUN',
          actor: 'investigation-agent',
          description: 'Investigation completed',
          created_at: '2026-10-01T10:30:00Z',
          specialist_activity: {
            kind: 'agent_run',
            specialist: 'investigation-agent',
            exception_types: ['AMOUNT_MISMATCH'],
            status: 'Completed',
            summary: 'POS and processor evidence supports an amount difference.',
            hypotheses: [
              {
                cause: 'POS capture exceeds processor capture.',
                verdict: 'supported',
                reasoning:
                  'POS record POS-101 declares 115.00 USD; processor capture CAP-88 records 100.00 USD in the same currency and business-day scope.',
                cited_ids: ['POS-101', 'CAP-88'],
              },
              {
                cause: 'POS capture exceeds processor capture.',
                verdict: 'supported',
                reasoning: 'The specialist independently found a second POS capture record.',
                cited_ids: ['POS-101', 'POS-102'],
              },
              {
                cause: 'POS capture exceeds processor capture.',
                verdict: 'inconclusive',
                reasoning: 'The source manifest is incomplete, so this comparison is inconclusive.',
                cited_ids: ['manifest-1'],
              },
            ],
            contradictions: [],
            missing_evidence: [],
          },
        },
      ],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        records: [],
        sources: ['POS', 'Processor'],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    expect(
      await screen.findByText('POS and processor amounts differ by 15.00 USD.')
    ).toBeInTheDocument();
    const findingsTable = screen.getByRole('table', { name: 'Other agent findings' });
    expect(within(findingsTable).getAllByRole('row')).toHaveLength(2);
    expect(
      within(findingsTable).getByText('Same finding recorded 2 times; latest run shown')
    ).toBeVisible();
    expect(within(findingsTable).getByRole('columnheader', { name: 'Finding' })).toBeVisible();
    expect(within(findingsTable).getByRole('columnheader', { name: 'Assessment' })).toBeVisible();
    expect(within(findingsTable).getByRole('columnheader', { name: 'Evidence' })).toBeVisible();
    expect(within(findingsTable).getByRole('columnheader', { name: 'Rationale' })).toBeVisible();
    expect(within(findingsTable).getByText(/Supported finding/)).toBeVisible();
    expect(
      findingsTable.querySelectorAll('tbody tr:nth-child(1) td:nth-child(3) > ul > li')
    ).toHaveLength(2);
    expect(
      within(findingsTable).getByText('Checked by Settlement agent · Investigation agent')
    ).toBeVisible();
    expect(within(findingsTable).getByText('High confidence')).toBeVisible();
    expect(
      within(findingsTable).getByText(
        /POS record POS-101 declares 115.00 USD; processor capture CAP-88 records 100.00 USD/
      )
    ).toBeInTheDocument();
    expect(
      within(findingsTable).getByText(/in the same currency and business-day scope\./)
    ).toBeInTheDocument();
    expect(
      within(findingsTable).getByRole('link', { name: 'Open cited evidence POS-101' })
    ).toHaveAttribute('href', '#records');
    expect(
      within(findingsTable).getByRole('link', { name: 'Open cited evidence CAP-88' })
    ).toHaveAttribute('href', '#records');
    expect(
      within(findingsTable).getByRole('link', { name: 'Open cited evidence POS-102' })
    ).toHaveAttribute('href', '#records');
    expect(
      within(findingsTable).getByRole('link', { name: 'Open cited evidence POS-103' })
    ).toHaveAttribute('href', '#records');
    expect(
      within(findingsTable).getAllByRole('link', { name: 'Open cited evidence POS-101' })
    ).toHaveLength(1);
    expect(findingsTable.querySelector('details, summary')).toBeNull();
    await userEvent.click(
      within(findingsTable).getByRole('button', { name: 'View agent run details' })
    );
    expect(await screen.findByText('Investigation completed')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(
      await screen.findByText('A late Processor delivery changed the Store Day evidence.')
    ).toBeInTheDocument();
  });
});

describe('Case detail: incomplete evidence decision gate', () => {
  it('withholds Product remedies when the latest fallback skipped linked source verification', async () => {
    const caseId = 'case-product-source-unverified';
    const historicalRationale = `${'The linked source Product code and receipt line remain unverified because the Product snapshot does not establish sale-date validity, '.repeat(4)}so the cause cannot be confirmed.`;
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const caseDetail = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = () => ({
      ...caseDetail,
      findings: [
        {
          id: 'historical-product-absence',
          investigation_id: 'investigation-before-source-check',
          conclusion: 'Product code absent from applied Product snapshot',
          finding_type: 'Supported Finding',
          confidence: 'High',
          supporting_rationale: historicalRationale,
        },
      ],
      recommendations: [
        {
          id: 'manual-review-before-source-check',
          investigation_id: 'investigation-before-source-check',
          disposition_type: 'Escalation',
          action_class: 'Manual Review',
          expected_workflow: '',
          financial_impact: '8.00',
          confidence: 'Medium',
          status: 'Proposed',
        },
      ],
    });
    routes[`GET /api/cases/${caseId}/timeline`] = [
      {
        id: 'fallback-without-source-check',
        seq: 9,
        event_type: 'AGENT_EVIDENCE_FALLBACK',
        actor: 'evidence-validation-fallback',
        description: 'Product lookup completed without retrieving the linked source payload.',
        created_at: '2026-12-01T10:00:00Z',
        specialist_activity: {
          kind: 'evidence_fallback',
          specialist: 'Evidence validation fallback',
          exception_types: ['SKU_NOT_FOUND'],
          status: 'Completed',
          summary: 'The Product lookup ran, but the linked source code was not checked.',
          hypotheses: [
            {
              cause: 'Product code absent from applied Product snapshot',
              verdict: 'supported',
              reasoning: 'The transaction Product code was not found in the applied snapshot.',
              cited_ids: ['PRODUCT-SNAPSHOT-17'],
            },
          ],
          contradictions: [],
          missing_evidence: [],
          steps: ['lookup_item_catalog'],
          step_statuses: [
            {
              tool: 'lookup_item_catalog',
              status: 'completed',
              observation: {
                catalog_status: 'applied_snapshot',
                items: [{ item_code: 'SKU-17', status: 'not_found_in_applied_snapshot' }],
              },
            },
          ],
        },
      },
    ];
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: true,
      message: 'One POS transaction is linked.',
      sources: ['POS'],
      has_more: false,
      records: [
        {
          transaction_id: 'TX-17',
          source_system: 'POS',
          source_record_key: 'POS-RECORD-17',
          source_record_id: 'POS-RECORD-17',
          transaction_type: 'Sale',
          business_date: '2026-12-01',
          event_timestamp: '2026-12-01T10:00:00Z',
          amount: '8.00',
          currency: 'USD',
          payment_reference: 'RECEIPT-17',
          settlement_reference: null,
          settlement_date: '2026-12-01',
          reconciliation_status: 'Exception',
          source_lineage: 'pos-map-v1',
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-17',
              description: 'Product',
              quantity: '1',
              unit_price: '8.00',
              gross_amount: '8.00',
              tax_code: null,
              tax_amount: '0.00',
            },
          ],
          tenders: [],
        },
      ],
      next_cursor: null,
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const investigationFindings = await screen.findByRole('region', {
      name: 'Investigation findings',
    });
    expect(within(investigationFindings).getByText(/Historical · unverified/)).toBeVisible();
    expect(within(investigationFindings).getByText('Historical rationale:')).toBeVisible();
    const rationale = within(investigationFindings).getByText('Historical rationale:').closest('p');
    expect(rationale?.textContent).toContain(historicalRationale);
    expect(rationale?.textContent?.length).toBeGreaterThan(302);
    expect(rationale).not.toHaveTextContent(/…$/);
    expect(within(investigationFindings).getByRole('status')).toHaveTextContent(
      /Current status: unverified.*latest review did not compare the linked POS Product code/i
    );

    const paths = await screen.findByRole('region', { name: 'Product resolution paths' });
    expect(
      within(paths).getByRole('heading', {
        name: 'Verify the POS Product code before choosing a remedy',
      })
    ).toBeVisible();
    expect(
      within(paths).getByRole('row', { name: /Source Product code not verified/ })
    ).toBeVisible();
    expect(
      within(paths).queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
    expect(
      within(paths).queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(within(paths).getByRole('link', { name: 'Open transaction evidence' })).toHaveAttribute(
      'href',
      '/transactions/TX-17#source-record'
    );

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByText('Transaction TX-17')).toBeVisible();
    expect(
      screen.queryByRole('link', { name: 'Propose Product correction for POS-RECORD-17' })
    ).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    const sourceNotVerified = await screen.findByText(/Product status is unverified/);
    expect(sourceNotVerified).toHaveTextContent('SKU-17');
    expect(
      screen.getByText(
        /This run marked Product absence as supported.*Current status is unverified/i
      )
    ).toBeVisible();
    expect(screen.getByText('Historical: supported')).toBeVisible();
  });

  it('shows a validated agent-reported POS code mismatch and blocks both remedies', async () => {
    const caseId = 'case-product-source-code-mismatch';
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    routes[`GET /api/cases/${caseId}/timeline`] = [
      {
        id: 'agent-source-code-mismatch',
        seq: 10,
        event_type: 'AGENT_RUN',
        actor: 'investigation-agent',
        description: 'Investigation completed with source mapping evidence.',
        created_at: '2026-12-01T10:00:00Z',
        specialist_activity: {
          kind: 'agent_run',
          specialist: 'Investigation agent',
          exception_types: ['SKU_NOT_FOUND'],
          status: 'Completed',
          summary: 'The POS source code differs from the normalized Product code.',
          hypotheses: [
            {
              cause: 'POS source code differs from normalized Product code',
              verdict: 'inconclusive',
              reasoning:
                'Confirm the receipt and approved mapping before choosing Product setup or line correction.',
              cited_ids: ['POS-RECORD-17', 'TX-LINE-17'],
              source_product_code: 'SKU-NEW',
              normalized_product_code: 'D335774F58F-SKU-NEW',
            },
          ],
          contradictions: [],
          missing_evidence: [],
          steps: ['list_transactions', 'lookup_item_catalog', 'get_source_record'],
          step_statuses: [],
        },
      },
    ];
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: true,
      message: 'One POS transaction is linked.',
      sources: ['POS'],
      has_more: false,
      records: [
        {
          transaction_id: 'TX-17',
          source_system: 'POS',
          source_record_key: 'POS-RECORD-17',
          source_record_id: 'POS-RECORD-17',
          transaction_type: 'Sale',
          business_date: '2026-12-01',
          event_timestamp: '2026-12-01T10:00:00Z',
          amount: '8.00',
          currency: 'USD',
          payment_reference: 'RECEIPT-17',
          settlement_reference: null,
          settlement_date: '2026-12-01',
          reconciliation_status: 'Exception',
          source_lineage: 'pos-map-v1',
          lines: [
            {
              line_no: 1,
              item_code: 'D335774F58F-SKU-NEW',
              description: 'Product',
              quantity: '1',
              unit_price: '8.00',
              gross_amount: '8.00',
              tax_code: null,
              tax_amount: '0.00',
            },
          ],
          tenders: [],
        },
      ],
      next_cursor: null,
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    const paths = await screen.findByRole('region', { name: 'Product resolution paths' });
    expect(
      within(paths).getByRole('heading', {
        name: 'Conflicting Product evidence · verify before acting',
      })
    ).toBeVisible();
    expect(within(paths).getByText(/POS reports Product code SKU-NEW/)).toBeVisible();
    expect(
      within(paths).getByRole('row', { name: /POS and normalized Product codes differ/ })
    ).toBeVisible();
    expect(
      within(paths).queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
    expect(
      within(paths).queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(
      within(paths).queryByText(/latest investigation did not compare/i)
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    const conflictNotice = (
      await screen.findByText(/Current evidence conflicts with the historical Product finding/)
    ).closest('.alert');
    expect(conflictNotice).toBeInTheDocument();
    expect(conflictNotice).toHaveTextContent('SKU-NEW');
    expect(conflictNotice).toHaveTextContent('D335774F58F-SKU-NEW');
    expect(conflictNotice).toHaveTextContent('Treat Product absence as unverified');
  });

  it('names the reference a missing evidence requirement is waiting for', async () => {
    const caseId = 'case-tax-rate-gap';
    const routes = pendingValidationScenario(caseId, 'generic', ['TAX_MISMATCH']);
    const casePath = `GET /api/cases/${caseId}`;
    const detail = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...detail,
      case: { ...detail.case, evidence_completeness: 50 },
      required_evidence: ['Transaction detail', 'Tax rates'],
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'transaction-detail',
        evidence_type: 'Transaction detail',
        status: 'Complete',
        source_system: 'POS',
        retrieved_at: '2026-10-01T10:00:00Z',
        source_record_ids: ['POS-RECORD-17'],
      },
      {
        id: 'tax-rates',
        evidence_type: 'Tax rates',
        status: 'Unavailable',
        source_system: 'Unavailable',
        retrieved_at: '2026-10-01T10:01:00Z',
        source_record_ids: [],
        reason: 'Tax code DSTRCT is not in Foundation data',
      },
    ];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );

    const gaps = await screen.findByLabelText('Required evidence gaps');
    expect(gaps).toHaveTextContent('Tax code DSTRCT is not in Foundation data');
  });

  it('matches a completed legacy Item master snapshot to the generic Product table requirement', async () => {
    const caseId = 'case-product-legacy-evidence-label';
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const detail = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...detail,
      case: { ...detail.case, evidence_completeness: 100 },
      required_evidence: ['Transaction detail', 'Product table'],
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'transaction-detail',
        evidence_type: 'Transaction detail',
        status: 'Complete',
        source_system: 'POS',
        retrieved_at: '2026-10-01T10:00:00Z',
        source_record_ids: ['POS-RECORD-17'],
      },
      {
        id: 'product-snapshot',
        evidence_type: 'Item master',
        status: 'Complete',
        source_system: 'Product table',
        retrieved_at: '2026-10-01T10:01:00Z',
        source_record_ids: ['PRODUCT-SNAPSHOT-17'],
      },
    ];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );

    expect(screen.queryByRole('heading', { name: 'Recheck linked transactions' })).toBeNull();
    expect(screen.queryByLabelText('Finance review rationale')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Recheck and close case' })).toBeNull();
    expect(screen.getByText('Evidence completeness').nextElementSibling).toHaveTextContent('100%');
    expect(screen.getByText('Findings may still be inconclusive.')).toBeVisible();
    expect(screen.queryByLabelText('Required evidence gaps')).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: /Records & evidence/ }));
    const evidenceTable = screen
      .getByRole('columnheader', { name: 'Requirement' })
      .closest('table') as HTMLElement;
    expect(within(evidenceTable).getByRole('row', { name: /Product table/ })).toHaveTextContent(
      'Complete'
    );
    expect(screen.queryByText(/item master/i)).not.toBeInTheDocument();
  });

  it('uses current requirements for blockers while retaining unrelated snapshots in evidence history', async () => {
    const caseId = 'case-product-stale-evidence';
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const base = routes[casePath] as () => Record<string, any>;
    const detail = base();
    routes[casePath] = {
      ...detail,
      case: { ...detail.case, status: 'Open', investigation_status: 'Awaiting Evidence' },
      required_evidence: ['Transaction detail', 'Product table'],
      recommendations: [
        {
          id: `recommendation-${caseId}`,
          disposition_type: 'Awaiting Source Data',
          action_class: 'Source Sync Recheck',
          financial_impact: '0',
          confidence: 'Low',
          status: 'Proposed',
        },
      ],
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      ...['Transaction detail', 'Product table', 'Source record', 'Settlement status'].map(
        (evidenceType, index) => ({
          id: `evidence-${index}`,
          evidence_type: evidenceType,
          status: 'Unavailable',
          source_system: 'Unavailable',
          retrieved_at: `2026-10-01T10:0${index}:00Z`,
          source_record_ids: [],
        })
      ),
    ];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );

    const blocker = (
      await screen.findByText(/Recommendation awaits source data; approval is blocked/)
    ).closest('.alert') as HTMLElement;
    expect(blocker).not.toHaveTextContent('Transaction detail');
    expect(blocker).not.toHaveTextContent('Source record');
    expect(blocker).not.toHaveTextContent('Settlement status');

    const evidenceGaps = screen.getByLabelText('Required evidence gaps');
    expect(evidenceGaps).toHaveTextContent('Missing: Transaction detail');
    expect(evidenceGaps).toHaveTextContent('Missing: Product table');
    expect(evidenceGaps).not.toHaveTextContent('Source record');
    expect(within(evidenceGaps).queryByRole('button', { name: 'Review evidence' })).toBeNull();
    expect(within(blocker).queryByRole('button', { name: 'Review evidence' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const evidenceTable = screen
      .getByRole('columnheader', { name: 'Requirement' })
      .closest('table') as HTMLElement;
    expect(within(evidenceTable).getByRole('columnheader', { name: 'Last checked' })).toBeVisible();
    const unavailableProduct = within(evidenceTable).getByRole('row', { name: /Product table/ });
    expect(unavailableProduct).toHaveTextContent('After Product data sync, recheck.');
    expect(within(evidenceTable).getByRole('row', { name: /Source record/ })).toHaveTextContent(
      'Unavailable'
    );
    expect(within(evidenceTable).getByRole('row', { name: /Settlement status/ })).toHaveTextContent(
      'Unavailable'
    );
  });

  it('waits for source sync before rerunning a proposed evidence-gap investigation', async () => {
    const caseId = 'case-missing-evidence-request';
    const routes = pendingValidationScenario(caseId, 'generic', ['SKU_NOT_FOUND']);
    const casePath = `GET /api/cases/${caseId}`;
    const base = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...base,
      case: {
        ...base.case,
        case_type: 'Product not found',
        status: 'Open',
        investigation_status: 'Awaiting Evidence',
        evidence_completeness: 0,
      },
      required_evidence: ['Transaction detail', 'Product table'],
      recommendations: [
        {
          id: 'recommendation-request-missing-evidence',
          disposition_type: 'Request Evidence',
          action_class: 'Evidence Retrieval',
          financial_impact: '0',
          confidence: 'Low',
          status: 'Proposed',
        },
      ],
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );

    expect(await screen.findByText('Missing: Transaction detail')).toBeInTheDocument();
    expect(screen.getByText('Missing: Product table')).toBeInTheDocument();
    expect(screen.getByText('Awaiting source data')).toBeVisible();
    expect(screen.queryByText('Request Evidence')).not.toBeInTheDocument();
    expect(screen.queryByText('Evidence Retrieval')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Re-run investigation/ })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Request missing evidence' })
    ).not.toBeInTheDocument();
  });

  it('preserves exact source identifiers in the visible evidence gap', async () => {
    const caseId = 'case-return-sale-reference-gap';
    const routes = pendingValidationScenario(caseId, 'generic', ['RETURN_LINK_UNRESOLVED']);
    const casePath = `GET /api/cases/${caseId}`;
    const base = (routes[casePath] as () => Record<string, any>)();
    routes[casePath] = {
      ...base,
      case: {
        ...base.case,
        case_type: 'Return sale link unresolved',
        status: 'Open',
        investigation_status: 'Awaiting Source Data',
        evidence_completeness: 0,
      },
      required_evidence: ['POS Sale record with exact reference SALE-MISSING'],
      recommendations: [
        {
          id: 'recommendation-return-sale-reference-gap',
          disposition_type: 'Awaiting Source Data',
          action_class: 'Source Sync Recheck',
          financial_impact: '0',
          confidence: 'Low',
          status: 'Proposed',
        },
      ],
    };
    routes[`GET /api/cases/${caseId}/reconciliation`] = {
      linked: false,
      message: 'The referenced Sale is not available in the current source records.',
      sources: ['POS'],
      records: [
        {
          transaction_id: 'tx-return-reference-gap',
          source_system: 'POS',
          source_record_id: 'POS-RETURN-RECEIPT-DEMO-001',
          source_record_key: 'source-return-reference-gap',
          source_store_id: 'STORE-1',
          source_register_id: 'R1',
          source_cashier_id: null,
          transaction_type: 'Return',
          transaction_number: 'RET-1001',
          register_id: 'R1',
          cashier_id: null,
          business_date: '2026-10-01',
          event_timestamp: '2026-10-01T14:00:00Z',
          amount: '-12.50',
          currency: 'USD',
          payment_reference: null,
          original_reference: 'SALE-MISSING',
          settlement_reference: null,
          settlement_date: '',
          reconciliation_status: 'Exception',
          source_lineage: 'pos-map-v1',
          lines: [],
          tenders: [],
        },
      ],
      next_cursor: null,
    };
    routes[`GET /api/cases/${caseId}/evidence`] = [
      {
        id: 'evidence-sale-reference-gap',
        evidence_type: 'POS Sale record with exact reference SALE-MISSING',
        status: 'Unavailable',
        source_system: 'Unavailable',
        retrieved_at: '2026-10-01T14:00:00Z',
        source_record_ids: [],
        source_details: [],
        next_action: 'Recheck once source data is available.',
      },
    ];
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled' as const,
      value: { id: caseId },
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst'),
      routes
    );

    const evidenceGaps = await screen.findByLabelText('Required evidence gaps');
    expect(evidenceGaps).toHaveTextContent(
      'Missing: POS Sale record with exact reference SALE-MISSING'
    );
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const sourceRow = screen
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('POS-RETURN-RECEIPT-DEMO-001'));
    expect(sourceRow).toBeDefined();
    expect(within(sourceRow!).getByText('Original Sale SALE-MISSING')).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'POS source Product details' })).toBeNull();
    const evidenceSection = screen.getByRole('heading', { name: /^Evidence$/ }).closest('section');
    expect(evidenceSection).not.toBeNull();
    expect(
      within(evidenceSection!).getByText('POS Sale record with exact reference SALE-MISSING')
    ).toBeVisible();
    expect(
      within(evidenceSection!).queryByText('POS sale record with exact reference sale missing')
    ).toBeNull();
  });

  it('keeps Finance from approving a source-wait recommendation even when the case status is stale', async () => {
    const caseId = 'case-evidence-pending';
    const caseDetail = {
      case: {
        id: caseId,
        case_number: 'CASE-2026-001',
        status: 'Open',
        case_type: 'Missing Refund',
        business_date: '2026-10-01',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        total_exception_amount: '50.00',
        total_exposure: '50.00',
        investigation_status: 'Ready for Decision',
        evidence_completeness: 33,
        assigned_to: 'finance.one',
        priority: 'High',
        sla_due_at: null,
        snoozed_until: null,
        created_at: '2026-10-01T10:00:00Z',
      },
      exceptions: [
        {
          id: 'exception-1',
          case_id: caseId,
          exception_type: 'MISSING_REFUND',
          exception_family: 'Settlement',
          source_system: 'POS',
          detection_rule_id: 'refund-evidence',
          detection_rule_name: 'Refund evidence required',
          balance_level: null,
          balance_dimension: null,
          exception_amount: '50.00',
          estimated_exposure: '50.00',
          severity: 'High',
          close_impact: 'Yes',
          status: 'Open',
        },
      ],
      findings: [
        {
          id: 'finding-product-catalog',
          conclusion: 'Product missing from the Product table',
          finding_type: 'inconclusive',
          confidence: 'Low',
          supporting_rationale: 'Cannot verify item master status without the product code.',
        },
      ],
      recommendations: [
        {
          id: 'recommendation-1',
          disposition_type: 'Request Evidence',
          action_class: 'Evidence Retrieval',
          expected_workflow:
            'Request the unavailable bank settlement evidence and rerun the investigation.',
          financial_impact: '0',
          confidence: 'High',
          status: 'Proposed',
        },
      ],
      decisions: [],
      truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
      next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
    };
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: caseDetail,
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [
        {
          id: 'evidence-bank-1',
          evidence_type: 'Bank settlement',
          status: 'Unavailable',
          source_system: 'Bank',
          retrieved_at: '2026-10-01T10:15:00Z',
          source_record_ids: [],
        },
        {
          id: 'evidence-processor-partial',
          evidence_type: 'Processor settlement batch',
          status: 'Partial',
          source_system: 'Processor',
          retrieved_at: '2026-10-01T10:15:00Z',
          source_record_ids: ['settlement-1'],
          reason: 'The payment is still pending at the processor.',
          next_action: 'Wait for the processor settlement update, then refresh this evidence.',
          findings: [
            {
              cause: 'Processor delay',
              verdict: 'supported',
              observation: 'The processor marks the refund pending.',
              cited_ids: ['settlement-1'],
              producer: 'specialist:payment_settlement',
              model: 'test-model',
            },
          ],
        },
        ...['Original order record', 'Merchant confirmation', 'Refund authorization'].map(
          (evidenceType, index) => ({
            id: `evidence-missing-${index}`,
            evidence_type: evidenceType,
            status: 'Unavailable',
            source_system: 'Source',
            retrieved_at: '2026-10-01T10:15:00Z',
            source_record_ids: [],
          })
        ),
      ],
      [`GET /api/cases/${caseId}/timeline`]: new WithHeaders(
        [
          {
            id: 'specialist-duplicate',
            seq: 300,
            event_type: 'SPECIALIST_AGENT_RUN',
            agent_run_id: 'audit-run-100',
            actor: 'specialist:duplicate_identity',
            description: 'Duplicate Identity completed a scoped investigation',
            created_at: '2026-10-01T10:20:00Z',
            specialist_activity: {
              kind: 'specialist_run',
              specialist: 'duplicate_identity',
              exception_types: ['DUPLICATE_SALES'],
              status: 'Completed',
              summary: 'Both sale records share the same identity fingerprint.',
              steps: [
                'list_transactions',
                'list_transactions',
                'get_source_record',
                'list_configured_transaction_rule_context',
              ],
              step_statuses: [
                {
                  tool: 'list_transactions',
                  status: 'completed',
                  records_returned: 2,
                  truncated: true,
                },
                { tool: 'list_transactions', status: 'completed', records_returned: 2 },
                { tool: 'get_source_record', status: 'failed' },
                {
                  tool: 'list_configured_transaction_rule_context',
                  status: 'completed',
                  records_returned: 1,
                  observation: {
                    configured_transaction_rule_context: {
                      release_id: 'release-21',
                      case_scope: { store_id: 'S1', business_date: '2026-10-01' },
                      historical_revision_warning:
                        'The current definition does not establish which rule revision was applied at detection.',
                      findings: [
                        {
                          exception_type: 'HIGH_VALUE_ORDER',
                          detected_rule_id: 'rule-high-value',
                          detected_rule_name: 'High-value sale',
                          current_rule_status: 'matching_rule_id_and_error_code',
                          current_rules: [
                            {
                              rule_id: 'rule-high-value',
                              name: 'High-value sale',
                              revision: 3,
                              status: 'Active',
                              conditions: [
                                { field: 'signed_amount', operator: 'gt', value: '5000' },
                              ],
                            },
                          ],
                        },
                      ],
                    },
                  },
                },
              ],
              failed_steps: ['get_source_record'],
              hypotheses: [
                {
                  cause: 'POS retransmission',
                  verdict: 'supported',
                  reasoning: 'The source records match on all required identity fields.',
                  cited_ids: ['POS-100', 'POS-101'],
                },
              ],
              contradictions: [],
              missing_evidence: ['Processor settlement'],
            },
          },
          {
            id: 'specialist-completeness',
            seq: 200,
            event_type: 'SPECIALIST_AGENT_RUN',
            agent_run_id: 'audit-run-100',
            actor: 'specialist:source_completeness',
            description: 'Source Completeness completed a scoped investigation',
            created_at: '2026-10-01T10:19:00Z',
            specialist_activity: {
              kind: 'specialist_run',
              specialist: 'source_completeness',
              exception_types: ['INCOMPLETE_FEED'],
              status: 'Completed',
              summary: 'The available manifest is incomplete.',
              steps: ['list_control_manifests'],
              hypotheses: [
                {
                  cause: 'POS retransmission',
                  verdict: 'inconclusive',
                  reasoning: 'The incomplete manifest prevents confirmation.',
                  cited_ids: ['manifest-1'],
                },
              ],
              contradictions: [],
              missing_evidence: ['Complete POS control manifest'],
            },
          },
          {
            id: 'lead-co-review',
            seq: 250,
            event_type: 'AGENT_RUN',
            agent_run_id: 'audit-run-100',
            actor: 'investigation-agent',
            description: 'Lead investigation completed the deferred Shopify duplicate review',
            created_at: '2026-10-01T10:19:30Z',
            specialist_activity: {
              kind: 'agent_run',
              specialist: 'Investigation agent',
              exception_types: ['SHOPIFY_POSSIBLE_DUPLICATE_ORDER'],
              status: 'Completed',
              summary:
                'The lead investigator checked the deferred Shopify order revision evidence and kept the possible duplicate open because no candidate revision records were returned.',
              steps: ['list_shopify_order_revisions'],
              step_statuses: [
                {
                  tool: 'list_shopify_order_revisions',
                  status: 'completed',
                  records_returned: 0,
                  observation: {
                    message: 'No Shopify order revision records were returned for the candidates.',
                  },
                },
              ],
              failed_steps: [],
              provider_attempts: [
                {
                  provider: 'claude-agent-sdk',
                  result_returned: false,
                  tool_calls: 19,
                  failure_summary: 'The SDK timed out before findings were returned.',
                },
                {
                  provider: 'messages-api',
                  result_returned: true,
                  tool_calls: 1,
                },
              ],
              provider_retries: [
                {
                  turn: 3,
                  retry: 1,
                  reason: 'provider_rate_limit',
                  wait_seconds: 2,
                  provider: 'claude-agent-sdk',
                },
              ],
              hypotheses: [],
              contradictions: [],
              missing_evidence: ['Complete Shopify candidate revision history'],
            },
          },
          {
            id: 'specialist-plan',
            seq: 100,
            event_type: 'SPECIALIST_ROUTING_PLAN',
            agent_run_id: 'audit-run-100',
            actor: 'specialist-orchestrator',
            description: 'Domain specialists selected for this case investigation',
            created_at: '2026-10-01T10:18:00Z',
            specialist_activity: {
              kind: 'routing_plan',
              selected: [
                {
                  specialist: 'duplicate_identity',
                  exception_types: ['DUPLICATE_SALES', 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER'],
                  status: 'Completed',
                },
                {
                  specialist: 'source_completeness',
                  exception_types: ['INCOMPLETE_FEED'],
                  status: 'Completed',
                },
                {
                  specialist: 'tax_pricing',
                  exception_types: ['TAX_MISMATCH'],
                  status: 'No permitted evidence tools',
                },
              ],
              deferred_exception_types: ['BANK_VARIANCE'],
              deferred_specialist_reviews: [
                {
                  specialist: 'shopify_commerce',
                  exception_types: ['SHOPIFY_POSSIBLE_DUPLICATE_ORDER'],
                },
              ],
            },
          },
        ],
        { 'x-has-more': 'true' }
      ),
      [`GET /api/cases/${caseId}/timeline?before_seq=100&limit=100`]: new WithHeaders(
        [
          {
            id: 'older-case-note',
            seq: 50,
            event_type: 'CASE_NOTE_ADDED',
            actor: 'finance',
            description: 'Earlier case note',
            created_at: '2026-09-30T10:00:00Z',
            specialist_activity: null,
          },
        ],
        { 'x-has-more': 'false' }
      ),
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        records: [],
        sources: [],
        next_cursor: null,
      },
      'GET /api/reconciliation/matches?status=Proposed': [],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      [`POST /api/cases/${caseId}/evidence/provide`]: {
        reevaluated: false,
        counts_toward_completeness: true,
      },
    };
    const user = ME('finance', 'finance.one');
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      user,
      routes
    );

    expect(
      await screen.findByText(/Recommendation awaits source data; approval is blocked/)
    ).toBeInTheDocument();
    expect(screen.getByTitle('Investigation status: Awaiting source data')).toBeVisible();
    const blocker = screen
      .getByText(/Recommendation awaits source data; approval is blocked/)
      .closest('.alert');
    expect(blocker).not.toHaveTextContent('Bank settlement');
    const evidenceGaps = screen.getByLabelText('Required evidence gaps');
    expect(evidenceGaps).toHaveTextContent('Missing: Bank settlement');
    expect(evidenceGaps).toHaveTextContent('Partial: Processor settlement batch');
    expect(evidenceGaps).toHaveTextContent('Missing: Original order record');
    expect(evidenceGaps).toHaveTextContent('Missing: Merchant confirmation');
    expect(evidenceGaps).toHaveTextContent('Missing: Refund authorization');
    expect(screen.getByRole('button', { name: 'Activity & notes' })).toBeInTheDocument();
    expect(screen.getByText(/Partial: Processor settlement batch/)).toBeInTheDocument();
    expect(screen.queryByText(/Missing or partial: Bank settlement/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Request missing evidence' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /request evidence/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence requirement')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Requested from')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));
    const nextBlocker = screen
      .getByText(/Recommendation awaits source data; approval is blocked/)
      .closest('.alert') as HTMLElement;
    expect(within(nextBlocker).queryByRole('button', { name: 'Review evidence' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    const evidenceTable = screen
      .getByRole('columnheader', { name: 'Requirement' })
      .closest('table');
    expect(evidenceTable).not.toBeNull();
    expect(within(evidenceTable!).getByRole('row', { name: /Bank settlement/ })).toHaveTextContent(
      'Unavailable'
    );
    expect(screen.queryByRole('button', { name: /request evidence/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence requirement')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Requested from')).not.toBeInTheDocument();
    expect(
      within(evidenceTable!).getByRole('row', { name: /Processor settlement batch/ })
    ).toHaveTextContent('Partial');
    expect(
      within(evidenceTable!).getByText(
        'Wait for the processor settlement update, then refresh this evidence.'
      )
    ).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /^Overview/ }));
    expect(
      screen.getByText(
        'Agent follow-up: When automatic audit is enabled, importing a matching source record refreshes the evidence and re-evaluates this case.'
      )
    ).toBeVisible();
    expect(screen.queryByText('Retrieve source evidence')).not.toBeInTheDocument();
    expect(screen.queryByText(/Request the unavailable bank settlement evidence/)).toBeNull();
    expect(screen.queryByRole('button', { name: /request evidence/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence requirement')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Requested from')).not.toBeInTheDocument();
    const nextStep = screen.getByRole('region', { name: 'Next step' });
    expect(
      within(nextStep).getByText('Product missing from the Product table')
    ).toBeInTheDocument();
    expect(
      within(nextStep).getByText(/Cannot verify product table status without the product code\./)
    ).toBeVisible();
    expect(
      within(nextStep).getAllByText(/Cannot verify product table status without the product code\./)
    ).toHaveLength(1);
    expect(screen.queryByText(/item master/i)).not.toBeInTheDocument();
    expect(screen.getByText('Evidence completeness').nextElementSibling).toHaveTextContent('33%');
    expect(screen.getByRole('progressbar', { name: 'Evidence completeness' })).toHaveAttribute(
      'aria-valuenow',
      '33'
    );
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
    expect(
      screen.getByText(
        'Matching source data and a fresh investigation are required before approval.'
      )
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Escalate' })).not.toBeInTheDocument();
    expect(calls('post', '/api/decisions')).toHaveLength(0);
    expect(
      screen.getByText(/Specialist evidence is inconclusive for POS retransmission\./i)
    ).toBeInTheDocument();
    expect(
      screen.queryByText(
        /Specialist evidence is inconclusive for POS retransmission\. Review the cited records/i
      )
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText('Review the recommendation and cited findings before deciding.')
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review specialist evidence' })).toBeEnabled();
    await userEvent.type(
      screen.getByLabelText(/Decision rationale/),
      'Need processor and bank evidence before Finance review.'
    );
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByText('Bank settlement')).toBeInTheDocument();
    const unavailableEvidenceRow = screen.getByText('Bank settlement').closest('tr') as HTMLElement;
    expect(
      within(unavailableEvidenceRow).getByText('Unavailable', { selector: 'span.badge' })
    ).toHaveClass('badge-warning');
    const partialEvidenceRow = screen
      .getAllByText('Processor settlement batch')[0]
      .closest('tr') as HTMLElement;
    expect(within(partialEvidenceRow).getByText('Partial', { selector: 'span.badge' })).toHaveClass(
      'badge-warning'
    );
    expect(screen.getAllByText('The processor marks the refund pending.')).toHaveLength(1);
    expect(screen.getByText('Settlement agent')).toBeInTheDocument();
    expect(screen.queryByText('test-model')).not.toBeInTheDocument();
    expect(screen.getAllByText('settlement-1')).toHaveLength(2);
    expect(
      within(unavailableEvidenceRow).queryByRole('button', { name: 'Provide evidence' })
    ).toBeNull();
    expect(screen.queryByRole('button', { name: 'Record evidence' })).toBeNull();
    expect(screen.queryByLabelText('What you checked or supplied')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /Activity & notes/ }));
    expect(screen.getByText('Current approved transaction-rule context')).toBeInTheDocument();
    const ruleContextSection = screen.getByRole('region', {
      name: 'Configured transaction rule context',
    });
    const ruleContextTable = within(ruleContextSection).getByRole('table');
    expect(within(ruleContextTable).getByText('HIGH_VALUE_ORDER')).toBeInTheDocument();
    expect(
      within(ruleContextTable).getByText('Signed amount is greater than 5000')
    ).toBeInTheDocument();
    expect(
      await screen.findByText('No cause confirmed; 1 candidate cause remains inconclusive.')
    ).toBeVisible();
    const reviewPlan = await screen.findByText('Review plan · 3 assigned');
    expect(reviewPlan).toBeVisible();
    expect(screen.getAllByText('Investigation run 1')).toHaveLength(4);
    expect(screen.getByText(/Lead investigator: Bank variance/i)).toBeInTheDocument();
    expect(
      screen.getByText(
        /Lead investigator co-review: Shopify commerce.*Shopify possible duplicate order/i
      )
    ).toBeInTheDocument();
    expect(screen.getByText(/Investigation agent · Completed/)).toBeInTheDocument();
    expect(screen.getByText(/19 tool calls/)).toBeInTheDocument();
    expect(screen.getByText(/The SDK timed out before findings were returned/)).toBeInTheDocument();
    expect(screen.getByText(/1 tool calls/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Provider retries' })).toHaveTextContent(
      'Claude Agent SDK: Turn 3: retried once after 2 seconds.'
    );
    expect(screen.getByText('No approved evidence source. Review manually.')).toBeInTheDocument();
    expect(screen.getAllByText(/Duplicate identity · Completed/i)).toHaveLength(2);
    expect(screen.getByRole('link', { name: 'Open cited evidence POS-100' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open cited evidence POS-101' })).toBeInTheDocument();
    expect(screen.getAllByText('Checks performed')).toHaveLength(3);
    const leadCoReviewStep = screen.getByText(/Shopify order revisions/i).closest('tr');
    expect(within(leadCoReviewStep as HTMLElement).getByText('No records')).toHaveAttribute(
      'title',
      'The lookup completed and returned no matching records.'
    );
    expect(leadCoReviewStep).toHaveTextContent('0');
    const agentSteps = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Result' }));
    expect(agentSteps).toBeDefined();
    const transactionStep = within(agentSteps as HTMLElement)
      .getByText('Sample truncated')
      .closest('tr') as HTMLElement;
    expect(
      within(transactionStep)
        .getAllByRole('cell')
        .map((cell) => cell.textContent?.trim())
    ).toEqual(['List transactions', 'CompletedSample truncated', '2', '1']);
    const unavailableStep = within(agentSteps as HTMLElement)
      .getByText('Get source record')
      .closest('tr') as HTMLElement;
    expect(within(unavailableStep).getByText('Failed')).toBeInTheDocument();
    expect(within(unavailableStep).getAllByRole('cell')[2]).toHaveTextContent('—');
    expect(within(unavailableStep).getByTitle('Not recorded')).toBeInTheDocument();
    expect(
      screen.getAllByText('Record counts are unavailable for some checks in this run.').length
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText('Result details were not recorded for this run.').length
    ).toBeGreaterThan(0);
    expect(screen.getAllByText('Source data gaps')).toHaveLength(3);
    expect(screen.getByText('Complete Shopify candidate revision history')).toBeInTheDocument();
    expect(screen.getAllByText(/Some findings are inconclusive/)).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Load older activity' }));
    expect(await screen.findByText('Earlier case note')).toBeInTheDocument();
    expect(screen.getByText(/Review plan · \d+ assigned/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load older activity' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request evidence' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Prepare evidence request/ })
    ).not.toBeInTheDocument();
  }, 10000);

  it('explains unavailable specialists and ungrounded specialist results', () => {
    expect(
      specialistFallback('Agent unavailable; deterministic investigation remains active')
    ).toMatch(/Retry or continue with rule checks/);
    expect(specialistFallback('Agent returned no grounded result')).toMatch(
      /No supported finding. Keep the case open/
    );
    expect(specialistFallback('Completed')).toBeNull();
    expect(specialistStatusLabel('Agent returned no grounded result')).toBe('No grounded finding');
    expect(
      specialistPlanGuidance([
        { status: 'Agent returned no grounded result' },
        { status: 'Agent returned no grounded result' },
      ])
    ).toEqual(['No supported finding. Keep the case open.']);
  });

  it('hides demo fixture identifiers from case activity text', () => {
    expect(
      caseTimelineDescription(
        'Synthetic scenario loaded: sku_not_found-pos-code-absent-from-applied-catalog'
      )
    ).toBe('Scenario data loaded for review.');
    expect(caseTimelineDescription('Investigation completed')).toBe('Investigation completed');
    expect(
      caseTimelineDescription(
        'Investigation INV-57102045 produced Escalation recommendation (ontology-v1.0)'
      )
    ).toBe('Recommendation disposition: Escalation.');
    expect(
      caseTimelineDescription(
        'Investigation INV-57102046 produced Request Evidence recommendation (ontology-v1.0)'
      )
    ).toBe('Saved recommendation: matching source data is needed to confirm the cause.');
    expect(caseTimelineDescription('Investigation recommended request evidence.')).toBe(
      'Saved recommendation: matching source data is needed to confirm the cause.'
    );
    expect(
      caseTimelineDescription(
        'Read-only evidence validation fallback ran because no agent tool steps were returned'
      )
    ).toBe('No specialist checks returned; fallback review ran.');
    expect(
      caseTimelineDescription(
        'Read-only evidence validation fallback ran because the agent returned no structured finding'
      )
    ).toBe('No structured finding returned; fallback review ran.');
  });

  it('describes an agent no-result run without labeling it as a failed investigation', () => {
    expect(
      caseTimelineEventDescription({
        id: 'agent-run-no-result',
        seq: 3,
        event_type: 'AGENT_RUN',
        actor: 'investigation-agent',
        description: 'Investigation agent run failed',
        created_at: '2026-10-01T10:00:00Z',
        specialist_activity: {
          kind: 'agent_run',
          specialist: 'Investigation agent',
          exception_types: ['SKU_NOT_FOUND'],
          status: 'No result returned',
          summary: '',
          hypotheses: [],
          contradictions: [],
          missing_evidence: [],
        },
      })
    ).toBe('No conclusion was returned. The existing recommendation remains in effect.');
  });

  it('turns seeded duplicate-action metadata into a clear agent action summary', () => {
    expect(
      caseTimelineEventDescription({
        id: 'duplicate-excluded',
        seq: 2,
        event_type: 'DUPLICATE_SALE_EXCLUDED',
        actor: 'store-day-agent',
        description:
          'Synthetic demo: exact copy of transaction tx-original excluded from totals after a fingerprint match; case closed',
        created_at: '2026-10-01T10:02:00Z',
        action_detail: {
          kind: 'duplicate_exclusion',
          excluded_transaction_id: 'tx-copy',
          retained_transaction_id: 'tx-original',
          match_basis: ['transaction type', 'balanced transaction detail', 'currency and amount'],
        },
      })
    ).toBe(
      'The Store Day Agent confirmed an exact match across 3 fingerprint checks, excluded the copy from Store Day totals, and closed the case.'
    );
  });

  it('explains when read-only evidence checks support an existing rule-based recommendation', () => {
    expect(
      agentRunSummary(
        'No model agent returned tool steps for this case. The evidence-validation fallback ran the listed read-only, case-scoped lookups. The evidence-validation fallback made no cause finding. The case’s existing deterministic recommendation and required human decision remain authoritative.',
        'Completed'
      )
    ).toBe(
      'No cause was found. The system checked available records; a human still needs to review the recommendation.'
    );
  });

  it('lets Finance review and approve a proposed manual reconciliation match from the case records', async () => {
    const caseId = 'case-manual-match';
    let relatedCaseAttempts = 0;
    const row = {
      transaction_id: 'pos-1',
      source_system: 'POS',
      source_record_id: 'POS-100',
      transaction_type: 'Sale',
      business_date: '2026-10-01',
      event_timestamp: '2026-10-01T10:00:00Z',
      amount: '100.00',
      currency: 'USD',
      payment_reference: 'PAY-100',
      settlement_reference: null,
      settlement_date: '2026-10-01',
      reconciliation_status: 'Unmatched',
      source_lineage: 'POS',
    };
    const routes: Routes = {
      [`GET /api/cases/${caseId}`]: {
        case: {
          id: caseId,
          case_number: 'CASE-MATCH-1',
          status: 'Open',
          case_type: 'Unmatched Sale',
          business_date: '2026-10-01',
          store_id: 'S1',
          currency: 'USD',
          amount_needs_review: false,
          total_exception_amount: '100.00',
          total_exposure: '100.00',
          investigation_status: 'Needs Review',
          evidence_completeness: 0,
          assigned_to: 'finance.one',
          priority: 'High',
          sla_due_at: null,
          snoozed_until: null,
          created_at: '2026-10-01T10:00:00Z',
        },
        exceptions: [
          {
            id: 'exception-unmatched-sale',
            case_id: caseId,
            exception_type: 'UNMATCHED_SALE',
            exception_family: 'Payment Reconciliation',
            source_system: 'POS',
            detection_rule_id: 'unmatched-sale',
            detection_rule_name: 'Unmatched sale',
            balance_level: 'Transaction',
            balance_dimension: 'POS-100',
            exception_amount: '100.00',
            estimated_exposure: '100.00',
            severity: 'High',
            close_impact: 'Yes',
            status: 'Open',
          },
        ],
        findings: [],
        recommendations: [],
        decisions: [],
        truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
        next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
      },
      [`GET /api/workflows?case_id=${caseId}`]: [],
      [`GET /api/validations?case_id=${caseId}`]: [],
      [`GET /api/policy-evaluations?case_id=${caseId}`]: [],
      [`GET /api/cases/${caseId}/evidence`]: [],
      [`GET /api/cases/${caseId}/timeline`]: [],
      [`GET /api/cases/${caseId}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${caseId}/reconciliation`]: {
        linked: false,
        message: 'POS and processor records are not linked.',
        sources: ['POS', 'Processor'],
        records: [
          row,
          {
            ...row,
            transaction_id: 'capture-1',
            source_system: 'Processor',
            source_record_id: 'CAPTURE-100',
            transaction_type: 'Capture',
            amount: '80.00',
            source_lineage: 'processor-map-v1',
          },
        ],
        has_more: false,
        next_cursor: null,
      },
      [`GET /api/cases/${caseId}/related`]: () => {
        relatedCaseAttempts += 1;
        if (relatedCaseAttempts === 1) return apiFailure('Temporary related-case outage', 503);
        return {
          case_id: caseId,
          linked: true,
          items: [
            {
              case_id: 'case-missing-tender',
              case_number: 'CASE-TENDER-1',
              case_type: 'Missing Tender',
              status: 'Open',
              shared_transaction_count: 1,
              exception_types: ['TENDER_MISSING'],
            },
          ],
          has_more: false,
          next_cursor: null,
        };
      },
      'GET /api/reconciliation/matches?status=Proposed': [
        {
          id: 'match-1',
          transaction_ids: ['pos-1'],
          transactions: [
            {
              id: 'pos-1',
              source_lineage: 'POS',
              transaction_type: 'Sale',
              amount: '100.00',
              currency: 'USD',
              payment_reference: 'PAY-100',
              settlement_reference: null,
              reconciliation_status: 'Unmatched',
            },
          ],
          source_totals: { POS: 100 },
          pos_processor_variance: 0,
          match_type: 'POS sale to processor capture',
          status: 'Proposed',
          rationale: 'Payment reference and amount agree with the processor record.',
          proposed_by: 'analyst.one',
          reviewed_by: null,
          created_at: '2026-10-01T11:00:00Z',
        },
      ],
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      'POST /api/reconciliation/matches': {},
      'POST /api/reconciliation/matches/match-1/approve': {},
    };
    const params = Object.assign(Promise.resolve({ id: caseId }), {
      status: 'fulfilled',
      value: { id: caseId },
    }) as Promise<{ id: string }>;
    const financeView = await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance', 'finance.one'),
      routes
    );

    await userEvent.click(await screen.findByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Lineage may be incomplete');
    await userEvent.click(screen.getByRole('button', { name: 'Retry related cases' }));
    expect(await screen.findByRole('heading', { name: 'Related cases' })).toBeInTheDocument();
    await waitFor(() => expect(relatedCaseAttempts).toBe(2));
    expect(screen.getByRole('link', { name: 'CASE-TENDER-1' })).toHaveAttribute(
      'href',
      '/cases/case-missing-tender'
    );
    expect(
      screen.getByText(/Adding verified tender detail does not prove a processor capture/)
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Manual record match' })).toBeVisible();
    const propose = screen.getByRole('button', { name: 'Propose match' });
    expect(propose).toBeDisabled();
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Select POS-100 for manual match' })
    );
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Select CAPTURE-100 for manual match' })
    );
    await userEvent.type(
      screen.getByLabelText('Manual match rationale'),
      'The payment reference and amount agree.'
    );
    expect(propose).toBeEnabled();
    await userEvent.click(propose);
    expect(await screen.findByText('Manual match proposed.')).toBeInTheDocument();
    expect(calls('post', '/api/reconciliation/matches')[0][1]).toEqual({
      transaction_ids: ['pos-1', 'capture-1'],
      rationale: 'The payment reference and amount agree.',
    });
    expect(
      await screen.findByRole('link', { name: 'Propose correction for POS-100' })
    ).toHaveAttribute('href', '/corrections/new?transaction_id=pos-1&case_id=case-manual-match');
    expect(
      screen.queryByRole('link', { name: 'Propose correction for CAPTURE-100' })
    ).not.toBeInTheDocument();
    expect(
      await screen.findByRole('heading', { name: 'Pending manual match review' })
    ).toBeInTheDocument();
    expect(
      screen.getByText('Payment reference and amount agree with the processor record.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve match' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Approve match' }));
    await waitFor(() =>
      expect(calls('post', '/api/reconciliation/matches/match-1/approve')).toHaveLength(1)
    );
    expect(await screen.findByText('Manual match approved.')).toBeInTheDocument();

    financeView.unmount();
    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('analyst', 'manager.one'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Records & evidence/ }));
    expect(await screen.findByRole('region', { name: 'Manual record match' })).toBeVisible();
    await screen.findByRole('heading', { name: 'Pending manual match review' });
    expect(screen.queryByRole('button', { name: 'Approve match' })).not.toBeInTheDocument();
    expect(
      screen.getByText('A Finance approver must approve or reject this proposal.')
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Select POS-100 for manual match' })
    );
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Select CAPTURE-100 for manual match' })
    );
    await userEvent.type(
      screen.getByLabelText('Manual match rationale'),
      'The Sales Auditor has verified the source reference and amount.'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Propose match' }));
    expect(await screen.findByText('Manual match proposed.')).toBeInTheDocument();
    expect(calls('post', '/api/reconciliation/matches')[0][1]).toEqual({
      transaction_ids: ['pos-1', 'capture-1'],
      rationale: 'The Sales Auditor has verified the source reference and amount.',
    });
  });
});

describe('Case detail: Register and Cashier agent lookup trace', () => {
  it('shows each reference outcome beside the completed lookup check', async () => {
    const caseId = 'case-register-cashier-lookup-trace';
    const routes = pendingValidationScenario(caseId, 'generic', [
      'REGISTER_NOT_FOUND',
      'CASHIER_NOT_FOUND',
    ]);
    routes[`GET /api/cases/${caseId}/timeline`] = [
      {
        id: 'register-cashier-reference-check',
        seq: 2,
        event_type: 'AGENT_EVIDENCE_FALLBACK',
        actor: 'evidence-validation-fallback',
        description: 'Checked Register and Cashier references.',
        created_at: '2026-12-01T10:00:00Z',
        specialist_activity: {
          kind: 'evidence_fallback',
          specialist: 'Evidence validation fallback',
          exception_types: ['REGISTER_NOT_FOUND', 'CASHIER_NOT_FOUND'],
          status: 'Completed',
          summary: 'The reference lookup completed.',
          hypotheses: [],
          contradictions: [],
          missing_evidence: [],
          steps: [
            'list_transactions',
            'list_transaction_details',
            'lookup_register_cashier_references',
          ],
          step_statuses: [
            {
              tool: 'list_transactions',
              status: 'completed',
              records_returned: 1,
              input_summary: 'Case store and business date; no additional filters',
            },
            {
              tool: 'list_transaction_details',
              status: 'not_applicable',
              records_returned: null,
              input_summary: 'Skipped: no scoped transaction records were returned.',
            },
            {
              tool: 'lookup_register_cashier_references',
              status: 'completed',
              records_returned: 1,
              input_summary: 'Case store and business date; no additional filters',
              observation: {
                reference_scope: 'Current Register and Cashier references',
                transactions: [
                  {
                    transaction_id: `transaction-${caseId}`,
                    register: {
                      code: 'REG-9',
                      status: 'active',
                      reference_id: 'register-reference-9',
                      effective_date_state: 'not_recorded',
                    },
                    cashier: { code: 'CASH-4', status: 'not_found' },
                  },
                ],
              },
            },
          ],
        },
      },
    ];
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Activity & notes/ }));

    const lookupTable = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Calls' }));
    expect(lookupTable).toBeDefined();
    const lookupRow = within(lookupTable as HTMLElement)
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('Lookup register cashier references'));
    expect(lookupRow).toBeDefined();
    expect(lookupRow).toHaveTextContent(/Register REG-9 · active · effective dates not recorded/);
    expect(lookupRow).toHaveTextContent(/Cashier CASH-4 · no exact match/);
    expect(screen.queryByRole('button', { name: /request evidence/i })).not.toBeInTheDocument();
    expect(lookupRow).toHaveTextContent(/Lookup register cashier references/);
    expect(
      screen.getByText('Lookup scope: Case store and business date; no additional filters')
    ).toBeVisible();
    const skippedDetailRow = within(lookupTable as HTMLElement)
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('List transaction details'));
    expect(skippedDetailRow).toHaveTextContent(
      'Skipped: no scoped transaction records were returned.'
    );
    expect(within(skippedDetailRow as HTMLElement).getAllByRole('cell')[3]).toHaveTextContent('0');
  });
});

describe('Case detail: Tender agent lookup trace', () => {
  it('shows the exact Tender code and warns when its reference changed after case detection', async () => {
    const caseId = 'case-tender-reference-updated-after-detection';
    const routes = pendingValidationScenario(caseId, 'generic', ['MISSING_TRAN']);
    routes[`GET /api/cases/${caseId}/timeline`] = [
      {
        id: 'tender-reference-updated-check',
        seq: 2,
        event_type: 'AGENT_EVIDENCE_FALLBACK',
        actor: 'evidence-validation-fallback',
        description: 'Checked the Tender code on the transaction.',
        created_at: '2026-12-01T10:00:00Z',
        specialist_activity: {
          kind: 'evidence_fallback',
          specialist: 'Evidence validation fallback',
          exception_types: ['MISSING_TRAN'],
          status: 'Completed',
          summary: 'The current Tender reference changed after case detection.',
          hypotheses: [],
          contradictions: [],
          missing_evidence: [],
          steps: ['lookup_tender_references'],
          step_statuses: [
            {
              tool: 'lookup_tender_references',
              status: 'completed',
              records_returned: 1,
              observation: {
                catalog_status: 'references_present',
                tender_types: [
                  {
                    tender_type: 'CARD-NEW',
                    status: 'active',
                    reference_id: 'tender-ref-9',
                    name: 'Card payment',
                    reference_updated_at: '2026-12-01T09:00:00Z',
                    updated_after_case_detection: true,
                  },
                ],
              },
            },
          ],
        },
      },
    ];
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Activity & notes/ }));

    const lookupTable = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Calls' }));
    const lookupRow = within(lookupTable as HTMLElement)
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('Lookup tender references'));
    expect(lookupRow).toHaveTextContent(
      'Tender CARD-NEW · Active · Reference name Card payment · Reference tender-ref-9 · Reference updated after case detection; sale-date validity is unverified'
    );
  });

  it('shows when no tender type was available for a reference lookup', async () => {
    const caseId = 'case-tender-lookup-without-tender-rows';
    const routes = pendingValidationScenario(caseId, 'generic', ['TENDER_MISSING']);
    routes[`GET /api/cases/${caseId}/timeline`] = [
      {
        id: 'tender-reference-check',
        seq: 2,
        event_type: 'AGENT_EVIDENCE_FALLBACK',
        actor: 'evidence-validation-fallback',
        description: 'Checked Tender references against transaction details.',
        created_at: '2026-12-01T10:00:00Z',
        specialist_activity: {
          kind: 'evidence_fallback',
          specialist: 'Evidence validation fallback',
          exception_types: ['TENDER_MISSING'],
          status: 'Completed',
          summary: 'No Tender type was available to compare.',
          hypotheses: [],
          contradictions: [],
          missing_evidence: [],
          steps: ['list_transactions', 'lookup_tender_references'],
          step_statuses: [
            { tool: 'list_transactions', status: 'completed', records_returned: 1 },
            {
              tool: 'lookup_tender_references',
              status: 'completed',
              records_returned: 0,
              observation: {
                catalog_status: 'not_queried_no_tender_types',
                note: 'No tender types were present in the inspected transaction details.',
                tender_types: [],
              },
            },
          ],
        },
      },
    ];
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Activity & notes/ }));

    const stepTable = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Calls' }));
    expect(stepTable).toBeDefined();
    const lookupRow = within(stepTable as HTMLElement)
      .getAllByRole('row')
      .find((row) => row.textContent?.includes('Lookup tender references'));
    expect(lookupRow).toBeDefined();
    expect(lookupRow).toHaveTextContent(
      'No tender types were present in the inspected transaction details.'
    );
    expect(lookupRow).toHaveTextContent('No records');
  });
});

describe('Case detail: Tax reference lookup trace', () => {
  it('shows the Tax rate/date result and explains an empty lookup', async () => {
    const caseId = 'case-tax-reference-lookup-trace';
    const routes = pendingValidationScenario(caseId, 'generic', ['TAX_AMOUNT_MISMATCH']);
    const makeEvent = (id: string, seq: number, observation: Record<string, unknown>) => ({
      id,
      seq,
      event_type: 'AGENT_EVIDENCE_FALLBACK',
      actor: 'evidence-validation-fallback',
      description: 'Checked Tax code references.',
      created_at: `2026-12-01T10:0${seq}:00Z`,
      specialist_activity: {
        kind: 'evidence_fallback',
        specialist: 'Evidence validation fallback',
        exception_types: ['TAX_AMOUNT_MISMATCH'],
        status: 'Completed',
        summary: 'Compared inspected Tax codes with current references.',
        hypotheses: [],
        contradictions: [],
        missing_evidence: [],
        steps: ['lookup_tax_code_references'],
        step_statuses: [
          {
            tool: 'lookup_tax_code_references',
            status: 'completed',
            records_returned: Array.isArray(observation.tax_codes)
              ? observation.tax_codes.length
              : 0,
            observation,
          },
        ],
      },
    });
    routes[`GET /api/cases/${caseId}/timeline`] = [
      makeEvent('tax-reference-result', 1, {
        business_date: '2026-10-01',
        tax_codes: [
          {
            tax_code: 'VAT-7',
            status: 'active',
            reference_id: 'tax-ref-7',
            name: 'Standard VAT',
            rate_status: 'present',
            effective_date_status: 'applicable',
            configuration: {
              tax_rate: '0.07',
              effective_from: '2026-01-01',
              jurisdiction: 'North region',
            },
          },
        ],
      }),
      makeEvent('tax-reference-empty', 2, {
        business_date: '2026-10-01',
        note: 'No tax codes were present in the inspected transaction details.',
        tax_codes: [],
      }),
    ];
    const value = { id: caseId };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });

    await renderAs(
      <Suspense fallback="Loading case">
        <CaseDetailPage params={params} />
      </Suspense>,
      ME('finance'),
      routes
    );
    await userEvent.click(await screen.findByRole('button', { name: /Activity & notes/ }));

    expect(
      await screen.findByText(
        'Tax code VAT-7 · Active · Reference name Standard VAT · Reference tax-ref-7 · Rate 0.07 · effective on business date'
      )
    ).toBeVisible();
    expect(
      screen.getByText('No tax codes were present in the inspected transaction details.')
    ).toBeVisible();
  });
});
