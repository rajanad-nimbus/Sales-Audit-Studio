'use client';

import {
  CaseReviewFocus,
  caseReviewFocus,
  caseReviewFocuses,
} from '@/components/cases/CaseReviewFocus';
import {
  CorrectedDetailReview,
  canReviewCorrectedDetail,
} from '@/components/cases/CorrectedDetailReview';
import { CaseSteps, StepSection } from '@/components/cases/CaseJourney';
import {
  CaseOperatorResolutionPaths,
  CaseResolutionPaths,
  canProposeProductCorrection,
  reportedProductCodeState,
  singleReportedProductCode,
  singleReportedProductTransactionId,
} from '@/components/cases/CaseResolutionPaths';
import { CaseReviewPack } from '@/components/cases/CaseReviewPack';
import { RelatedCasesPanel, type RelatedCasesResult } from '@/components/cases/RelatedCasesPanel';
import {
  CaseSequenceGapStatus,
  type SequenceGapSummary,
} from '@/components/cases/CaseSequenceGapStatus';
import { RefundActivityContext } from '@/components/cases/RefundActivityContext';
import { ShopifyRevisionReview } from '@/components/cases/ShopifyRevisionReview';
import { TransactionRuleContext } from '@/components/cases/TransactionRuleContext';

import { actorLabel } from '@/lib/activityUtil';
import { isFinancePostingReference } from '@/lib/caseOwnership';
import {
  caseTimelineEventDescription,
  caseTimelineEventTitle,
  isVisibleCaseTimelineEvent,
} from '@/lib/caseTimeline';
import {
  codeLabel,
  humanizeCodesInText,
  humanizeKey,
  genericAuditTerms,
  plural,
  sourceLabel,
  statusLabel,
} from '@/lib/humanize';
import { Fragment, use, useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { SkeletonRows, useToast } from '@/components/Feedback';
import { Alert, Badge, Button, Card, DataTable, Field, StructuredValue } from '@/components/ui';
import { InvestigationStatusBadge, PriorityBadge, StatusBadge } from '@/components/CaseTable';
import { AgentModeNotice, useAgentMode } from '@/components/AgentMode';
import { useMe } from '@/components/UserMenu';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import { canRequestErrorOverride } from '@/lib/errorOverrides';
import {
  api,
  CaseDetail,
  Finding,
  NimbusException,
  EvidenceItem,
  EvidenceConflict,
  TimelineItem,
  Workflow,
  Validation,
  ValidationCandidate,
  ValidationCandidatePage,
  PolicyEval,
  ReconciliationDetail,
  ManualMatch,
  caseMoney,
  money,
} from '@/lib/api';

type Tab = 'overview' | 'records' | 'activity';
type CaseHistorySection = 'exceptions' | 'findings' | 'recommendations' | 'decisions';
type CaseEvidenceObservation = NonNullable<EvidenceItem['findings']>[number] & {
  evidenceTypes: string[];
  producers: string[];
};
export type ProductCatalogCheck = {
  itemCode: string;
  status: string;
  catalogStatus?: string | null;
  catalogSource?: string | null;
  catalogRevision?: number | null;
  effectiveDateSupport?: string | null;
  validOnBusinessDate?: boolean | null;
  snapshotId?: string | null;
  sourceRecordIds: string[];
  transactionLineIds: string[];
};
export type ProductSourceCheck = {
  sourceRecordId?: string;
  sourceSystem?: string;
  status?: string;
  productCode?: string;
  itemStatus?: string;
  statusEffect?: string;
  mapping?: string;
  truncated?: boolean;
};
type ProductActivity = Extract<
  NonNullable<TimelineItem['specialist_activity']>,
  { kind: 'agent_run' | 'specialist_run' | 'evidence_fallback' }
>;
type ProductActivityStep = NonNullable<ProductActivity['step_statuses']>[number];
type StoreReferenceLookup = NonNullable<ProductActivityStep['observation']>['transactions'];

export function storeReferenceLookupSummary(
  transaction: NonNullable<StoreReferenceLookup>[number]
): string {
  const referenceStatus =
    transaction.status === 'not_configured'
      ? 'Store references not configured'
      : transaction.status === 'not_found'
        ? 'No exact Store match'
        : transaction.status === 'inactive'
          ? 'Store reference inactive'
          : transaction.status === 'active'
            ? 'Store reference active'
            : transaction.status
              ? pretty(transaction.status)
              : 'Store reference status unavailable';
  const effectiveDate =
    transaction.effective_on_transaction_date === true
      ? 'effective on business date'
      : transaction.effective_on_transaction_date === false
        ? 'not effective on business date'
        : transaction.effective_date_state === 'not_recorded'
          ? 'effective dates not recorded'
          : undefined;
  return [
    transaction.source_store_id ? `POS Store ${transaction.source_store_id}` : undefined,
    referenceStatus,
    transaction.reference_id ? `Reference ${transaction.reference_id}` : undefined,
    transaction.business_date ? `Business date ${transaction.business_date}` : undefined,
    effectiveDate,
  ]
    .filter(Boolean)
    .join(' · ');
}

function referenceStatusSummary(
  label: 'Register' | 'Cashier',
  reference:
    | NonNullable<NonNullable<StoreReferenceLookup>[number]['register']>
    | NonNullable<NonNullable<StoreReferenceLookup>[number]['cashier']>
): string {
  const status =
    reference.status === 'not_recorded'
      ? 'ID not recorded'
      : reference.status === 'not_configured'
        ? 'reference list not configured'
        : reference.status === 'not_found'
          ? 'no exact match'
          : reference.status === 'inactive'
            ? 'inactive'
            : reference.status === 'active'
              ? 'active'
              : reference.status
                ? pretty(reference.status)
                : 'status unavailable';
  const effectiveDate =
    reference.effective_on_transaction_date === true
      ? 'effective on business date'
      : reference.effective_on_transaction_date === false
        ? 'not effective on business date'
        : reference.effective_date_state === 'not_recorded'
          ? 'effective dates not recorded'
          : undefined;
  return [
    `${label}${reference.code ? ` ${reference.code}` : ''} · ${status}`,
    effectiveDate,
    reference.reference_id ? `Reference ${reference.reference_id}` : undefined,
  ]
    .filter(Boolean)
    .join(' · ');
}

export function registerCashierLookupSummary(
  transaction: NonNullable<StoreReferenceLookup>[number]
): string {
  return (['register', 'cashier'] as const)
    .flatMap((key) => {
      const reference = transaction[key];
      return reference
        ? [referenceStatusSummary(key === 'register' ? 'Register' : 'Cashier', reference)]
        : [];
    })
    .join(' ; ');
}

type TenderReferenceLookup = NonNullable<
  NonNullable<ProductActivityStep['observation']>['tender_types']
>;

export function tenderReferenceLookupSummary(tender: TenderReferenceLookup[number]): string {
  const status =
    tender.status === 'active'
      ? 'Active'
      : tender.status === 'inactive'
        ? 'Inactive'
        : tender.status === 'not_found_in_available_references'
          ? 'Not found in available references'
          : tender.status
            ? pretty(tender.status)
            : 'Status unavailable';
  return [
    `Tender ${tender.tender_type ?? 'type unavailable'} · ${status}`,
    tender.name ? `Reference name ${tender.name}` : undefined,
    tender.reference_id ? `Reference ${tender.reference_id}` : undefined,
    tender.updated_after_case_detection === true
      ? 'Reference updated after case detection; sale-date validity is unverified'
      : undefined,
  ]
    .filter(Boolean)
    .join(' · ');
}

type TaxReferenceLookup = NonNullable<NonNullable<ProductActivityStep['observation']>['tax_codes']>;

export function taxReferenceLookupSummary(tax: TaxReferenceLookup[number]): string {
  const status =
    tax.status === 'active'
      ? 'Active'
      : tax.status === 'inactive'
        ? 'Inactive'
        : tax.status === 'not_found_in_available_references'
          ? 'Not found in available references'
          : tax.status
            ? pretty(tax.status)
            : 'Status unavailable';
  const rate = tax.configuration?.rate ?? tax.configuration?.tax_rate;
  const effectiveDate =
    tax.effective_date_status === 'applicable'
      ? 'effective on business date'
      : tax.effective_date_status === 'not_applicable'
        ? 'not effective on business date'
        : tax.effective_date_status === 'invalid'
          ? 'effective dates are invalid'
          : tax.effective_date_status === 'not_recorded'
            ? 'effective dates not recorded'
            : undefined;
  return [
    `Tax code ${tax.tax_code ?? 'unavailable'} · ${status}`,
    tax.name ? `Reference name ${tax.name}` : undefined,
    tax.reference_id ? `Reference ${tax.reference_id}` : undefined,
    rate !== undefined
      ? `Rate ${rate}`
      : tax.rate_status === 'not_recorded'
        ? 'Rate not recorded'
        : undefined,
    effectiveDate,
  ]
    .filter(Boolean)
    .join(' · ');
}

export function transactionDetailLookupSummaries(
  observation: NonNullable<ProductActivityStep['observation']>
): string[] {
  const ids = new Set([
    ...(observation.transaction_ids ?? []),
    ...(observation.component_counts ?? []).map((item) => item.transaction_id),
    ...(observation.balance_checks ?? []).flatMap((item) =>
      item.transaction_id ? [item.transaction_id] : []
    ),
    ...(observation.line_count_checks ?? []).flatMap((item) =>
      item.transaction_id ? [item.transaction_id] : []
    ),
  ]);
  return [...ids].map((transactionId) => {
    const components = observation.component_counts?.find(
      (item) => item.transaction_id === transactionId
    );
    const lineCheck = observation.line_count_checks?.find(
      (item) => item.transaction_id === transactionId
    );
    const balance = observation.balance_checks?.find(
      (item) => item.transaction_id === transactionId
    );
    const summary = [`Transaction ${transactionId}`];
    if (components) {
      summary.push(
        `Lines ${components.lines} · Taxes ${components.taxes} · Discounts ${components.discounts} · Tenders ${components.tenders}`
      );
    }
    if (lineCheck) {
      summary.push(
        lineCheck.expected_line_count == null
          ? `Loaded ${lineCheck.canonical_line_count ?? 0} lines · ${pretty(lineCheck.comparison ?? 'line count unverified')}`
          : `${lineCheck.expected_line_count} source-declared lines · ${lineCheck.canonical_line_count ?? 0} loaded · ${pretty(lineCheck.comparison ?? 'line count checked')}`
      );
    }
    if (balance) {
      const amounts = [
        balance.header_amount ? `header ${balance.header_amount}` : undefined,
        balance.expected_total ? `expected ${balance.expected_total}` : undefined,
        balance.tendered ? `tendered ${balance.tendered}` : undefined,
        balance.total_variance && balance.total_variance !== '0.00'
          ? `variance ${balance.total_variance}`
          : undefined,
      ]
        .filter(Boolean)
        .join(', ');
      summary.push(
        `Balance ${pretty(balance.status ?? 'not recorded')}${amounts ? ` · ${amounts}` : ''}`
      );
    }
    if (components?.truncated_components?.length) {
      summary.push(`Sample truncated: ${components.truncated_components.map(pretty).join(', ')}`);
    }
    return summary.join(' · ');
  });
}

/** Return only agent evidence emitted for the investigation that owns a recommendation. */
export function recommendationTimelineEvidence(
  timeline: TimelineItem[],
  investigationId?: string
): TimelineItem[] {
  if (!investigationId) return [];
  const ordered = [...timeline].sort((left, right) => left.seq - right.seq);
  const anchorIndex = ordered.findIndex(
    (event) =>
      (event.id === investigationId && event.specialist_activity?.kind === 'agent_run') ||
      event.investigation_id === investigationId
  );
  if (anchorIndex < 0) return [];

  let latestPlanIndex = -1;
  for (let index = 0; index < anchorIndex; index += 1) {
    if (ordered[index].specialist_activity?.kind === 'routing_plan') latestPlanIndex = index;
  }
  const startIndex = latestPlanIndex >= 0 ? latestPlanIndex + 1 : anchorIndex;
  return ordered.slice(startIndex, anchorIndex + 1).filter((event) => {
    const kind = event.specialist_activity?.kind;
    return kind === 'agent_run' || kind === 'specialist_run' || kind === 'evidence_fallback';
  });
}

/** Keep repeated agent conclusions readable while retaining their full run history in Activity. */
export function groupRepeatedFindings(findings: Finding[]) {
  const groups = new Map<string, { finding: Finding; count: number }>();
  for (const finding of findings) {
    const key = `${finding.finding_type.trim().toLowerCase()}\u0000${finding.conclusion.trim().replace(/\s+/g, ' ').toLowerCase()}`;
    const existing = groups.get(key);
    if (!existing) {
      groups.set(key, { finding, count: 1 });
      continue;
    }
    existing.count += 1;
    if (Date.parse(finding.created_at ?? '') > Date.parse(existing.finding.created_at ?? '')) {
      existing.finding = finding;
    }
  }
  return [...groups.values()];
}

export function groupAgentHypotheses<
  T extends { cause: string; verdict: string; cited_ids: string[] },
>(entries: { hypothesis: T; producer: string }[]) {
  const groups = new Map<string, { hypothesis: T; producers: string[] }>();
  for (const entry of entries) {
    const { hypothesis, producer } = entry;
    const key = JSON.stringify([
      hypothesis.cause.trim().replace(/\s+/g, ' ').toLocaleLowerCase(),
      hypothesis.verdict.trim().toLocaleLowerCase(),
    ]);
    const existing = groups.get(key);
    if (!existing) {
      groups.set(key, {
        hypothesis: { ...hypothesis, cited_ids: [...hypothesis.cited_ids] },
        producers: [producer],
      });
      continue;
    }
    for (const citedId of hypothesis.cited_ids) {
      if (!existing.hypothesis.cited_ids.includes(citedId))
        existing.hypothesis.cited_ids.push(citedId);
    }
    if (!existing.producers.includes(producer)) existing.producers.push(producer);
  }
  return [...groups.values()];
}

export function fullFindingRationale(value?: string | null) {
  return (
    value
      ?.trim()
      .split(/\r?\n/)
      .map((line) => line.replace(/[\t ]+/g, ' ').trim())
      .join('\n') ?? ''
  );
}

function latestProductActivity(
  timeline: TimelineItem[],
  hasEvidence: (step: ProductActivityStep) => boolean
): ProductActivity | undefined {
  return timeline
    .filter((event) =>
      ['agent_run', 'specialist_run', 'evidence_fallback'].includes(
        event.specialist_activity?.kind ?? ''
      )
    )
    .sort((left, right) => right.seq - left.seq)
    .map((event) => event.specialist_activity)
    .find((activity): activity is ProductActivity => {
      if (!activity || activity.kind === 'routing_plan') return false;
      return (activity.step_statuses ?? []).some(hasEvidence);
    });
}

export function latestProductCatalogChecks(timeline: TimelineItem[]): ProductCatalogCheck[] {
  const activity = latestProductActivity(
    timeline,
    (step) =>
      step.status === 'completed' &&
      ((step.tool === 'lookup_item_catalog' && step.observation?.items !== undefined) ||
        (step.tool === 'get_source_record' &&
          step.observation?.catalog_recheck?.items !== undefined))
  );
  if (!activity) return [];
  const observations = (activity.step_statuses ?? []).flatMap((step) => {
    if (step.status !== 'completed') return [];
    if (step.tool === 'lookup_item_catalog') return [step.observation];
    if (step.tool === 'get_source_record' && step.observation?.catalog_recheck)
      return [step.observation.catalog_recheck];
    return [];
  });
  return observations
    .filter((observation) => observation?.catalog_status === 'applied_snapshot')
    .flatMap((observation) =>
      (observation?.items ?? []).map((item) => ({
        itemCode: item.item_code,
        status: item.status,
        catalogStatus: observation?.catalog_status,
        catalogSource: observation?.catalog_source,
        catalogRevision: observation?.catalog_revision,
        effectiveDateSupport: item.effective_date_support ?? observation?.effective_date_support,
        validOnBusinessDate: item.valid_on_business_date,
        snapshotId: item.catalog_snapshot_id,
        sourceRecordIds: item.source_record_ids ?? [],
        transactionLineIds: item.transaction_line_ids ?? [],
      }))
    );
}

export function latestProductSourceChecks(timeline: TimelineItem[]): ProductSourceCheck[] {
  const activity = latestProductActivity(
    timeline,
    (step) =>
      step.tool === 'get_source_record' &&
      step.status === 'completed' &&
      Boolean(step.observation?.source_record_id || step.observation?.source_records?.length)
  );
  if (!activity) return [];
  return (activity.step_statuses ?? [])
    .filter((step) => step.tool === 'get_source_record' && step.status === 'completed')
    .flatMap((step) => {
      const records = step.observation?.source_records ?? [step.observation ?? {}];
      return records
        .filter((record) => record.source_record_id)
        .map((record) => {
          const context = record.source_context ?? {};
          const field = (...names: string[]) => {
            const wanted = new Set(names.map((name) => name.toLowerCase()));
            const found = new Set<string>();
            const collect = (value: unknown) => {
              if (Array.isArray(value)) {
                value.forEach(collect);
              } else if (value && typeof value === 'object') {
                for (const [key, child] of Object.entries(value)) {
                  if (
                    wanted.has(key.toLowerCase()) &&
                    (typeof child === 'string' ||
                      typeof child === 'number' ||
                      typeof child === 'boolean')
                  ) {
                    found.add(String(child));
                  } else {
                    collect(child);
                  }
                }
              }
            };
            collect(context);
            return found.size ? [...found].join(', ') : undefined;
          };
          return {
            sourceRecordId: record.source_record_id,
            sourceSystem: record.source_system,
            status: record.status,
            productCode: field('item_code', 'product_code', 'sku', 'product_id'),
            itemStatus: field('item_status', 'product_status', 'status_code'),
            statusEffect: field('item_status_effect'),
            mapping: field('mapping_status', 'source_mapping'),
            truncated: record.truncated,
          };
        })
        .filter(
          (check) =>
            check.productCode !== undefined ||
            check.itemStatus !== undefined ||
            check.statusEffect !== undefined ||
            check.mapping !== undefined
        );
    });
}

function latestAgentProductCodeMismatch(timeline: TimelineItem[]) {
  const latestRun = timeline
    .filter((event) =>
      ['agent_run', 'specialist_run', 'evidence_fallback'].includes(
        event.specialist_activity?.kind ?? ''
      )
    )
    .sort((left, right) => right.seq - left.seq)[0]?.specialist_activity;
  if (!latestRun || latestRun.kind === 'routing_plan') return undefined;
  return latestRun.hypotheses.find(
    (hypothesis) =>
      hypothesis.cause === 'POS source code differs from normalized Product code' &&
      hypothesis.verdict.toLocaleLowerCase() === 'inconclusive' &&
      !!hypothesis.source_product_code?.trim() &&
      !!hypothesis.normalized_product_code?.trim()
  );
}

export function appliedSnapshotAbsenceRevision(
  timeline: TimelineItem[],
  productCode?: string
): number | undefined {
  if (!productCode) return undefined;
  const activity = latestProductActivity(timeline, (step) => {
    const catalog =
      step.tool === 'lookup_item_catalog'
        ? step.observation
        : step.tool === 'get_source_record'
          ? step.observation?.catalog_recheck
          : undefined;
    return step.status === 'completed' && catalog?.catalog_status === 'applied_snapshot';
  });
  if (!activity) return undefined;
  const supportedFinding = activity.hypotheses.find(
    (hypothesis) =>
      hypothesis.cause === 'Product code absent from applied Product snapshot' &&
      hypothesis.verdict.toLocaleLowerCase() === 'supported'
  );
  if (!supportedFinding) return undefined;
  const matchingLookup = activity.step_statuses?.find((step) => {
    const catalog =
      step.tool === 'lookup_item_catalog'
        ? step.observation
        : step.tool === 'get_source_record'
          ? step.observation?.catalog_recheck
          : undefined;
    return (
      step.status === 'completed' &&
      catalog?.catalog_status === 'applied_snapshot' &&
      catalog.items?.some(
        (item) =>
          item.item_code === productCode &&
          item.status === 'not_found_in_applied_snapshot' &&
          !!item.catalog_snapshot_id &&
          supportedFinding.cited_ids.includes(item.catalog_snapshot_id)
      )
    );
  });
  const catalog =
    matchingLookup?.tool === 'lookup_item_catalog'
      ? matchingLookup.observation
      : matchingLookup?.observation?.catalog_recheck;
  return catalog?.catalog_revision ?? undefined;
}

type ShopifyRevisionSnapshot = {
  amount?: string | number | null;
  currency?: string | null;
  financial_status?: string | null;
  cancelled_at?: string | null;
  cancel_reason?: string | null;
  lines?: Record<string, string | number | null>[];
  discounts?: Record<string, string | number | null>[];
  taxes?: Record<string, string | number | null>[];
  tenders?: Record<string, string | number | null>[];
};
type ShopifyOrderRevision = {
  transaction_id: string;
  business_date: string;
  currency: string;
  original: ShopifyRevisionSnapshot;
  revision: ShopifyRevisionSnapshot & { source_record_id: string; received_at: string };
};

function validationRouteFor(
  validation: Validation,
  caseType: string
): NonNullable<Validation['validation_route']> {
  if (/^(?:GL Variance|Missing GL Posting)$/i.test(caseType.trim())) {
    return 'finance_review';
  }
  return (
    validation.validation_route ??
    (caseType.startsWith('Rule breach:') ? 'configured_total' : 'unmapped')
  );
}

interface Collab {
  notes: { id: string; author: string; body: string; created_at: string }[];
}

const REGISTER_EVENT_CASE_GUIDANCE: Record<string, string> = {
  PAIDOUT_REASON_REQ: 'Correct the missing reason through the audited maker-checker workflow.',
  NOSALE_EXCESS:
    'Review the event count and recorded reason codes; a code alone does not establish intent.',
  EXCESSIVE_VOIDS:
    'Review the scoped post-void count against its applied rule and source events; the threshold is a review signal, not proof of intent.',
  PVOID_AFTER_EXPORT:
    'The sale was already exported. Reverse it in the receiving system and record the reference.',
  VOID_NO_ORIG:
    'Find the exact original sale by store, register, transaction number, and business date.',
};
const sevTone = (s: string) =>
  s === 'Critical' || s === 'High'
    ? 'badge-error'
    : s === 'Medium'
      ? 'badge-warning'
      : 'badge-secondary';
const outcomeTone = (s: string) =>
  /allow|pass|approv|within/i.test(s)
    ? 'badge-success'
    : /block|deny|reject|fail|breach/i.test(s)
      ? 'badge-error'
      : 'badge-warning';
const evidenceTone = (status: string) => {
  const normalized = status.trim().toLowerCase();
  if (['complete', 'completed', 'retrieved', 'available', 'ok', 'verified'].includes(normalized))
    return 'badge-success';
  if (
    ['unavailable', 'not available', 'partial', 'stale', 'failed', 'missing'].includes(normalized)
  )
    return 'badge-warning';
  return 'badge-secondary';
};
const pretty = (s: string) => genericAuditTerms(humanizeKey(s));
const isSourceSyncRecheckRecommendation = (recommendation: {
  action_class: string;
  disposition_type: string;
}) =>
  recommendation.action_class === 'Source Sync Recheck' ||
  recommendation.disposition_type === 'Awaiting Source Data' ||
  recommendation.action_class === 'Evidence Retrieval' ||
  recommendation.disposition_type === 'Request Evidence';
export function caseHeaderTitle(caseType: string, exceptionTypes: string[]) {
  const title = pretty(caseType);
  if (title !== 'Configured transaction rule') return title;
  const specificTitles = [...new Set(exceptionTypes.map(codeLabel))];
  return specificTitles.length === 1 ? specificTitles[0] : title;
}
const sourceContextFieldLabel = (field: string) =>
  field === 'item_code'
    ? 'Product code'
    : field === 'item_status'
      ? 'Product status'
      : field === 'item_status_effect'
        ? 'Product status effect'
        : pretty(field);
const evidenceTypeKey = (value: string) => genericAuditTerms(value).trim().toLocaleLowerCase();
export const exceptionFamilyLabel = (exceptionType: string, family: string) => {
  const normalizedFamily = family.trim().toLowerCase();
  if (
    (exceptionType === 'SKU_NOT_FOUND' && ['item', 'product', 'sku'].includes(normalizedFamily)) ||
    (normalizedFamily && codeLabel(exceptionType).toLowerCase().includes(normalizedFamily))
  )
    return '';
  return pretty(family);
};
export function citedEvidenceType(
  recordId: string,
  observations: { cited_ids: string[]; evidenceTypes: string[] }[],
  evidenceItems: EvidenceItem[],
  timeline: TimelineItem[] = []
) {
  const citedByProductLookup = timeline.some((event) => {
    const activity = event.specialist_activity;
    return (
      !!activity &&
      activity.kind !== 'routing_plan' &&
      activity.step_statuses?.some(
        (step) =>
          step.tool === 'lookup_item_catalog' &&
          step.observation?.items?.some(
            (item) =>
              item.catalog_reference_id === recordId || item.catalog_snapshot_id === recordId
          )
      )
    );
  });
  if (citedByProductLookup) return 'Product table lookup';
  return (
    evidenceItems.find((item) => item.source_record_ids?.includes(recordId))?.evidence_type ??
    observations.find((observation) => observation.cited_ids.includes(recordId))
      ?.evidenceTypes[0] ??
    null
  );
}
export function agentObservationEvidenceTypes(
  finding: { cited_ids: string[]; evidenceTypes: string[] },
  timeline: TimelineItem[]
) {
  const evidenceTypes = new Set(finding.evidenceTypes);
  const citedProductLookup = timeline.some((event) => {
    const activity = event.specialist_activity;
    return (
      !!activity &&
      activity.kind !== 'routing_plan' &&
      activity.step_statuses?.some(
        (step) =>
          step.tool === 'lookup_item_catalog' &&
          step.observation?.items?.some(
            (item) =>
              finding.cited_ids.includes(item.catalog_reference_id ?? '') ||
              finding.cited_ids.includes(item.catalog_snapshot_id ?? '')
          )
      )
    );
  });
  if (citedProductLookup) evidenceTypes.add('Product table lookup');
  return [...evidenceTypes];
}
export function groupAgentEvidenceObservations(
  evidence: EvidenceItem[]
): CaseEvidenceObservation[] {
  const grouped = new Map<string, CaseEvidenceObservation>();
  for (const item of evidence) {
    for (const finding of item.findings ?? []) {
      const identity = JSON.stringify([
        finding.cause.trim().replace(/\s+/g, ' ').toLocaleLowerCase(),
        finding.verdict,
      ]);
      const existing = grouped.get(identity);
      if (existing) {
        if (!existing.evidenceTypes.includes(item.evidence_type))
          existing.evidenceTypes.push(item.evidence_type);
        if (!existing.producers.includes(finding.producer))
          existing.producers.push(finding.producer);
        for (const citedId of finding.cited_ids) {
          if (!existing.cited_ids.includes(citedId)) existing.cited_ids.push(citedId);
        }
      } else {
        grouped.set(identity, {
          ...finding,
          evidenceTypes: [item.evidence_type],
          producers: [finding.producer],
        });
      }
    }
  }
  return [...grouped.values()];
}
export function conciseAgentObservation(observation: string): string {
  const sentences = observation
    .trim()
    .split(/(?<=[.!?])\s+/u)
    .filter(Boolean)
    .slice(0, 2);
  const summary = sentences.join(' ');
  if (summary.length <= 260) return summary;
  const clipped = summary.slice(0, 259);
  const lastSpace = clipped.lastIndexOf(' ');
  return `${(lastSpace > 0 ? clipped.slice(0, lastSpace) : clipped).trimEnd()}…`;
}
export function evidenceAgentLabel(producer: string): string {
  const value = producer.trim();
  if (value.toLowerCase() === 'item_master') return 'Product agent';
  const specialist = value.match(/^specialist[:_-](.+)$/i);
  if (specialist?.[1].toLowerCase() === 'payment_settlement') return 'Settlement agent';
  if (specialist) return `${humanizeKey(specialist[1])} specialist`;
  return genericAuditTerms(humanizeKey(value));
}
export function specialistDisplayName(specialist: string): string {
  return specialist.toLowerCase() === 'item_master'
    ? 'Product catalog specialist'
    : pretty(specialist);
}
export function conciseEvidenceRequirement(value: string): string | null {
  if (/\b[A-Z0-9]+(?:[-_][A-Z0-9]+)+\b/.test(value)) return value;
  const text = pretty(value);
  if (/transaction record.*(?:item not found|product not found|missing)/i.test(text))
    return 'Source transaction record';
  if (
    /(?:item code|sku|product code|barcode|reference).*(?:failed transaction|source transaction)/i.test(
      text
    )
  )
    return 'Product identifier from source';
  if (/(?:product table|catalog).*(?:confirm|record|data|snapshot)/i.test(text))
    return 'Product catalog record';
  if (text.length <= 72) return null;
  const sentence = text.split(/[.!?](?:\s|$)/, 1)[0].trim();
  return sentence.length <= 72 ? sentence : `${sentence.slice(0, 69).trimEnd()}…`;
}
export function evidenceSourceRecordSummary(evidenceType: string, sourceRecordId: string): string {
  if (
    /product|item/i.test(evidenceType) &&
    /(?:catalog[-_:]?snapshot|item-catalog)/i.test(sourceRecordId)
  )
    return 'Product catalog snapshot';
  return 'Source record; no transaction link.';
}
const apiError = (e: unknown, fallback: string) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? fallback;
const when = (iso: string) => formatDateTime(iso);

function currentSpecialistOpinions(timeline: TimelineItem[]) {
  const latestPlanSeq = timeline
    .filter((event) => event.specialist_activity?.kind === 'routing_plan')
    .reduce<number | null>((latest, event) => Math.max(latest ?? event.seq, event.seq), null);
  const currentRuns = [
    ...(latestPlanSeq === null
      ? timeline
      : timeline.filter(
          (event) =>
            event.seq > latestPlanSeq && event.specialist_activity?.kind === 'specialist_run'
        )),
  ].sort((left, right) => left.seq - right.seq);
  const opinions = new Map<string, Map<string, string>>();
  for (const event of currentRuns) {
    const activity = event.specialist_activity;
    if (activity?.kind !== 'specialist_run') continue;
    for (const hypothesis of activity.hypotheses) {
      const specialists = opinions.get(hypothesis.cause) ?? new Map<string, string>();
      specialists.set(activity.specialist, hypothesis.verdict.toLowerCase());
      opinions.set(hypothesis.cause, specialists);
    }
  }
  return opinions;
}

export function latestAgentRunHasNoResult(timeline: TimelineItem[]) {
  const latestRun = timeline
    .filter((event) =>
      ['agent_run', 'specialist_run'].includes(event.specialist_activity?.kind ?? '')
    )
    .sort((left, right) => right.seq - left.seq)[0];
  return (
    !!latestRun?.specialist_activity &&
    (latestRun.specialist_activity.kind === 'agent_run' ||
      latestRun.specialist_activity.kind === 'specialist_run') &&
    /no result|unavailable|failed|timed out/i.test(latestRun.specialist_activity.status) &&
    !latestRun.specialist_activity.failure_summary?.trim() &&
    !latestRun.specialist_activity.summary.trim() &&
    latestRun.specialist_activity.hypotheses.length === 0
  );
}

export function latestAgentRunFailureSummary(timeline: TimelineItem[]) {
  const latestRun = timeline
    .filter((event) =>
      ['agent_run', 'specialist_run'].includes(event.specialist_activity?.kind ?? '')
    )
    .sort((left, right) => right.seq - left.seq)[0];
  const activity = latestRun?.specialist_activity;
  return activity && (activity.kind === 'agent_run' || activity.kind === 'specialist_run')
    ? activity.failure_summary?.trim() || ''
    : '';
}

function latestEvidenceFallbackHasFindings(timeline: TimelineItem[], afterSeq = 0) {
  const latestFallback = timeline
    .filter(
      (event) => event.seq > afterSeq && event.specialist_activity?.kind === 'evidence_fallback'
    )
    .sort((left, right) => right.seq - left.seq)[0]?.specialist_activity;
  return latestFallback?.kind === 'evidence_fallback' && latestFallback.hypotheses.length > 0;
}

export function agentRunNoResultMessage(
  timeline: TimelineItem[],
  hasExistingFindings: boolean,
  sourceDataWaiting = false
) {
  const failureSummary = latestAgentRunFailureSummary(timeline);
  if (failureSummary) return failureSummary;
  const latestRun = timeline
    .filter((event) =>
      ['agent_run', 'specialist_run'].includes(event.specialist_activity?.kind ?? '')
    )
    .sort((left, right) => right.seq - left.seq)[0]?.specialist_activity;
  const latestRunSeq = timeline
    .filter((event) =>
      ['agent_run', 'specialist_run'].includes(event.specialist_activity?.kind ?? '')
    )
    .reduce((latest, event) => Math.max(latest, event.seq), 0);
  if (
    latestRun?.kind === 'specialist_run' &&
    /unavailable|failed|timed out/i.test(latestRun.status)
  ) {
    const specialist = specialistDisplayName(latestRun.specialist);
    if (hasExistingFindings || latestEvidenceFallbackHasFindings(timeline, latestRunSeq)) {
      return `Agent review unavailable. ${specialist} checks recorded findings; review them before deciding.`;
    }
    return sourceDataWaiting
      ? 'AI specialist unavailable. Required source data is missing, so the cause remains unconfirmed. Review source checks under Activity & notes.'
      : 'Agent review unavailable. Automated checks found no cause.';
  }
  if (latestEvidenceFallbackHasFindings(timeline, latestRunSeq)) {
    return 'The agent returned no conclusion. Evidence checks found cited records; review the findings below before deciding.';
  }
  if (hasExistingFindings) {
    return 'The latest agent run returned no result. Existing findings remain below; review their cited evidence before relying on them.';
  }
  return 'No finding returned. Keep the case under human review; rerun when new evidence arrives or a failed lookup is fixed.';
}

export function hasPriorInvestigation(timeline: TimelineItem[]) {
  return timeline.some(
    (event) =>
      event.specialist_activity?.kind === 'agent_run' ||
      event.specialist_activity?.kind === 'specialist_run'
  );
}

export function specialistDisagreements(timeline: TimelineItem[], resolvedCauses: string[] = []) {
  const opinions = currentSpecialistOpinions(timeline);
  const resolved = new Set(resolvedCauses.map((cause) => cause.trim().toLocaleLowerCase()));
  return [...opinions.entries()]
    .filter(([cause, specialists]) => {
      if (resolved.has(cause.trim().toLocaleLowerCase())) return false;
      const verdicts = new Set(specialists.values());
      return verdicts.has('supported') && verdicts.has('contradicted');
    })
    .map(([cause, specialists]) => ({ cause, specialists: [...specialists.entries()] }));
}

export function specialistInconclusiveFindings(timeline: TimelineItem[]) {
  return [...currentSpecialistOpinions(timeline).entries()]
    .filter(([, specialists]) => [...specialists.values()].includes('inconclusive'))
    .map(([cause, specialists]) => ({ cause, specialists: [...specialists.entries()] }));
}

function groupConsecutiveAgentSteps(
  steps: string[],
  outcomes?: { status: string; records_returned?: number | null; truncated?: boolean }[]
) {
  return steps.reduce<Array<{ step: string; count: number; firstIndex: number }>>(
    (groups, step, index) => {
      const last = groups.at(-1);
      const outcome = outcomes?.[index];
      const previousOutcome = outcomes?.[last?.firstIndex ?? -1];
      if (
        last?.step === step &&
        previousOutcome?.status === outcome?.status &&
        previousOutcome?.records_returned === outcome?.records_returned &&
        previousOutcome?.truncated === outcome?.truncated
      )
        last.count += 1;
      else groups.push({ step, count: 1, firstIndex: index });
      return groups;
    },
    []
  );
}

export function hasMissingAgentRecordCounts(
  outcomes: { status: string; records_returned?: number | null }[]
) {
  return outcomes.some(
    (outcome) =>
      outcome.status.toLowerCase() !== 'not_applicable' &&
      typeof outcome.records_returned !== 'number'
  );
}

export function sharedAgentLookupScope(outcomes: { status: string; input_summary?: string }[]) {
  const applicable = outcomes.filter(
    (outcome) => outcome.status.toLowerCase() !== 'not_applicable'
  );
  if (applicable.length === 0 || applicable.some((outcome) => !outcome.input_summary?.trim()))
    return null;
  const scopes = new Set(applicable.map((outcome) => outcome.input_summary!.trim()));
  if (scopes.size === 1) return [...scopes][0];
  const caseScope = 'Case store and business date';
  return [...scopes].every((scope) => scope.startsWith(caseScope)) ? caseScope : null;
}

export function agentLookupInputDetail(
  inputSummary: string | undefined,
  sharedScope: string | null
) {
  if (!inputSummary || !sharedScope || !inputSummary.startsWith(sharedScope)) return null;
  const detail = inputSummary.slice(sharedScope.length).replace(/^;\s*/, '').trim();
  return detail && !/^no additional filters$/i.test(detail) ? detail : null;
}

export function agentStepOutcome(outcome?: { status: string; records_returned?: number | null }): {
  label: string;
  variant: 'success' | 'warning' | 'error' | 'secondary';
} {
  if (!outcome) return { label: 'Not recorded', variant: 'secondary' };
  const status = outcome.status.toLowerCase();
  if (status === 'completed' && outcome.records_returned === 0)
    return { label: 'No records', variant: 'warning' };
  if (status === 'completed') return { label: 'Completed', variant: 'success' };
  if (status === 'failed') return { label: 'Failed', variant: 'error' };
  if (status === 'not_applicable') return { label: 'Not applicable', variant: 'warning' };
  return { label: pretty(outcome.status), variant: 'warning' };
}

export function agentStepLabel(step: string) {
  return step === 'lookup_ontology' ? 'Check audit rule definitions' : pretty(step);
}

export function agentRunSummary(
  summary: string | null | undefined,
  status: string,
  hypotheses: { cause: string; verdict: string }[] = [],
  failureSummary = ''
) {
  if (failureSummary.trim()) return failureSummary.trim();
  if (hypotheses.length > 0) {
    const supported = hypotheses.filter((item) => item.verdict === 'supported');
    const inconclusive = hypotheses.filter((item) => item.verdict === 'inconclusive');
    if (supported.length > 0) {
      const causes = supported.map((item) => pretty(item.cause)).join(', ');
      return `Evidence supports ${causes}. Review the cited records before deciding.`;
    }
    if (inconclusive.length === hypotheses.length) {
      return `No cause confirmed; ${inconclusive.length} candidate ${inconclusive.length === 1 ? 'cause remains' : 'causes remain'} inconclusive.`;
    }
    return `No cause confirmed. Review the ${hypotheses.length} candidate findings and source records below.`;
  }
  const text = humanizeCodesInText(summary || '').trim();
  if (text) {
    if (/^No model agent returned tool steps for this case\./i.test(text)) {
      return 'No cause was found. The system checked available records; a human still needs to review the recommendation.';
    }
    if (/^The model agent returned tool calls but no structured finding\./i.test(text)) {
      return 'The agent returned no conclusion. The system checked available records; a human still needs to review the recommendation.';
    }
    if (text.length <= 160) return text;
    const firstSentence = text.match(/^.*?[.!?](?:\s|$)/)?.[0]?.trim();
    if (firstSentence && firstSentence.length <= 160) return firstSentence;
    return `${text.slice(0, 157).trimEnd()}…`;
  }
  if (/no result|failed|unavailable/i.test(status))
    return 'Review the source records or rerun when new evidence is available.';
  return 'No summary returned. Review the findings and checks below.';
}

export function canApproveRecommendation(
  investigationStatus: string,
  conflicts: ReturnType<typeof specialistDisagreements>,
  openEvidenceConflictCount = 0,
  awaitingSourceData = false
) {
  return (
    investigationStatus === 'Ready for Decision' &&
    conflicts.length === 0 &&
    openEvidenceConflictCount === 0 &&
    !awaitingSourceData
  );
}

export function specialistFallback(status: string) {
  const normalized = status.toLowerCase();
  if (normalized.includes('no permitted evidence tools'))
    return 'No approved evidence source. Review manually.';
  if (normalized.includes('agent unavailable'))
    return 'Agent unavailable. Retry or continue with rule checks.';
  if (normalized.includes('no grounded result')) return 'No supported finding. Keep the case open.';
  if (normalized !== 'completed') return 'Review incomplete. Continue with the lead investigator.';
  return null;
}

export function specialistStatusLabel(status: string) {
  const normalized = status.toLowerCase();
  if (normalized.includes('no grounded result')) return 'No grounded finding';
  if (normalized.includes('no permitted evidence tools')) return 'No evidence tools';
  if (normalized.includes('agent unavailable')) return 'Unavailable';
  if (normalized === 'completed') return 'Completed';
  return 'Incomplete';
}

export function specialistPlanGuidance(selected: { status: string }[]) {
  return [...new Set(selected.map((item) => specialistFallback(item.status)))].filter(
    (guidance) => guidance !== null
  );
}

export function canReviewClearedRule(
  caseType: string,
  amountNeedsReview: boolean,
  status: string,
  exceptions: {
    exception_type: string;
    status?: string;
    exception_amount?: string;
    estimated_exposure?: string;
  }[]
) {
  return (
    isConfiguredRuleCleared(caseType, amountNeedsReview, exceptions) &&
    ['Open', 'In Review', 'Pending Validation'].includes(status)
  );
}

export function isConfiguredRuleCleared(
  caseType: string,
  amountNeedsReview: boolean,
  exceptions: {
    exception_type: string;
    status?: string;
    exception_amount?: string;
    estimated_exposure?: string;
  }[]
) {
  return (
    caseType.startsWith('Rule breach:') &&
    !amountNeedsReview &&
    exceptions.length > 0 &&
    exceptions.every(
      (item) =>
        item.exception_type === 'CONFIGURED_RULE_VARIANCE' &&
        item.status === 'Superseded' &&
        Number(item.exception_amount) === 0 &&
        Number(item.estimated_exposure) === 0
    )
  );
}

export function findingVariant(findingType: string): 'success' | 'warning' | 'secondary' {
  if (/supported/i.test(findingType)) return 'success';
  if (/gap|inconclusive|contradicted|unsupported/i.test(findingType)) return 'warning';
  return 'secondary';
}

export function isEvidenceCoverageSummary(conclusion: string): boolean {
  return /^.+ has \d+ linked evidence items covering .+\.$/i.test(conclusion.trim());
}

function recommendationWorkflowSteps(workflow: string) {
  return workflow
    .trim()
    .split(/(?<=[.!?])\s+(?=[A-Z0-9])/)
    .map((step) => step.trim())
    .filter(Boolean);
}

const findingConfidence = (value?: string | null) => {
  const confidence = value?.trim();
  return confidence && confidence.toLowerCase() !== 'not assessed' ? confidence : null;
};

function slaInfo(due: string | null) {
  if (!due) return { text: 'No SLA', tone: '' };
  const h = Math.round((new Date(due).getTime() - Date.now()) / 3600000);
  if (h < 0) return { text: `${-h}h overdue`, tone: 'bad' };
  return { text: h < 48 ? `${h}h left` : `${Math.round(h / 24)}d left`, tone: h < 8 ? 'warn' : '' };
}

export default function CaseDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const toast = useToast();
  const { me } = useMe();
  const agentMode = useAgentMode();
  const canUseSharedCaseOperations = ['admin', 'finance', 'it', 'analyst'].includes(me?.role ?? '');
  const canRunValidation = canUseSharedCaseOperations;
  const canRunInvestigation = canUseSharedCaseOperations;
  const canResolveEvidenceConflict = ['admin', 'analyst'].includes(me?.role ?? '');
  const canWaiveValidation = me?.role === 'finance';
  const canApproveDecision = me?.role === 'finance' || me?.role === 'admin';
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [demoComparison, setDemoComparison] = useState<{
    status: 'unavailable' | 'not_evaluated' | 'review' | 'no_disagreement_found';
    unsupported_claims: string[];
    missing_expected: string[];
    unassessed_expected: string[];
    verdict_mismatches: string[];
    state_mismatches: string[];
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retryLoad, setRetryLoad] = useState(0);
  const loadRequestId = useRef(0);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [validations, setValidations] = useState<Validation[]>([]);
  const [validationCandidates, setValidationCandidates] = useState<
    Record<string, ValidationCandidate[]>
  >({});
  const [validationCandidatePages, setValidationCandidatePages] = useState<
    Record<string, ValidationCandidatePage>
  >({});
  const [selectedValidationSources, setSelectedValidationSources] = useState<
    Record<string, string[]>
  >({});
  const [validationRationales, setValidationRationales] = useState<Record<string, string>>({});
  const [loadingValidationCandidates, setLoadingValidationCandidates] = useState<
    Record<string, boolean>
  >({});
  const [policies, setPolicies] = useState<PolicyEval[]>([]);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [evidenceHasMore, setEvidenceHasMore] = useState(false);
  const [loadingMoreEvidence, setLoadingMoreEvidence] = useState(false);
  const [evidenceConflicts, setEvidenceConflicts] = useState<EvidenceConflict[]>([]);
  const [conflictReasons, setConflictReasons] = useState<Record<string, string>>({});
  // The API returns every snapshot newest-first; show only the latest per requirement.
  const latestEvidence = evidence.filter(
    (e, i) =>
      evidence.findIndex(
        (x) => evidenceTypeKey(x.evidence_type) === evidenceTypeKey(e.evidence_type)
      ) === i
  );
  const activeEvidenceRequirementLabels = new Map(
    (detail?.required_evidence ?? []).map((requirement) => [
      evidenceTypeKey(requirement),
      /\b[A-Z0-9]+(?:[-_][A-Z0-9]+)+\b/.test(requirement)
        ? requirement
        : evidenceTypeKey(requirement),
    ])
  );
  const activeEvidenceRequirements = new Set(activeEvidenceRequirementLabels.keys());
  const evidenceGaps = activeEvidenceRequirements.size
    ? [...activeEvidenceRequirements].flatMap((evidenceType) => {
        const latest = latestEvidence.find(
          (item) => evidenceTypeKey(item.evidence_type) === evidenceType
        );
        if (latest?.status === 'Complete') return [];
        return [
          {
            evidence_type: activeEvidenceRequirementLabels.get(evidenceType) ?? evidenceType,
            status: latest?.status ?? 'Missing',
            reason: latest?.reason ?? null,
          },
        ];
      })
    : latestEvidence
        .filter((item) => item.status !== 'Complete')
        .map((item) => ({
          evidence_type: item.evidence_type,
          status: item.status,
          reason: item.reason ?? null,
        }));
  const incompleteEvidence = latestEvidence.filter(
    (item) =>
      ['Unavailable', 'Partial'].includes(item.status) &&
      (!activeEvidenceRequirements.size ||
        activeEvidenceRequirements.has(evidenceTypeKey(item.evidence_type)))
  );
  const evidenceObservations = groupAgentEvidenceObservations(latestEvidence);
  const evidenceDecisions = latestEvidence.flatMap((item) => item.source_details ?? []);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [sequenceGapSummary, setSequenceGapSummary] = useState<SequenceGapSummary | null>(null);
  const [sequenceGapStatusLoading, setSequenceGapStatusLoading] = useState(false);
  const [sequenceGapStatusFailed, setSequenceGapStatusFailed] = useState(false);
  const productCatalogChecks = latestProductCatalogChecks(timeline);
  const productSourceChecks = latestProductSourceChecks(timeline);
  const hasInvestigationHistory = hasPriorInvestigation(timeline);
  const agentRunHasNoResult = latestAgentRunHasNoResult(timeline);
  const [timelineHasMore, setTimelineHasMore] = useState(false);
  const [loadingMoreTimeline, setLoadingMoreTimeline] = useState(false);
  const [reconciliation, setReconciliation] = useState<ReconciliationDetail | null>(null);
  const [relatedCases, setRelatedCases] = useState<RelatedCasesResult | null>(null);
  const [relatedCasesLoading, setRelatedCasesLoading] = useState(false);
  const [loadingMoreRelatedCases, setLoadingMoreRelatedCases] = useState(false);
  const [relatedCasesError, setRelatedCasesError] = useState(false);
  const [actionNotice, setActionNotice] = useState('');
  const [decisionConfigurationUnavailable, setDecisionConfigurationUnavailable] = useState(false);
  const evidenceTransactionLink = (evidenceType: string | null, sourceRecordId: string) => {
    const sources = evidenceType
      ? latestEvidence.filter(
          (item) => evidenceTypeKey(item.evidence_type) === evidenceTypeKey(evidenceType)
        )
      : latestEvidence;
    const sourceDetail = sources
      .flatMap((source) => source.source_details ?? [])
      .find((detail) => detail.source_record_id === sourceRecordId);
    const record = reconciliation?.records.find(
      (item) =>
        item.source_record_key === sourceRecordId ||
        item.source_record_id === sourceRecordId ||
        item.transaction_id === sourceRecordId ||
        (!!sourceDetail?.transaction_id && item.transaction_id === sourceDetail.transaction_id)
    );
    const transactionId = record?.transaction_id ?? sourceDetail?.transaction_id;
    if (!transactionId) return null;
    const isReceiptSourceDetail = /receipt/i.test(evidenceType || '');
    const sourceSystem =
      record?.source_system || sourceDetail?.source_type || sources[0]?.source_system;
    const citationLabel = record
      ? [
          `${sourceLabel(sourceSystem || '')} ${pretty(record.transaction_type)}${record.payment_reference ? ` ${record.payment_reference}` : ''}`,
          `${record.currency} ${caseMoney(record.amount, record.currency)}`,
          record.business_date,
        ].join(' · ')
      : `${sourceLabel(sourceSystem || '')} · Transaction ${transactionId}`;
    return {
      transactionId,
      displayId:
        isReceiptSourceDetail && sourceDetail
          ? sourceRecordId
          : record?.source_record_id || sourceRecordId,
      citationLabel,
      summary: record
        ? `${sourceLabel(record.source_system)} · ${record.transaction_type} · ${caseMoney(record.amount, record.currency)} · ${record.business_date}`
        : `${sourceLabel(sourceDetail?.source_type || sources[0]?.source_system || '')} · Transaction ${transactionId}`,
    };
  };
  const evidenceCitationRows = (finding: CaseEvidenceObservation) => {
    const seenDisplayIds = new Set<string>();
    return finding.cited_ids.flatMap((recordId) => {
      const transactionLink = finding.evidenceTypes
        .map((evidenceType) => evidenceTransactionLink(evidenceType, recordId))
        .find(Boolean);
      const displayId = transactionLink?.displayId ?? recordId;
      if (seenDisplayIds.has(displayId)) return [];
      seenDisplayIds.add(displayId);
      return [{ recordId, transactionLink, displayId }];
    });
  };
  const [possibleDuplicatePairs, setPossibleDuplicatePairs] = useState<
    { transaction_ids: string[]; labels: string[] }[]
  >([]);
  const [selectedDistinctPair, setSelectedDistinctPair] = useState('');
  const [distinctConfirmation, setDistinctConfirmation] = useState('');
  const [distinctRationale, setDistinctRationale] = useState('');
  const [shopifyRevisions, setShopifyRevisions] = useState<ShopifyOrderRevision[]>([]);
  const [shopifyRevisionsLoaded, setShopifyRevisionsLoaded] = useState(false);
  const [manualMatches, setManualMatches] = useState<ManualMatch[]>([]);
  const [loadingMoreRecords, setLoadingMoreRecords] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState<Record<CaseHistorySection, boolean>>({
    exceptions: false,
    findings: false,
    recommendations: false,
    decisions: false,
  });
  const [collab, setCollab] = useState<Collab>({ notes: [] });
  const [tab, setTab] = useState<Tab>('overview');
  const [busy, setBusy] = useState(false);
  const [rationale, setRationale] = useState('');
  const [rationaleError, setRationaleError] = useState(false);
  const [note, setNote] = useState('');
  const [matchIds, setMatchIds] = useState<string[]>([]);
  const [matchRationale, setMatchRationale] = useState('');
  const [amountReview, setAmountReview] = useState<
    Record<string, { amount: string; exposure: string }>
  >({});
  const [amountReviewReason, setAmountReviewReason] = useState('');
  const [clearedRuleRationale, setClearedRuleRationale] = useState('');
  const [exceptionOverrideReasons, setExceptionOverrideReasons] = useState<Record<string, string>>(
    {}
  );
  const [exceptionOverrideRejections, setExceptionOverrideRejections] = useState<
    Record<string, string>
  >({});

  const loadSequenceGapStatus = useCallback(
    async (storeId: string, businessDate: string, requestId: number) => {
      setSequenceGapSummary(null);
      setSequenceGapStatusFailed(false);
      setSequenceGapStatusLoading(true);
      try {
        const { data } = await api.get<{ summary: SequenceGapSummary }>(
          `/api/store-days/${encodeURIComponent(storeId)}/${businessDate}/sequence-gaps`,
          { params: { page_size: 1 } }
        );
        if (requestId !== loadRequestId.current) return;
        const summaryValues = data.summary && Object.values(data.summary);
        if (
          !data.summary ||
          summaryValues?.length !== 7 ||
          summaryValues.some((value) => !Number.isSafeInteger(value) || value < 0)
        ) {
          throw new Error('Current sequence summary was incomplete');
        }
        setSequenceGapSummary(data.summary);
      } catch {
        if (requestId === loadRequestId.current) setSequenceGapStatusFailed(true);
      } finally {
        if (requestId === loadRequestId.current) setSequenceGapStatusLoading(false);
      }
    },
    []
  );

  const load = useCallback(async () => {
    const requestId = ++loadRequestId.current;
    const isCurrent = () => requestId === loadRequestId.current;
    setError(null);
    setSequenceGapSummary(null);
    setSequenceGapStatusFailed(false);
    setSequenceGapStatusLoading(false);
    setLoadingMoreEvidence(false);
    setLoadingMoreRecords(false);
    setLoadingMoreTimeline(false);
    setLoadingHistory({
      exceptions: false,
      findings: false,
      recommendations: false,
      decisions: false,
    });
    setLoadingValidationCandidates({});
    try {
      const [d, w, v, p, e, ec, t, c, r] = await Promise.all([
        api.get(`/api/cases/${id}`),
        api.get(`/api/workflows?case_id=${id}`),
        api.get(`/api/validations?case_id=${id}`),
        api.get(`/api/policy-evaluations?case_id=${id}`),
        api.get(`/api/cases/${id}/evidence`),
        api.get(`/api/cases/${id}/evidence-conflicts`).catch(() => ({ data: [] })),
        api.get(`/api/cases/${id}/timeline`),
        api.get(`/api/cases/${id}/collaboration`),
        api.get(`/api/cases/${id}/reconciliation`),
      ]);
      if (!isCurrent()) return;
      setDetail(d.data);
      if (d.data.case.case_type === 'Missing Transaction Number') {
        void loadSequenceGapStatus(d.data.case.store_id, d.data.case.business_date, requestId);
      }
      if (d.data.case.case_number.startsWith('DEMO-SC-')) {
        try {
          const comparison = await api.get(`/api/demo-scenarios/${id}/comparison`);
          if (isCurrent()) setDemoComparison(comparison.data);
        } catch {
          if (isCurrent())
            setDemoComparison({
              status: 'unavailable',
              unsupported_claims: [],
              missing_expected: [],
              unassessed_expected: [],
              verdict_mismatches: [],
              state_mismatches: [],
            });
        }
      } else {
        setDemoComparison(null);
      }
      setWorkflows(w.data);
      setValidations(v.data);
      const candidatePages = canRunValidation
        ? await Promise.all(
            v.data
              .filter(
                (validation: Validation) =>
                  validation.status !== 'Complete' &&
                  validationRouteFor(validation, d.data.case.case_type) === 'generic'
              )
              .map(async (validation: Validation) => {
                try {
                  const response = await api.get<ValidationCandidatePage>(
                    `/api/validations/${validation.id}/candidates`
                  );
                  return [validation.id, response.data] as const;
                } catch {
                  return [
                    validation.id,
                    { items: [], has_more: false, next_cursor: null },
                  ] as const;
                }
              })
          )
        : [];
      if (!isCurrent()) return;
      setValidationCandidatePages(Object.fromEntries(candidatePages));
      setValidationCandidates(
        Object.fromEntries(candidatePages.map(([validationId, page]) => [validationId, page.items]))
      );
      setPolicies(p.data);
      setEvidence(e.data);
      setEvidenceHasMore(e.headers?.['x-has-more'] === 'true');
      setEvidenceConflicts(ec.data);
      setTimeline(t.data);
      setTimelineHasMore(t.headers?.['x-has-more'] === 'true');
      setCollab(c.data);
      setReconciliation(r.data);
      if (
        d.data.exceptions.some(
          (item: NimbusException) => item.exception_type === 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER'
        )
      ) {
        try {
          const response = await api.get(`/api/cases/${id}/shopify-duplicates/candidates`);
          if (!isCurrent()) return;
          const pairs = response.data.pairs ?? [];
          setPossibleDuplicatePairs(pairs);
          setSelectedDistinctPair((current) => current || (pairs.length ? '0' : ''));
        } catch {
          if (isCurrent()) setPossibleDuplicatePairs([]);
        }
      } else {
        setPossibleDuplicatePairs([]);
      }
      if (
        d.data.exceptions.some(
          (item: NimbusException) => item.exception_type === 'SHOPIFY_ORDER_REVISION_REVIEW'
        )
      ) {
        setShopifyRevisionsLoaded(false);
        try {
          const response = await api.get<{ revisions: ShopifyOrderRevision[] }>(
            `/api/cases/${id}/shopify-revisions`
          );
          if (isCurrent()) setShopifyRevisions(response.data.revisions ?? []);
        } catch {
          if (isCurrent()) setShopifyRevisions([]);
        } finally {
          if (isCurrent()) setShopifyRevisionsLoaded(true);
        }
      } else {
        setShopifyRevisions([]);
        setShopifyRevisionsLoaded(true);
      }
      if (canUseSharedCaseOperations) {
        const matches = await api.get<ManualMatch[]>('/api/reconciliation/matches?status=Proposed');
        if (!isCurrent()) return;
        const recordIds = new Set(
          r.data.records.map((record: { transaction_id: string }) => record.transaction_id)
        );
        setManualMatches(
          matches.data.filter((match) =>
            match.transaction_ids.some((transactionId) => recordIds.has(transactionId))
          )
        );
      } else {
        if (!isCurrent()) return;
        setManualMatches([]);
      }
      if (isCurrent()) setError(null);
    } catch (cause: unknown) {
      if (!isCurrent()) return;
      const status = (cause as { response?: { status?: number } })?.response?.status;
      setError(
        status === 404
          ? 'Case not found'
          : status === 403
            ? 'You do not have access to this case.'
            : 'Could not load this case. Check your connection and retry.'
      );
    }
  }, [id, loadSequenceGapStatus, me?.role, retryLoad]);
  useEffect(() => {
    load();
    return () => {
      loadRequestId.current += 1;
    };
  }, [load]);

  useEffect(() => {
    if (tab !== 'records') return;
    let current = true;
    setRelatedCases(null);
    setRelatedCasesLoading(true);
    setLoadingMoreRelatedCases(false);
    setRelatedCasesError(false);
    void api
      .get<RelatedCasesResult>(`/api/cases/${id}/related`)
      .then(({ data }) => {
        if (current) {
          setRelatedCases(data);
          setRelatedCasesLoading(false);
        }
      })
      .catch(() => {
        if (current) {
          setRelatedCases(null);
          setRelatedCasesLoading(false);
          setRelatedCasesError(true);
        }
      });
    return () => {
      current = false;
    };
  }, [id, tab]);
  const retryRelatedCases = () => {
    setRelatedCases(null);
    setRelatedCasesLoading(true);
    setLoadingMoreRelatedCases(false);
    setRelatedCasesError(false);
    void api
      .get<RelatedCasesResult>(`/api/cases/${id}/related`)
      .then(({ data }) => {
        setRelatedCases(data);
        setRelatedCasesLoading(false);
      })
      .catch(() => {
        setRelatedCases(null);
        setRelatedCasesLoading(false);
        setRelatedCasesError(true);
      });
  };
  const loadMoreRelatedCases = async () => {
    if (!relatedCases?.next_cursor || loadingMoreRelatedCases) return;
    const requestId = loadRequestId.current;
    setLoadingMoreRelatedCases(true);
    const cursor = new URLSearchParams({
      cursor_case_number: relatedCases.next_cursor.case_number,
      cursor_case_id: relatedCases.next_cursor.case_id,
    });
    try {
      const { data } = await api.get<RelatedCasesResult>(
        `/api/cases/${id}/related?${cursor.toString()}`
      );
      if (requestId !== loadRequestId.current) return;
      setRelatedCases(
        (current) =>
          current && {
            ...data,
            items: [
              ...current.items,
              ...data.items.filter(
                (item) => !current.items.some((existing) => existing.case_id === item.case_id)
              ),
            ],
          }
      );
    } catch (error) {
      if (requestId === loadRequestId.current)
        toast(apiError(error, 'Unable to load more related cases.'), 'error');
    } finally {
      if (requestId === loadRequestId.current) setLoadingMoreRelatedCases(false);
    }
  };
  const loadMoreEvidence = async () => {
    if (!evidenceHasMore || loadingMoreEvidence) return;
    const requestId = loadRequestId.current;
    setLoadingMoreEvidence(true);
    try {
      const response = await api.get<EvidenceItem[]>(`/api/cases/${id}/evidence`, {
        params: { skip: evidence.length, limit: 100 },
      });
      if (requestId !== loadRequestId.current) return;
      setEvidence((current) => [...current, ...response.data]);
      setEvidenceHasMore(response.headers?.['x-has-more'] === 'true');
    } catch (error) {
      if (requestId === loadRequestId.current)
        toast(apiError(error, 'Unable to load more evidence.'), 'error');
    } finally {
      if (requestId === loadRequestId.current) setLoadingMoreEvidence(false);
    }
  };
  const loadMoreRecords = async () => {
    if (!reconciliation?.next_cursor || loadingMoreRecords) return;
    const requestId = loadRequestId.current;
    setLoadingMoreRecords(true);
    try {
      const { event_timestamp, transaction_id } = reconciliation.next_cursor;
      const params = new URLSearchParams({
        cursor_timestamp: event_timestamp,
        cursor_id: transaction_id,
      });
      const response = await api.get(`/api/cases/${id}/reconciliation?${params}`);
      if (requestId !== loadRequestId.current) return;
      setReconciliation(
        (current) =>
          current && {
            ...response.data,
            records: [...current.records, ...response.data.records],
            sources: [...new Set([...current.sources, ...response.data.sources])],
          }
      );
    } catch (e) {
      if (requestId === loadRequestId.current)
        toast(apiError(e, 'Unable to load more source records.'), 'error');
    } finally {
      if (requestId === loadRequestId.current) setLoadingMoreRecords(false);
    }
  };
  const loadMoreTimeline = async () => {
    const beforeSeq = timeline[timeline.length - 1]?.seq;
    if (!timelineHasMore || loadingMoreTimeline || beforeSeq == null) return;
    const requestId = loadRequestId.current;
    setLoadingMoreTimeline(true);
    try {
      const response = await api.get<TimelineItem[]>(
        `/api/cases/${id}/timeline?before_seq=${beforeSeq}&limit=100`
      );
      if (requestId !== loadRequestId.current) return;
      setTimeline((current) => [...current, ...response.data]);
      setTimelineHasMore(response.headers['x-has-more'] === 'true');
    } catch (e) {
      if (requestId === loadRequestId.current)
        toast(apiError(e, 'Unable to load older case activity.'), 'error');
    } finally {
      if (requestId === loadRequestId.current) setLoadingMoreTimeline(false);
    }
  };
  const loadMoreHistory = async (section: CaseHistorySection) => {
    if (!detail || loadingHistory[section] || !detail.truncated[section]) return;
    const requestId = loadRequestId.current;
    setLoadingHistory((current) => ({ ...current, [section]: true }));
    try {
      const response = await api.get(`/api/cases/${id}/history/${section}`, {
        params: { cursor_id: detail.next_cursor[section], limit: 200 },
      });
      if (requestId !== loadRequestId.current) return;
      setDetail((current) => {
        if (!current) return current;
        const additions = response.data.items;
        const truncated = { ...current.truncated, [section]: response.data.has_more };
        const next_cursor = { ...current.next_cursor, [section]: response.data.next_cursor };
        if (section === 'exceptions')
          return {
            ...current,
            exceptions: [...current.exceptions, ...additions],
            truncated,
            next_cursor,
          };
        if (section === 'findings')
          return {
            ...current,
            findings: [...current.findings, ...additions],
            truncated,
            next_cursor,
          };
        if (section === 'recommendations')
          return {
            ...current,
            recommendations: [...current.recommendations, ...additions],
            truncated,
            next_cursor,
          };
        return {
          ...current,
          decisions: [...current.decisions, ...additions],
          truncated,
          next_cursor,
        };
      });
    } catch (e) {
      if (requestId === loadRequestId.current)
        toast(apiError(e, `Unable to load older ${section}.`), 'error');
    } finally {
      if (requestId === loadRequestId.current)
        setLoadingHistory((current) => ({ ...current, [section]: false }));
    }
  };
  useEffect(() => {
    const h = window.location.hash.slice(1) as Tab;
    if (h === 'records' || h === 'activity') setTab(h);
  }, []);
  const pickTab = (t: Tab) => {
    setTab(t);
    history.replaceState(null, '', `#${t}`);
  };
  // One place for every mutation: busy lock, inline success, error toast, refresh.
  const act = async (
    fn: () => Promise<unknown>,
    success: string,
    onError?: (error: unknown) => boolean
  ): Promise<boolean> => {
    setBusy(true);
    setActionNotice('');
    try {
      await fn();
      setActionNotice(success);
      await load();
      return true;
    } catch (e) {
      if (!onError?.(e)) toast(apiError(e, 'That did not work.'), 'error');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const decide = async (recId: string, decision: 'Approved') => {
    if (!rationale.trim()) {
      setRationaleError(true);
      document.getElementById('decision-rationale')?.focus();
      return;
    }
    setDecisionConfigurationUnavailable(false);
    const ok = await act(
      () =>
        api.post('/api/decisions', {
          case_id: id,
          recommendation_id: recId,
          decision_type: 'Finance',
          decision,
          rationale,
        }),
      'Recommendation approved.',
      (error) => {
        if (!/Sales Audit configuration is unavailable/i.test(apiError(error, ''))) return false;
        setDecisionConfigurationUnavailable(true);
        return true;
      }
    );
    if (ok) setRationale('');
  };
  const confirmDistinctOrders = async () => {
    const pair = possibleDuplicatePairs[Number(selectedDistinctPair)];
    if (!pair || !distinctConfirmation.trim() || distinctRationale.trim().length < 10) {
      toast(
        'Select both orders and provide the customer confirmation reference and rationale.',
        'error'
      );
      return;
    }
    const ok = await act(
      () =>
        api.post(`/api/cases/${id}/shopify-duplicates/confirm-distinct`, {
          transaction_ids: pair.transaction_ids,
          confirmation_reference: distinctConfirmation.trim(),
          rationale: distinctRationale.trim(),
        }),
      'Customer-confirmed distinct orders recorded.'
    );
    if (ok) {
      setDistinctConfirmation('');
      setDistinctRationale('');
      setSelectedDistinctPair('');
    }
  };
  const [reopenReason, setReopenReason] = useState('');
  const reopen = async () => {
    const ok = await act(
      () => api.post(`/api/cases/${id}/reopen`, { reason: reopenReason }),
      'Agent resolution reversed. The case is open again.'
    );
    if (ok) setReopenReason('');
  };
  const investigate = () =>
    act(() => api.post(`/api/cases/${id}/investigate`), 'Investigation run recorded.');
  const resolveEvidenceConflict = (conflictId: string, side: 'left' | 'right') => {
    const rationale = conflictReasons[conflictId]?.trim() ?? '';
    if (rationale.length < 10) {
      toast('Explain why this finding is selected (at least 10 characters).', 'error');
      return;
    }
    void act(
      () =>
        api.post(`/api/cases/${id}/evidence-conflicts/${conflictId}/resolve`, {
          side,
          rationale,
        }),
      'Evidence conflict resolved.'
    );
  };
  const reportActionCompletion = (wfId: string) =>
    act(
      () => api.post(`/api/workflows/${wfId}/report-completion`),
      'Action completion reported; awaiting validation.'
    );
  const validate = (vId: string) => {
    const sourceRecordIds = selectedValidationSources[vId] ?? [];
    const rationale = validationRationales[vId]?.trim() ?? '';
    if (!sourceRecordIds.length || rationale.length < 10) {
      toast(
        'Select fresh source records and provide a verification rationale of at least 10 characters.',
        'error'
      );
      return;
    }
    return act(
      () =>
        api.post(`/api/validations/${vId}/run`, { source_record_ids: sourceRecordIds, rationale }),
      'Validation evidence recorded.'
    );
  };

  const waiveValidation = (vId: string) => {
    const rationale = validationRationales[vId]?.trim() ?? '';
    if (rationale.length < 10) {
      toast('Explain why validation is being waived (at least 10 characters).', 'error');
      return;
    }
    if (
      !window.confirm(
        'Close this case without fresh source evidence? The override and your reason are audited.'
      )
    )
      return;
    return act(
      () => api.post(`/api/validations/${vId}/waive`, { rationale }),
      'Validation waived and recorded.'
    );
  };

  const loadMoreValidationCandidates = async (validationId: string) => {
    const cursor = validationCandidatePages[validationId]?.next_cursor;
    if (!cursor || loadingValidationCandidates[validationId]) return;
    const requestId = loadRequestId.current;
    setLoadingValidationCandidates((current) => ({ ...current, [validationId]: true }));
    try {
      const params = new URLSearchParams({
        cursor_received_at: cursor.received_at,
        cursor_id: cursor.source_record_id,
      });
      const response = await api.get<ValidationCandidatePage>(
        `/api/validations/${validationId}/candidates?${params}`
      );
      if (requestId !== loadRequestId.current) return;
      setValidationCandidates((current) => ({
        ...current,
        [validationId]: [...(current[validationId] ?? []), ...response.data.items],
      }));
      setValidationCandidatePages((current) => ({ ...current, [validationId]: response.data }));
    } catch (e) {
      if (requestId === loadRequestId.current)
        toast(apiError(e, 'Unable to load more validation records.'), 'error');
    } finally {
      if (requestId === loadRequestId.current)
        setLoadingValidationCandidates((current) => ({ ...current, [validationId]: false }));
    }
  };
  const addNote = async () => {
    if (
      note.trim() &&
      (await act(() => api.post(`/api/cases/${id}/notes`, { body: note }), 'Note added.'))
    )
      setNote('');
  };
  const proposeMatch = async () => {
    if (matchIds.length < 2 || !matchRationale.trim()) {
      toast('Select at least two records and give a rationale.', 'error');
      return;
    }
    if (
      await act(
        () =>
          api.post('/api/reconciliation/matches', {
            transaction_ids: matchIds,
            rationale: matchRationale,
          }),
        'Manual match proposed.'
      )
    ) {
      setMatchIds([]);
      setMatchRationale('');
    }
  };
  const reviewMatch = async (matchId: string, decision: 'approve' | 'reject') => {
    await act(
      () => api.post(`/api/reconciliation/matches/${matchId}/${decision}`),
      decision === 'approve' ? 'Manual match approved.' : 'Manual match rejected.'
    );
  };

  if (error)
    return (
      <div className="empty-state">
        <b>{error}</b>
        {error.startsWith('Could not load') && (
          <Button variant="secondary" onClick={() => setRetryLoad((value) => value + 1)}>
            Retry
          </Button>
        )}
        <Link href="/cases">Back to cases</Link>
      </div>
    );
  if (detail && detail.case.id !== id) return <SkeletonRows rows={8} label="Loading case" />;
  if (!detail) return <SkeletonRows rows={8} label="Loading case" />;

  const { case: c, exceptions, findings, recommendations, decisions } = detail;
  const currentExceptionTypes = new Set(exceptions.map((item) => item.exception_type));
  const canProposeManualMatch =
    currentExceptionTypes.has('UNMATCHED_SALE') || currentExceptionTypes.has('ORPHAN_PAYMENT');
  const hasTenderAndPaymentPair =
    relatedCases?.items.some((item) => {
      const relatedTypes = new Set(item.exception_types);
      return (
        (currentExceptionTypes.has('TENDER_MISSING') && relatedTypes.has('UNMATCHED_SALE')) ||
        (currentExceptionTypes.has('UNMATCHED_SALE') && relatedTypes.has('TENDER_MISSING'))
      );
    }) ?? false;
  const isUnknownProductCase = exceptions.some((item) => item.exception_type === 'SKU_NOT_FOUND');
  const hasIdentityReferenceCase = exceptions.some((item) =>
    ['STORE_NOT_FOUND', 'REGISTER_NOT_FOUND', 'CASHIER_NOT_FOUND'].includes(item.exception_type)
  );
  const latestPosStatusFinding = timeline
    .flatMap((event) => {
      const activity = event.specialist_activity;
      if (!activity || activity.kind === 'routing_plan') return [];
      return activity.hypotheses
        .filter((hypothesis) =>
          [
            'POS status or source mapping suppressed the Product code',
            'POS status effect conflicts with normalized Product detail',
          ].includes(hypothesis.cause)
        )
        .map((hypothesis) => ({ ...hypothesis, created_at: event.created_at }));
    })
    .sort((left, right) => right.created_at.localeCompare(left.created_at))[0];
  const posSuppressionSupported =
    latestPosStatusFinding?.cause === 'POS status or source mapping suppressed the Product code' &&
    latestPosStatusFinding.verdict.toLocaleLowerCase() === 'supported';
  const posSuppressionConflict =
    latestPosStatusFinding?.cause === 'POS status effect conflicts with normalized Product detail';
  const productCodeState = reportedProductCodeState(reconciliation);
  const reportedProductCode = singleReportedProductCode(reconciliation);
  const currentProductCheck = productCatalogChecks.find(
    (check) =>
      check.itemCode?.trim().toLocaleUpperCase() === reportedProductCode?.trim().toLocaleUpperCase()
  );
  const mismatchedPosProduct = productSourceChecks.find((check) => {
    if (!check.productCode || !check.sourceRecordId) return false;
    return (
      reconciliation?.records.some(
        (record) =>
          (record.source_record_key === check.sourceRecordId ||
            record.source_record_id === check.sourceRecordId) &&
          record.lines?.some(
            (line) =>
              !!line.item_code?.trim() &&
              line.item_code.trim().toLocaleUpperCase() !==
                check.productCode?.trim().toLocaleUpperCase()
          )
      ) ?? false
    );
  });
  const agentProductCodeMismatch = latestAgentProductCodeMismatch(timeline);
  const appliedSnapshotRevision = appliedSnapshotAbsenceRevision(timeline, reportedProductCode);
  const posCodeSuppressionConfirmed = posSuppressionSupported && productCodeState === 'blank';
  const posCodeSuppressionConflict =
    posSuppressionConflict || (posSuppressionSupported && productCodeState === 'present');
  const posCodeSuppressionIncomplete = posSuppressionSupported && productCodeState === 'incomplete';
  const linkedSellingSourceRecords = (reconciliation?.records ?? []).filter(
    (record) =>
      ['POS', 'OMS', 'SHOPIFY'].includes(record.source_system.toLocaleUpperCase()) &&
      record.source_record_id
  );
  const linkedSourceCodesChecked =
    !!reconciliation &&
    !reconciliation.has_more &&
    linkedSellingSourceRecords.length > 0 &&
    linkedSellingSourceRecords.every((record) =>
      productSourceChecks.some(
        (check) =>
          ['POS', 'OMS', 'SHOPIFY'].includes(check.sourceSystem?.toLocaleUpperCase() ?? '') &&
          !!check.productCode?.trim() &&
          !check.truncated &&
          (record.source_record_key === check.sourceRecordId ||
            record.source_record_id === check.sourceRecordId)
      )
    );
  const posSourceCodeUnverified =
    timeline.some((event) => event.specialist_activity?.kind === 'evidence_fallback') &&
    productCodeState === 'present' &&
    !posCodeSuppressionConfirmed &&
    !mismatchedPosProduct &&
    !agentProductCodeMismatch &&
    !linkedSourceCodesChecked;
  const openConflictCauses = new Set(
    evidenceConflicts
      .filter((conflict) => conflict.status === 'Open')
      .map((conflict) => conflict.cause.trim().toLocaleLowerCase())
  );
  const openEvidenceConflictCount = evidenceConflicts.filter(
    (conflict) => conflict.status === 'Open'
  ).length;
  const resolvedConflictCauses = evidenceConflicts
    .filter(
      (conflict) =>
        conflict.status === 'Resolved' &&
        !openConflictCauses.has(conflict.cause.trim().toLocaleLowerCase())
    )
    .map((conflict) => conflict.cause);
  const specialistConflicts = specialistDisagreements(timeline, resolvedConflictCauses);
  const specialistInconclusive = specialistInconclusiveFindings(timeline);
  const historyTruncated = Object.values(detail.truncated).some(Boolean);
  const closed = c.status === 'Closed';
  const correctedDetailRecheck = closed
    ? latestEvidence.find((item) => item.evidence_type === 'Corrected detail recheck')
        ?.recheck_summary
    : null;
  const productCorrectionRechecked =
    correctedDetailRecheck?.all_linked_transactions_passed === true &&
    correctedDetailRecheck.error_code === 'SKU_NOT_FOUND';
  const tenderCorrectionRechecked =
    correctedDetailRecheck?.all_linked_transactions_passed === true &&
    ['TENDER_MISSING', 'TENDER_NOT_FOUND', 'TENDER_REF_REQ', 'TENDER_OVER_LIMIT'].includes(
      correctedDetailRecheck.error_code || ''
    );
  const registerEventExceptionTypes = [
    ...new Set(
      exceptions
        .map((item) => item.exception_type)
        .filter((type) => type in REGISTER_EVENT_CASE_GUIDANCE)
    ),
  ];
  const sla = slaInfo(c.sla_due_at);
  const configuredRuleCleared = isConfiguredRuleCleared(
    c.case_type,
    c.amount_needs_review,
    exceptions
  );
  const financePostingCase = isFinancePostingReference(
    c.case_type,
    exceptions.map((item) => item.exception_type)
  );
  const canInvestigate =
    canRunInvestigation &&
    !['Resolving', 'Pending Validation', 'Closed'].includes(c.status) &&
    !c.amount_needs_review &&
    !configuredRuleCleared &&
    !financePostingCase &&
    exceptions.length > 0;
  const proposed = recommendations.filter((r) => r.status === 'Proposed' && !configuredRuleCleared);
  const sourceDataWaiting = proposed.some(isSourceSyncRecheckRecommendation);
  const investigationWaitsForNextEvent =
    sourceDataWaiting ||
    (proposed.length === 0 &&
      ['Awaiting Evidence', 'Conflict', 'Escalation Required', 'In Progress'].includes(
        c.investigation_status
      ));
  const investigationActionInNextStep =
    canInvestigate && proposed.length === 0 && !investigationWaitsForNextEvent;
  const earlier = recommendations.filter((r) => r.status !== 'Proposed');
  const recommendationFindings = (recommendation: CaseDetail['recommendations'][number]) =>
    findings.filter(
      (finding) =>
        !recommendation.investigation_id ||
        !finding.investigation_id ||
        finding.investigation_id === recommendation.investigation_id
    );
  const findingRecommendationOwners = new Map<string, string>();
  for (const recommendation of proposed) {
    for (const finding of recommendationFindings(recommendation)) {
      if (!findingRecommendationOwners.has(finding.id)) {
        findingRecommendationOwners.set(finding.id, recommendation.id);
      }
    }
  }
  const findingsShownWithRecommendations = new Set(findingRecommendationOwners.keys());
  const additionalFindings = findings.filter(
    (finding) => !findingsShownWithRecommendations.has(finding.id)
  );
  const groupedAdditionalFindings = groupRepeatedFindings(additionalFindings);
  const needsReview = recommendations.filter((r) => r.status === 'Needs Review');
  const pendingWf = workflows.filter((w) => w.state === 'Pending');
  const openVal = validations.filter((v) => v.status !== 'Complete');
  const recordsAndEvidenceCount =
    reconciliation && !reconciliation.has_more && !evidenceHasMore
      ? reconciliation.records.length + latestEvidence.length
      : undefined;
  const overviewExceptionCount = detail.truncated.exceptions ? undefined : exceptions.length;
  const visibleTimeline = timeline.filter(isVisibleCaseTimelineEvent);
  const agentRunLabels = new Map<string, string>();
  for (const event of [...timeline].sort((left, right) => left.seq - right.seq)) {
    if (event.agent_run_id && !agentRunLabels.has(event.agent_run_id)) {
      agentRunLabels.set(event.agent_run_id, `Investigation run ${agentRunLabels.size + 1}`);
    }
  }
  const activityEventCount = timelineHasMore ? undefined : visibleTimeline.length;
  const reviewFocus = caseReviewFocus(
    c.case_type,
    exceptions.map((item) => item.exception_type)
  );
  const reviewFocusItems = caseReviewFocuses(
    c.case_type,
    exceptions.map((item) => item.exception_type)
  ).map((item) => ({ ...item, label: codeLabel(item.exceptionType) }));
  const canCloseClearedRule =
    me?.role === 'finance' &&
    canReviewClearedRule(c.case_type, c.amount_needs_review, c.status, exceptions);

  if (financePostingCase) {
    return (
      <div className="case-workspace">
        <div className="case-hero">
          <div>
            <Link href="/cases" className="case-back">
              ← Back to cases
            </Link>
            <h1 className="title-with-status">
              <span>Finance posting reference</span>
              <Badge variant="secondary" size="sm">
                Managed in Finance
              </Badge>
            </h1>
            <p>
              {c.case_number} · Store {c.store_id} · Business date {c.business_date} ·{' '}
              <Link
                href={`/store-days/${encodeURIComponent(c.store_id)}/${encodeURIComponent(c.business_date)}`}
              >
                View Store Day
              </Link>
            </p>
          </div>
        </div>

        <Card>
          <p>
            Finance owns general-ledger posting and reconciliation. Sales Audit supplies reviewed
            Store Day totals.
          </p>
          <Link href="/exports?dataset=audited_totals">Open audited totals</Link>
        </Card>
      </div>
    );
  }

  const nextStep = (
    <section className={`next-step ${closed ? 'is-done' : ''}`} aria-labelledby="next-step-h">
      <h2 id="next-step-h">{closed ? 'Case closed' : 'Next step'}</h2>
      {closed ? (
        <>
          <p>
            {c.investigation_status === 'Evidence Overridden'
              ? 'Closed with an evidence override. The gap was not fulfilled; the override and who approved it are under Activity & notes.'
              : c.investigation_status === 'Auto-Resolved'
                ? 'Resolved automatically by the store-day agent: the sale was an exact copy of one already recorded, so the copy was excluded from totals. The details are under Activity & notes.'
                : 'This case is closed. Everything below is the record of what happened.'}
          </p>
          {correctedDetailRecheck?.all_linked_transactions_passed && (
            <p className="case-closure-result" role="status">
              <b>Recheck passed:</b> Finance confirmed all{' '}
              {correctedDetailRecheck.transactions_checked} linked transaction
              {correctedDetailRecheck.transactions_checked === 1 ? '' : 's'} passed
              {correctedDetailRecheck.error_code === 'SKU_NOT_FOUND'
                ? ' Product validation'
                : ' detail validation'}
              {correctedDetailRecheck.store_day_audit_version
                ? ` against current Store Day totals v${correctedDetailRecheck.store_day_audit_version}`
                : ''}
              .
            </p>
          )}
          {c.investigation_status === 'Auto-Resolved' && canUseSharedCaseOperations && (
            <div className="cc-askrow">
              <input
                value={reopenReason}
                onChange={(e) => setReopenReason(e.target.value)}
                placeholder="Why was the agent wrong? (at least 10 characters)"
                aria-label="Reason for reopening"
              />
              <Button disabled={busy || reopenReason.trim().length < 10} onClick={reopen}>
                Reopen case
              </Button>
            </div>
          )}
        </>
      ) : financePostingCase ? (
        <>
          <p>
            Send the audited Store Day totals and export reference to Finance. Resolve the posting
            issue in the financial system; this case cannot approve a ledger action.
          </p>
          <Link href="/exports?dataset=audited_totals">Open audited totals exports</Link>
        </>
      ) : proposed.length > 0 ? (
        <>
          {c.investigation_status === 'Escalation Required' && (
            <Alert tone="error">
              The source-data follow-up deadline has passed. This case needs analyst follow-up; it
              remains open for investigation and is not a Finance decision or an automatic refund
              action. Newly synchronized matching records will resume the investigation.
            </Alert>
          )}
          {(c.investigation_status === 'Awaiting Evidence' || sourceDataWaiting) && (
            <Alert
              tone="warning"
              action={
                sourceDataWaiting ? undefined : (
                  <div className="action-buttons">
                    <Button size="sm" className="alert-close" onClick={() => pickTab('records')}>
                      Review evidence
                    </Button>
                  </div>
                )
              }
            >
              {sourceDataWaiting
                ? 'Recommendation awaits source data; approval is blocked until the case is rechecked.'
                : 'Awaiting source data; approval is blocked.'}
            </Alert>
          )}
          {![
            'Ready for Decision',
            'Awaiting Evidence',
            'Escalation Required',
            'Needs Review',
          ].includes(c.investigation_status) &&
            !sourceDataWaiting && (
              <Alert tone="warning">
                Investigation is {pretty(c.investigation_status)}. Approval stays disabled until the
                current investigation is ready for decision.
              </Alert>
            )}
          {specialistConflicts.length > 0 && (
            <Alert
              tone="warning"
              action={
                <Button size="sm" className="alert-close" onClick={() => pickTab('activity')}>
                  Review specialist evidence
                </Button>
              }
            >
              Specialists disagree on {specialistConflicts.map((item) => item.cause).join(', ')}.
              Resolve the evidence conflict before approval.
            </Alert>
          )}
          {specialistInconclusive.length > 0 && specialistConflicts.length === 0 && (
            <Alert
              tone="warning"
              action={
                <Button size="sm" className="alert-close" onClick={() => pickTab('activity')}>
                  Review specialist evidence
                </Button>
              }
            >
              Specialist evidence is inconclusive for{' '}
              {specialistInconclusive.map((item) => item.cause).join(', ')}.
            </Alert>
          )}
          <CaseReviewPack caseId={c.id} />
          {proposed.map((r) => {
            const investigationFindings = recommendationFindings(r).filter(
              (finding) => findingRecommendationOwners.get(finding.id) === r.id
            );
            const isSourceSyncRecheck = isSourceSyncRecheckRecommendation(r);
            const dispositionLabel = isSourceSyncRecheck
              ? 'Awaiting source data'
              : pretty(r.disposition_type);
            const actionClassLabel = isSourceSyncRecheck
              ? dispositionLabel
              : pretty(r.action_class);
            return (
              <div key={r.id} className="next-rec case-next-recommendation">
                <div>
                  <b>{dispositionLabel}</b>{' '}
                  {r.investigation_id?.startsWith('demo-scenario-') && (
                    <Badge variant="info" size="sm">
                      Scenario guidance
                    </Badge>
                  )}{' '}
                  {actionClassLabel !== dispositionLabel && (
                    <Badge variant="secondary" size="sm">
                      {actionClassLabel}
                    </Badge>
                  )}
                  <p>
                    Confidence {r.confidence}
                    {r.financial_impact
                      ? ` · Impact ${caseMoney(r.financial_impact, c.currency)}`
                      : ''}
                  </p>
                  {(r.expected_workflow || isSourceSyncRecheck) &&
                    !isUnknownProductCase &&
                    (() => {
                      const steps = recommendationWorkflowSteps(
                        isSourceSyncRecheck
                          ? 'When automatic audit is enabled, importing a matching source record refreshes the evidence and re-evaluates this case.'
                          : genericAuditTerms(r.expected_workflow ?? '')
                      );
                      const firstStepLabel = isSourceSyncRecheck
                        ? 'Agent follow-up:'
                        : 'On approval:';
                      return steps.length > 1 ? (
                        <ol
                          className="case-recommendation-workflow"
                          aria-label="Recommendation steps"
                        >
                          {steps.map((step, index) => (
                            <li key={`${index}-${step}`}>
                              {index === 0 && <b>{firstStepLabel} </b>}
                              {step}
                            </li>
                          ))}
                        </ol>
                      ) : (
                        <p>
                          {firstStepLabel} {steps[0] ?? genericAuditTerms(r.expected_workflow)}
                        </p>
                      );
                    })()}
                  {investigationFindings.length > 0 ? (
                    <section
                      className="case-investigation-findings"
                      aria-label="Investigation findings"
                    >
                      <h4>Investigation findings</h4>
                      <ul>
                        {investigationFindings.map((finding) => {
                          const evidenceCoverageSummary = isEvidenceCoverageSummary(
                            finding.conclusion
                          );
                          const historicalProductAbsenceUnverified =
                            isUnknownProductCase &&
                            (agentProductCodeMismatch ||
                              mismatchedPosProduct ||
                              posSourceCodeUnverified) &&
                            [
                              'Product code absent from applied Product snapshot',
                              'Product missing from the Product table',
                            ].includes(finding.conclusion) &&
                            finding.finding_type.toLocaleLowerCase() === 'supported finding';
                          return (
                            <li key={finding.id}>
                              <div className="case-investigation-finding-title">
                                <b>{genericAuditTerms(finding.conclusion)}</b>
                                <Badge
                                  variant={
                                    evidenceCoverageSummary
                                      ? 'secondary'
                                      : historicalProductAbsenceUnverified
                                        ? 'warning'
                                        : findingVariant(finding.finding_type)
                                  }
                                  size="sm"
                                >
                                  {evidenceCoverageSummary
                                    ? 'Evidence summary'
                                    : historicalProductAbsenceUnverified
                                      ? 'Historical · unverified'
                                      : pretty(finding.finding_type)}
                                  {!evidenceCoverageSummary &&
                                  !historicalProductAbsenceUnverified &&
                                  findingConfidence(finding.confidence)
                                    ? ` · ${findingConfidence(finding.confidence)}`
                                    : ''}
                                </Badge>
                              </div>
                              {(() => {
                                const rationale = finding.supporting_rationale?.trim();
                                const alreadyShown =
                                  !!rationale &&
                                  proposed.some(
                                    (candidate) =>
                                      (!candidate.investigation_id ||
                                        !finding.investigation_id ||
                                        candidate.investigation_id === finding.investigation_id) &&
                                      candidate.expected_workflow?.includes(rationale)
                                  );
                                return rationale && !alreadyShown ? (
                                  <p className="hint case-finding-rationale">
                                    <b>
                                      {historicalProductAbsenceUnverified
                                        ? 'Historical rationale:'
                                        : 'Investigator rationale:'}
                                    </b>{' '}
                                    {genericAuditTerms(fullFindingRationale(rationale))}
                                  </p>
                                ) : null;
                              })()}
                              {historicalProductAbsenceUnverified && (
                                <p className="hint case-finding-rationale" role="status">
                                  <b>Current status: unverified.</b> The latest review did not
                                  compare the linked POS Product code with the transaction line.
                                  Confirm the receipt and approved mapping, then rerun the
                                  investigation before choosing a remedy.
                                </p>
                              )}
                              {(() => {
                                const investigationTimeline = recommendationTimelineEvidence(
                                  timeline,
                                  r.investigation_id
                                );
                                const citedIds = [
                                  ...new Set(
                                    investigationTimeline.flatMap((event) => {
                                      const activity = event.specialist_activity;
                                      if (!activity || activity.kind === 'routing_plan') return [];
                                      return activity.hypotheses
                                        .filter(
                                          (hypothesis) => hypothesis.cause === finding.conclusion
                                        )
                                        .flatMap((hypothesis) => hypothesis.cited_ids);
                                    })
                                  ),
                                ];
                                const citations: {
                                  identity: string;
                                  recordId: string;
                                  evidenceType: string | null;
                                  transactionLink: ReturnType<typeof evidenceTransactionLink>;
                                }[] = [];
                                for (const recordId of citedIds) {
                                  const transactionLink =
                                    evidenceObservations
                                      .filter((observation) =>
                                        observation.cited_ids.includes(recordId)
                                      )
                                      .flatMap((observation) => observation.evidenceTypes)
                                      .map((evidenceType) =>
                                        evidenceTransactionLink(evidenceType, recordId)
                                      )
                                      .find(Boolean) ?? evidenceTransactionLink(null, recordId);
                                  const evidenceType = citedEvidenceType(
                                    recordId,
                                    evidenceObservations,
                                    latestEvidence,
                                    timeline
                                  );
                                  const identity = transactionLink
                                    ? `transaction:${transactionLink.transactionId}`
                                    : `evidence:${evidenceType ?? ''}:${recordId}`;
                                  if (
                                    !citations.some((citation) => citation.identity === identity)
                                  ) {
                                    citations.push({
                                      identity,
                                      recordId,
                                      evidenceType,
                                      transactionLink,
                                    });
                                  }
                                }
                                return citations.length > 0 ? (
                                  <p className="hint case-finding-citations">
                                    Cited records:{' '}
                                    {citations.map(
                                      ({ recordId, evidenceType, transactionLink }, index) => {
                                        return (
                                          <Fragment key={recordId}>
                                            {index > 0 && ', '}
                                            {transactionLink ? (
                                              <Link
                                                href={`/transactions/${encodeURIComponent(transactionLink.transactionId)}#source-record`}
                                                aria-label={`Open cited record ${transactionLink.displayId}`}
                                              >
                                                {transactionLink.citationLabel}
                                              </Link>
                                            ) : (
                                              <Link
                                                href="#records"
                                                aria-label={`Open cited evidence ${evidenceType ? pretty(evidenceType) : 'source record'}`}
                                                onClick={() => pickTab('records')}
                                              >
                                                {evidenceType
                                                  ? pretty(evidenceType)
                                                  : 'Source evidence'}{' '}
                                                <code title={recordId}>
                                                  {recordId.slice(0, 8)}…
                                                </code>
                                              </Link>
                                            )}
                                          </Fragment>
                                        );
                                      }
                                    )}
                                  </p>
                                ) : null;
                              })()}
                            </li>
                          );
                        })}
                      </ul>
                    </section>
                  ) : null}
                  <div className="action-buttons case-recommendation-actions">
                    <div className="case-recommendation-action">
                      <Button
                        variant="primary"
                        disabled={
                          busy ||
                          !canApproveDecision ||
                          !canApproveRecommendation(
                            c.investigation_status,
                            specialistConflicts,
                            openEvidenceConflictCount,
                            isSourceSyncRecheck
                          )
                        }
                        title={
                          !canApproveDecision
                            ? 'Finance or an administrator must approve recommendations.'
                            : isSourceSyncRecheck
                              ? 'Approval waits until matching source data arrives and the case is rechecked.'
                              : !canApproveRecommendation(
                                    c.investigation_status,
                                    specialistConflicts,
                                    openEvidenceConflictCount,
                                    isSourceSyncRecheck
                                  )
                                ? 'The investigation must be ready for decision with no unresolved specialist or evidence conflict.'
                                : undefined
                        }
                        onClick={() => decide(r.id, 'Approved')}
                      >
                        {r.action_class === 'Manual Review' ? 'Approve manual review' : 'Approve'}
                      </Button>
                      {!canApproveDecision && (
                        <small className="case-recommendation-action-reason">
                          Finance or administrator approval required.
                        </small>
                      )}
                      {canApproveDecision && isSourceSyncRecheck && (
                        <small className="case-recommendation-action-reason">
                          Matching source data and a fresh investigation are required before
                          approval.
                        </small>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
          {decisionConfigurationUnavailable && (
            <Alert
              tone="error"
              action={
                <Link href="/diagnostics/health" className="button button-secondary button-sm">
                  Review System Health
                </Link>
              }
            >
              Decision was not recorded because Sales Audit configuration could not be verified.
              Resolve the configuration issue, then try again.
            </Alert>
          )}
          <label className="field">
            Decision rationale <span className="hint">Required. Recorded in the audit trail.</span>
            <textarea
              id="decision-rationale"
              rows={3}
              value={rationale}
              aria-invalid={rationaleError}
              onChange={(e) => {
                setRationale(e.target.value);
                setRationaleError(false);
              }}
              placeholder="Why is this the right call? Cite the evidence."
              style={rationaleError ? { borderColor: 'var(--error)' } : undefined}
            />
          </label>
          {rationaleError && (
            <p className="next-err" role="alert">
              Add a rationale before approving.
            </p>
          )}
        </>
      ) : pendingWf.length > 0 ? (
        pendingWf.map((w) => (
          <div key={w.id} className="next-rec">
            <div>
              <b>Record completion: {w.workflow_type}</b>
              <p>
                Complete the approved step in its owning system, then record it here. Sales Audit Studio does not
                perform that external action. Fresh, in-scope evidence is still required to validate
                the outcome.
              </p>
            </div>
            <Button variant="primary" disabled={busy} onClick={() => reportActionCompletion(w.id)}>
              Mark action complete
            </Button>
          </div>
        ))
      ) : openVal.length > 0 ? (
        openVal.map((v) => {
          const route = validationRouteFor(v, c.case_type);
          const genericVerifier = route === 'generic';
          const financeWaiver = route === 'finance_waiver';
          const financePostingCase = /^(?:GL Variance|Missing GL Posting)$/i.test(
            c.case_type.trim()
          );
          return (
            <div key={v.id} className="next-rec">
              <div>
                <b>
                  {route === 'configured_total'
                    ? 'Validate the configured total rule'
                    : route === 'register_event_correction'
                      ? 'Correct the paid-in/out reason'
                      : route === 'shopify_duplicate_review'
                        ? 'Review the possible Shopify duplicate'
                        : route === 'shopify_revision_review'
                          ? 'Review and re-audit the Shopify order revision'
                          : genericVerifier
                            ? 'Validate the outcome'
                            : 'Finance review required'}
                </b>
                {genericVerifier || route === 'configured_total' ? (
                  <p>
                    Expected:{' '}
                    {route === 'configured_total'
                      ? 'the latest current total version clears the approved rule'
                      : v.expected_observation}
                  </p>
                ) : null}
                {!genericVerifier && (
                  <p className="hint">
                    {route === 'configured_total'
                      ? 'Review updated totals, then clear the control.'
                      : route === 'corrected_detail'
                        ? 'Finance reviews corrected details, then reruns the rules.'
                        : route === 'finance_review'
                          ? financePostingCase
                            ? 'Finance owns GL posting and ledger reconciliation. Use the audited totals export for review in the financial system.'
                            : 'Complete each review; Finance handles any waiver.'
                          : route === 'register_event_correction'
                            ? 'IT or Finance proposes the correction; another Finance user approves it.'
                            : route === 'shopify_duplicate_review'
                              ? 'Confirm the order pair before marking the orders distinct.'
                              : route === 'shopify_revision_review'
                                ? 'Compare order versions; confirm payment or refund evidence.'
                                : route === 'finance_waiver'
                                  ? 'Finance review and an audited waiver are required.'
                                  : 'Finance must review this case before action.'}
                  </p>
                )}
                {genericVerifier && (v.validation_guidance?.length ?? 0) > 0 && (
                  <div className="case-validation-guidance hint">
                    <b>Checks</b>
                    <ul>
                      {v.validation_guidance?.map((instruction) => (
                        <li key={instruction}>{instruction}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {genericVerifier && !canRunValidation && (
                  <p className="hint" role="note">
                    Finance or IT can validate; Finance can waive.
                  </p>
                )}
                {genericVerifier && canRunValidation && (
                  <>
                    {(validationCandidates[v.id] ?? []).length === 0 ? (
                      <p className="cc-empty">
                        No new source records have arrived for this store day yet.
                      </p>
                    ) : (
                      <div className="case-stack">
                        {(validationCandidates[v.id] ?? []).map((candidate) => {
                          const selected = selectedValidationSources[v.id] ?? [];
                          const checked = selected.includes(candidate.source_record_id);
                          return (
                            <label className="case-note" key={candidate.source_record_id}>
                              <input
                                type="checkbox"
                                checked={checked}
                                disabled={!checked && selected.length >= 500}
                                onChange={() =>
                                  setSelectedValidationSources((current) => ({
                                    ...current,
                                    [v.id]: checked
                                      ? selected.filter(
                                          (sourceId) => sourceId !== candidate.source_record_id
                                        )
                                      : [...selected, candidate.source_record_id],
                                  }))
                                }
                              />{' '}
                              <b>
                                {sourceLabel(candidate.source_system)} {candidate.transaction_type}
                              </b>
                              <span>
                                {money(candidate.amount, candidate.currency)} ·{' '}
                                {when(candidate.received_at)}
                                {candidate.manifest_declared_count != null
                                  ? ` · Declared count ${candidate.manifest_declared_count}`
                                  : ''}
                                {candidate.shopify_order_count != null
                                  ? ` · Shopify orders ${candidate.shopify_order_count}`
                                  : ''}
                                {candidate.shopify_refund_count != null
                                  ? ` · Shopify refunds ${candidate.shopify_refund_count} (${money(candidate.shopify_refund_total ?? '0', candidate.currency)})`
                                  : ''}
                                {candidate.source_system === 'POS' &&
                                candidate.register_id &&
                                candidate.transaction_number
                                  ? ` · Register ${candidate.register_id} · #${candidate.transaction_number}`
                                  : ''}
                                {candidate.payment_reference || candidate.settlement_reference
                                  ? ` · ${candidate.payment_reference || candidate.settlement_reference}`
                                  : ''}
                              </span>
                            </label>
                          );
                        })}
                        {validationCandidatePages[v.id]?.has_more && (
                          <Button
                            variant="secondary"
                            disabled={loadingValidationCandidates[v.id]}
                            onClick={() => loadMoreValidationCandidates(v.id)}
                          >
                            {loadingValidationCandidates[v.id]
                              ? 'Loading…'
                              : 'Load more candidate records'}
                          </Button>
                        )}
                      </div>
                    )}
                  </>
                )}
                {(genericVerifier || financeWaiver) && canRunValidation && (
                  <label className="field" style={{ display: 'block', marginTop: '.75rem' }}>
                    {financeWaiver ? 'Finance waiver rationale' : 'Verification rationale'}
                    <textarea
                      rows={2}
                      value={validationRationales[v.id] ?? ''}
                      onChange={(event) =>
                        setValidationRationales((current) => ({
                          ...current,
                          [v.id]: event.target.value,
                        }))
                      }
                      placeholder={
                        financeWaiver
                          ? 'Explain why this finding cannot be verified from source evidence.'
                          : 'Explain what in the selected records confirms this workflow succeeded.'
                      }
                      style={{ width: '100%', marginTop: 6 }}
                    />
                  </label>
                )}
              </div>
              {genericVerifier && canRunValidation && (
                <Button
                  variant="primary"
                  disabled={
                    busy ||
                    !selectedValidationSources[v.id]?.length ||
                    (validationRationales[v.id]?.trim().length ?? 0) < 10
                  }
                  onClick={() => validate(v.id)}
                >
                  Run validation
                </Button>
              )}
              {canWaiveValidation && (genericVerifier || financeWaiver) && (
                <Button
                  disabled={busy || (validationRationales[v.id]?.trim().length ?? 0) < 10}
                  onClick={() => waiveValidation(v.id)}
                >
                  Waive validation
                </Button>
              )}
              {!canWaiveValidation && (genericVerifier || financeWaiver) && (
                <p className="hint">Only Finance can waive validation.</p>
              )}
            </div>
          );
        })
      ) : c.investigation_status === 'Ready for Decision' ? (
        <div className="next-rec">
          <div>
            <b>No recommendation was recorded</b>
            <p>
              Review the findings and agent activity, then rerun the investigation to produce a
              current recommendation. No decision can be recorded until one is available.
            </p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('activity')}>
              Review agent activity
            </Button>
            {canInvestigate && (
              <Button variant="primary" disabled={busy} onClick={investigate}>
                {busy ? 'Investigating…' : 'Re-run investigation'}
              </Button>
            )}
          </div>
        </div>
      ) : c.investigation_status === 'Awaiting Evidence' ? (
        <div className="next-rec">
          <div>
            <b>Waiting for required source data</b>
            <p>
              The investigation has no recommendation because required source records are missing.
              Review the data gaps and rerun the investigation after synchronization.
            </p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('records')}>
              Review evidence
            </Button>
          </div>
        </div>
      ) : c.investigation_status === 'Conflict' ? (
        <div className="next-rec">
          <div>
            <b>Conflicting evidence needs review</b>
            <p>Compare the cited records and resolve the conflict before making a decision.</p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('records')}>
              Review evidence
            </Button>
            <Button variant="secondary" onClick={() => pickTab('activity')}>
              Review agent activity
            </Button>
          </div>
        </div>
      ) : c.investigation_status === 'Needs Review' ? (
        <div className="next-rec">
          <div>
            <b>Investigation needs a fresh review</b>
            <p>
              Evidence changed since the last investigation. Review it and rerun before deciding.
            </p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('records')}>
              Review evidence
            </Button>
            {canInvestigate && (
              <Button variant="primary" disabled={busy} onClick={investigate}>
                {busy ? 'Investigating…' : 'Re-run investigation'}
              </Button>
            )}
          </div>
        </div>
      ) : c.investigation_status === 'Escalation Required' ? (
        <div className="next-rec">
          <div>
            <b>Analyst follow-up required</b>
            <p>
              The source-data follow-up deadline passed. Keep the case open. Matching records are
              rechecked automatically when automatic audit is enabled; rerun the investigation here
              after an update.
            </p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('activity')}>
              Review agent activity
            </Button>
            {canInvestigate && (
              <Button variant="primary" disabled={busy} onClick={investigate}>
                {busy ? 'Investigating…' : 'Re-run investigation'}
              </Button>
            )}
          </div>
        </div>
      ) : c.investigation_status === 'Pending' ? (
        <div className="next-rec">
          <div>
            <b>Investigation has not run yet</b>
            <p>
              Run the investigation to check current source evidence and prepare a recommendation.
            </p>
          </div>
          {canInvestigate && (
            <Button variant="primary" disabled={busy} onClick={investigate}>
              {busy ? 'Investigating…' : 'Run investigation'}
            </Button>
          )}
        </div>
      ) : c.investigation_status === 'In Progress' ? (
        <div className="next-rec">
          <div>
            <b>Investigation in progress</b>
            <p>
              Review Activity &amp; notes for the latest agent steps. Wait for the result before
              deciding.
            </p>
          </div>
          <Button variant="secondary" onClick={() => pickTab('activity')}>
            Review agent activity
          </Button>
        </div>
      ) : exceptions.length === 0 ? (
        <p>
          No audit exception records are linked. Review Records &amp; evidence and Activity &amp;
          notes for context.
        </p>
      ) : canInvestigate && findings.length === 0 ? (
        <div className="next-rec">
          <b>No investigation findings yet</b>
          <Button variant="primary" disabled={busy} onClick={investigate}>
            {busy
              ? 'Investigating…'
              : hasInvestigationHistory
                ? 'Re-run investigation'
                : 'Run investigation'}
          </Button>
        </div>
      ) : (
        <div className="next-rec">
          <div>
            <b>No current recommendation or validation action is available</b>
            <p>
              Review the findings and source evidence. If the investigation did not capture the
              needed evidence, rerun it before making a decision.
            </p>
          </div>
          <div className="action-buttons">
            <Button variant="secondary" onClick={() => pickTab('records')}>
              Review evidence
            </Button>
            <Button variant="secondary" onClick={() => pickTab('activity')}>
              Review agent activity
            </Button>
            {canInvestigate && (
              <Button variant="primary" disabled={busy} onClick={investigate}>
                {busy ? 'Investigating…' : 'Re-run investigation'}
              </Button>
            )}
          </div>
        </div>
      )}
    </section>
  );

  return (
    <div className="case-workspace">
      <div className="case-hero">
        <div>
          <a
            href="/cases"
            className="case-back"
            onClick={(e) => {
              if (window.history.length > 1) {
                e.preventDefault();
                router.back();
              }
            }}
          >
            ← Back
          </a>
          <h1 className="title-with-status">
            <span>
              {caseHeaderTitle(
                c.case_type,
                exceptions.map((item) => item.exception_type)
              )}
            </span>
            <StatusBadge s={c.status} />
            <PriorityBadge p={c.priority} />
            <InvestigationStatusBadge
              status={sourceDataWaiting ? 'Awaiting Evidence' : c.investigation_status}
            />
          </h1>
          <p>
            {c.case_number} · Store {c.store_id} · Business date {c.business_date} ·{' '}
            <Link
              href={`/store-days/${encodeURIComponent(c.store_id)}/${encodeURIComponent(c.business_date)}`}
            >
              View Store Day
            </Link>
          </p>
        </div>
        <div className="case-hero-side">
          {canInvestigate && !investigationActionInNextStep && !investigationWaitsForNextEvent && (
            <>
              <AgentModeNotice mode={agentMode} compact />
              <Button size="sm" disabled={busy} onClick={investigate}>
                {busy
                  ? 'Investigating…'
                  : hasInvestigationHistory || findings.length > 0
                    ? 'Re-run investigation'
                    : 'Run investigation'}
              </Button>
            </>
          )}
        </div>
      </div>

      {actionNotice && (
        <Alert tone="success" onDismiss={() => setActionNotice('')}>
          {actionNotice}
        </Alert>
      )}

      <div className="case-tabs" role="group" aria-label="Case sections">
        {(
          [
            ['overview', 'Overview', overviewExceptionCount],
            ['records', 'Records & evidence', recordsAndEvidenceCount],
            ['activity', 'Activity & notes', activityEventCount],
          ] as [Tab, string, number | undefined][]
        ).map(([k, label, n]) => (
          <button
            key={k}
            type="button"
            aria-pressed={tab === k}
            aria-label={n !== undefined ? `${label}, ${n.toLocaleString()} items` : label}
            className={tab === k ? 'on' : ''}
            onClick={() => pickTab(k)}
          >
            {label}
            {n !== undefined && <span> {n}</span>}
          </button>
        ))}
      </div>

      {tab === 'overview' && (
        <>
          {!closed && financePostingCase && (
            <Alert tone="warning">
              Finance owns GL posting, account mapping, and ledger reconciliation. Sales Audit
              provides the reviewed Store Day totals and export reference for Finance to use.
            </Alert>
          )}
          {!closed && agentRunHasNoResult && (
            <Alert
              tone="warning"
              action={
                <Button size="sm" className="alert-close" onClick={() => pickTab('activity')}>
                  Review agent run
                </Button>
              }
            >
              {agentRunNoResultMessage(timeline, findings.length > 0, sourceDataWaiting)}
            </Alert>
          )}
          {!closed && registerEventExceptionTypes.length > 0 && (
            <section className="hint" aria-label="Register event follow-up">
              {registerEventExceptionTypes.map((exceptionType) => (
                <p key={exceptionType}>
                  {REGISTER_EVENT_CASE_GUIDANCE[exceptionType]}{' '}
                  <Link
                    href={`/register-events?${new URLSearchParams({
                      store_id: c.store_id,
                      date_from: c.business_date,
                      date_to: c.business_date,
                      q: exceptionType,
                    }).toString()}`}
                  >
                    Review matching register events
                  </Link>
                </p>
              ))}
            </section>
          )}

          {historyTruncated && (
            <Alert tone="info">
              This case has extensive history. The detail view is capped at 200 records per affected
              section.
            </Alert>
          )}

          <CaseSteps
            c={c}
            exceptions={exceptions}
            findings={findings}
            recommendations={recommendations}
            decisions={decisions}
            workflows={workflows}
            validations={validations}
            timeline={timeline}
            timelineHasMore={timelineHasMore}
          >
            <div className="case-summary">
              <div>
                <small>Exception amount</small>
                <b>
                  {c.currency
                    ? caseMoney(c.total_exception_amount, c.currency)
                    : formatNumber(Number(c.total_exception_amount))}
                </b>
                {!c.currency && <small>Currency unknown</small>}
              </div>
              <div>
                <small>Estimated exposure</small>
                <b>
                  {c.currency
                    ? caseMoney(c.total_exposure, c.currency)
                    : formatNumber(Number(c.total_exposure))}
                </b>
                {!c.currency && <small>Currency unknown</small>}
              </div>
              <div>
                <small>Evidence completeness</small>
                <b>{c.evidence_completeness}%</b>
                <em>
                  {closed
                    ? evidenceGaps.length > 0
                      ? 'Remaining gaps reflect source records on file at closure.'
                      : 'All required evidence was available at closure.'
                    : 'Findings may still be inconclusive.'}
                </em>
                <span
                  className="cc-bar"
                  role="progressbar"
                  aria-label="Evidence completeness"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={c.evidence_completeness}
                  title={`Evidence completeness: ${c.evidence_completeness}%`}
                >
                  <div
                    style={{ width: `${Math.max(0, Math.min(100, c.evidence_completeness))}%` }}
                  />
                </span>
                {evidenceGaps.length > 0 && (
                  <div className="case-summary-evidence-gaps" aria-label="Required evidence gaps">
                    {evidenceGaps.map((item) => (
                      <span key={item.evidence_type}>
                        {item.status === 'Stale'
                          ? 'Stale'
                          : item.status === 'Partial'
                            ? 'Partial'
                            : item.status === 'Unavailable' || item.status === 'Missing'
                              ? 'Missing'
                              : statusLabel(item.status)}
                        :{' '}
                        {conciseEvidenceRequirement(item.evidence_type) ??
                          pretty(item.evidence_type)}
                        {item.reason ? ` — ${genericAuditTerms(item.reason)}` : ''}
                      </span>
                    ))}
                    {c.investigation_status !== 'Awaiting Evidence' && (
                      <button
                        type="button"
                        className="link-button"
                        onClick={() => pickTab('records')}
                      >
                        Review evidence
                      </button>
                    )}
                  </div>
                )}
              </div>
              <div className={sla.tone}>
                <small>SLA · Owner</small>
                <b>{sla.text}</b>
                <em>{c.assigned_to || 'Unassigned'}</em>
              </div>
            </div>
            {c.amount_needs_review && (
              <Alert tone="warning">
                The recorded case amounts are historical after a correction and need Finance review
                before investigation or export.
                {c.status === 'Closed' && ' This closed case requires a follow-up review.'}
              </Alert>
            )}
            {configuredRuleCleared && !closed && (
              <Alert tone="warning">
                The latest retotal cleared the configured rule. Do not rerun the investigation or
                approve an earlier recommendation; Finance must review the current amounts and close
                the case.
              </Alert>
            )}
            {c.case_type === 'Missing Transaction Number' && c.status !== 'Closed' && (
              <CaseSequenceGapStatus
                storeId={c.store_id}
                businessDate={c.business_date}
                summary={sequenceGapSummary}
                loading={sequenceGapStatusLoading}
                failed={sequenceGapStatusFailed}
                onRefresh={() =>
                  void loadSequenceGapStatus(c.store_id, c.business_date, loadRequestId.current)
                }
                onReviewRecords={() => pickTab('records')}
              />
            )}
            {canCloseClearedRule && (
              <Card>
                <h2>
                  {c.status === 'Pending Validation'
                    ? 'Validate cleared control'
                    : 'Review cleared control'}
                </h2>
                <p>
                  {c.status === 'Pending Validation'
                    ? 'This case has an executed action awaiting validation. Finance will complete validation from the latest store-day total version, which must clear the approved rule. A transaction record alone cannot validate this control.'
                    : 'The latest store-day retotal cleared this configured rule. Finance can close this case after confirming the current totals and recording the review rationale.'}{' '}
                  Store-day closure remains a separate step.
                </p>
                <Field label="Finance review rationale">
                  <textarea
                    rows={3}
                    value={clearedRuleRationale}
                    onChange={(event) => setClearedRuleRationale(event.target.value)}
                    placeholder="Confirm which current totals clear the rule and why the case can close."
                  />
                </Field>
                <Button
                  variant="primary"
                  disabled={busy || clearedRuleRationale.trim().length < 10}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      await api.post(`/api/cases/${id}/review-cleared-rule`, {
                        rationale: clearedRuleRationale,
                      });
                      setClearedRuleRationale('');
                      toast('Cleared control reviewed; case closed.', 'success');
                      await load();
                    } catch (e) {
                      toast(apiError(e, 'Unable to close the cleared control case.'), 'error');
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {c.status === 'Pending Validation'
                    ? 'Review totals and validate'
                    : 'Review and close case'}
                </Button>
              </Card>
            )}
            {canReviewCorrectedDetail(
              me?.role,
              c.status,
              c.amount_needs_review,
              Boolean(detail.truncated.exceptions),
              exceptions
            ) &&
              !sourceDataWaiting &&
              c.investigation_status !== 'Awaiting Evidence' && (
                <CorrectedDetailReview
                  caseId={id}
                  lineageReady={Boolean(
                    reconciliation?.linked &&
                    !reconciliation.has_more &&
                    reconciliation.records.length > 0
                  )}
                  onReviewed={load}
                />
              )}
            {me?.role === 'finance' &&
              ['Open', 'In Review', 'Pending Validation'].includes(c.status) &&
              !c.amount_needs_review &&
              !detail.truncated.exceptions &&
              exceptions.length > 0 &&
              shopifyRevisionsLoaded &&
              shopifyRevisions.length > 0 &&
              exceptions.every(
                (item) =>
                  item.exception_type === 'SHOPIFY_ORDER_REVISION_REVIEW' &&
                  ['Open', 'In Review', 'Pending Validation'].includes(item.status)
              ) && (
                <ShopifyRevisionReview
                  caseId={id}
                  onReviewed={load}
                  cancellationNeedsRefund={shopifyRevisions.some((entry) =>
                    Boolean(entry.revision.cancelled_at)
                  )}
                />
              )}
            {c.amount_needs_review &&
              c.status === 'Closed' &&
              (me?.role === 'finance' || me?.role === 'admin') && (
                <Button
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      const { data } = await api.post(`/api/cases/${id}/follow-up`);
                      router.push(`/cases/${data.id}`);
                    } catch (e) {
                      toast(apiError(e, 'Could not open a follow-up case.'), 'error');
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  Open follow-up case
                </Button>
              )}
            {c.amount_needs_review &&
              c.status !== 'Closed' &&
              (me?.role === 'finance' || me?.role === 'admin') &&
              exceptions.length > 0 && (
                <Card>
                  <h2>Review case amounts</h2>
                  <p>
                    Verify each amount against current evidence. Recorded values remain in the audit
                    trail.
                  </p>
                  {exceptions.map((item) => (
                    <div key={item.id} className="profile-form">
                      <span title={item.exception_type}>{codeLabel(item.exception_type)}</span>
                      <Field label="Reviewed exception amount">
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          value={amountReview[item.id]?.amount ?? ''}
                          onChange={(e) =>
                            setAmountReview({
                              ...amountReview,
                              [item.id]: {
                                amount: e.target.value,
                                exposure: amountReview[item.id]?.exposure ?? '',
                              },
                            })
                          }
                        />
                      </Field>
                      <Field label="Reviewed exposure">
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          value={amountReview[item.id]?.exposure ?? ''}
                          onChange={(e) =>
                            setAmountReview({
                              ...amountReview,
                              [item.id]: {
                                amount: amountReview[item.id]?.amount ?? '',
                                exposure: e.target.value,
                              },
                            })
                          }
                        />
                      </Field>
                    </div>
                  ))}
                  <Field label="Review rationale">
                    <input
                      value={amountReviewReason}
                      onChange={(e) => setAmountReviewReason(e.target.value)}
                    />
                  </Field>
                  <Button
                    disabled={
                      busy ||
                      !amountReviewReason.trim() ||
                      exceptions.some(
                        (item) => !amountReview[item.id]?.amount || !amountReview[item.id]?.exposure
                      )
                    }
                    onClick={async () => {
                      try {
                        setBusy(true);
                        await api.post(`/api/cases/${id}/amount-review`, {
                          rationale: amountReviewReason,
                          exceptions: exceptions.map((item) => ({
                            exception_id: item.id,
                            ...amountReview[item.id],
                          })),
                        });
                        setAmountReview({});
                        setAmountReviewReason('');
                        toast('Case amounts reviewed.', 'success');
                        await load();
                      } catch (e: any) {
                        setError(e?.response?.data?.detail ?? 'Unable to review case amounts.');
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    Save reviewed amounts
                  </Button>
                </Card>
              )}

            <StepSection phase={0} hasContent={exceptions.length > 0} whenCurrent={nextStep}>
              <Card className="case-section">
                <h2>What happened</h2>
                {exceptions.length === 0 ? (
                  <p className="cc-empty">No exceptions recorded.</p>
                ) : (
                  <DataTable
                    columns={[
                      {
                        key: 'c0',
                        header: 'Exception',
                        primary: true,
                        csvValue: (x) => {
                          const family = exceptionFamilyLabel(x.exception_type, x.exception_family);
                          return `${codeLabel(x.exception_type)} (${x.exception_type})${family ? ` · ${family}` : ''}`;
                        },
                        render: (x) => (
                          <>
                            {codeLabel(x.exception_type)}
                            {exceptionFamilyLabel(x.exception_type, x.exception_family) && (
                              <>
                                {' '}
                                <small className="act-sub">
                                  {exceptionFamilyLabel(x.exception_type, x.exception_family)}
                                </small>
                              </>
                            )}
                          </>
                        ),
                      },
                      {
                        key: 'c1',
                        header: 'Source',
                        csvValue: (x) => sourceLabel(x.source_system),
                        render: (x) => sourceLabel(x.source_system),
                      },
                      {
                        key: 'c1b',
                        header: 'Rule',
                        csvValue: (x) => codeLabel(x.detection_rule_name ?? x.detection_rule_id),
                        render: (x) =>
                          x.detection_rule_name || x.detection_rule_id
                            ? codeLabel(x.detection_rule_name ?? x.detection_rule_id)
                            : '—',
                      },
                      {
                        key: 'c1a',
                        header: 'Balance group',
                        csvValue: (x) =>
                          x.balance_level
                            ? `${x.balance_level}${x.balance_dimension ? ` · ${x.balance_dimension}` : ''}`
                            : '—',
                        render: (x) =>
                          x.balance_level
                            ? `${x.balance_level}${x.balance_dimension ? ` · ${x.balance_dimension}` : ''}`
                            : '—',
                      },
                      {
                        key: 'c2',
                        header: 'Amount',
                        numeric: true,
                        csvValue: (x) => `${x.exception_amount} ${c.currency ?? ''}`.trim(),
                        render: (x) => caseMoney(x.exception_amount, c.currency),
                      },
                      {
                        key: 'c2a',
                        header: 'Status',
                        csvValue: (x) => statusLabel(x.status),
                        render: (x) => (
                          <span
                            className={`badge badge-sm ${
                              x.status === 'Resolved' || x.status === 'Closed'
                                ? 'badge-success'
                                : x.status === 'Open'
                                  ? 'badge-warning'
                                  : 'badge-secondary'
                            }`}
                          >
                            {statusLabel(x.status)}
                          </span>
                        ),
                      },
                      {
                        key: 'c3',
                        header: 'Severity',
                        csvValue: (x) => x.severity,
                        render: (x) => (
                          <>
                            <span className={`badge badge-sm ${sevTone(x.severity)}`}>
                              {statusLabel(String(x.severity))}
                            </span>
                          </>
                        ),
                      },
                    ]}
                    rows={exceptions}
                    rowKey={(x) => String(x.id)}
                  />
                )}
                {exceptions.some(
                  (item) =>
                    (item.status === 'Open' &&
                      canRequestErrorOverride(me?.role, item.override_authority)) ||
                    item.override_requested_by ||
                    item.override_reason ||
                    item.override_approved_by ||
                    item.override_approved_at
                ) &&
                  !financePostingCase && (
                    <div className="stack-sm case-subsection">
                      <h3>Override review</h3>
                      <p className="hint">
                        Any override requires approval by a different Finance user.
                      </p>
                      {sourceDataWaiting && (
                        <p className="hint" role="status">
                          New override requests and approvals are blocked until source data are
                          synchronized and the case is rechecked.
                        </p>
                      )}
                      {exceptions
                        .filter(
                          (item) =>
                            (item.status === 'Open' &&
                              canRequestErrorOverride(me?.role, item.override_authority)) ||
                            item.override_requested_by ||
                            item.override_reason ||
                            item.override_approved_by ||
                            item.override_approved_at
                        )
                        .map((item) => {
                          const path = `/api/audit-errors/${encodeURIComponent(item.exception_type)}/exceptions/${item.id}/override`;
                          const canRequest =
                            canRequestErrorOverride(me?.role, item.override_authority) &&
                            item.status === 'Open' &&
                            !item.override_requested_by &&
                            !sourceDataWaiting;
                          const canReview =
                            me?.role === 'finance' &&
                            !!item.override_requested_by &&
                            !item.override_approved_at;
                          const canApprove = canReview && !sourceDataWaiting;
                          return (
                            <div
                              key={item.id}
                              className="check-row"
                              style={{ alignItems: 'flex-start', flexWrap: 'wrap' }}
                            >
                              <div className="grow">
                                <b>{codeLabel(item.exception_type)}</b> · {item.status}
                                <small className="act-sub">
                                  Override authority: {item.override_authority ?? 'HQ'}
                                </small>
                                {item.override_reason && (
                                  <small className="act-sub">Reason: {item.override_reason}</small>
                                )}
                                {item.override_requested_by && (
                                  <small className="act-sub">
                                    Requested by {item.override_requested_by}
                                    {item.override_approved_by
                                      ? ` · Approved by ${item.override_approved_by}`
                                      : ' · Finance approval pending'}
                                  </small>
                                )}
                              </div>
                              {canRequest && (
                                <div className="stack-sm" style={{ minWidth: 280 }}>
                                  <Field label="Override rationale">
                                    <input
                                      value={exceptionOverrideReasons[item.id] ?? ''}
                                      onChange={(e) =>
                                        setExceptionOverrideReasons((current) => ({
                                          ...current,
                                          [item.id]: e.target.value,
                                        }))
                                      }
                                      maxLength={4000}
                                      placeholder="Why is this error acceptable for this case?"
                                    />
                                  </Field>
                                  <Button
                                    size="sm"
                                    disabled={
                                      busy ||
                                      (exceptionOverrideReasons[item.id] ?? '').trim().length < 10
                                    }
                                    onClick={async () => {
                                      setBusy(true);
                                      try {
                                        await api.post(path, {
                                          reason: exceptionOverrideReasons[item.id].trim(),
                                        });
                                        setExceptionOverrideReasons((current) => ({
                                          ...current,
                                          [item.id]: '',
                                        }));
                                        toast('Override sent to Finance for approval.', 'success');
                                        await load();
                                      } catch (e) {
                                        toast(
                                          apiError(e, 'Could not request the override.'),
                                          'error'
                                        );
                                      } finally {
                                        setBusy(false);
                                      }
                                    }}
                                  >
                                    Request override
                                  </Button>
                                </div>
                              )}
                              {canReview && (
                                <div className="stack-sm" style={{ minWidth: 280 }}>
                                  {canApprove && (
                                    <Button
                                      size="sm"
                                      disabled={busy}
                                      onClick={async () => {
                                        setBusy(true);
                                        try {
                                          await api.post(`${path}/approve`);
                                          toast('Audit error override approved.', 'success');
                                          await load();
                                        } catch (e) {
                                          toast(
                                            apiError(e, 'Could not approve the override.'),
                                            'error'
                                          );
                                        } finally {
                                          setBusy(false);
                                        }
                                      }}
                                    >
                                      Approve override
                                    </Button>
                                  )}
                                  <Field label="Reason for rejection">
                                    <input
                                      value={exceptionOverrideRejections[item.id] ?? ''}
                                      onChange={(e) =>
                                        setExceptionOverrideRejections((current) => ({
                                          ...current,
                                          [item.id]: e.target.value,
                                        }))
                                      }
                                      maxLength={4000}
                                      placeholder="Evidence or action still needed"
                                    />
                                  </Field>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    disabled={
                                      busy ||
                                      (exceptionOverrideRejections[item.id] ?? '').trim().length <
                                        10
                                    }
                                    onClick={async () => {
                                      setBusy(true);
                                      try {
                                        await api.post(`${path}/reject`, {
                                          reason: exceptionOverrideRejections[item.id].trim(),
                                        });
                                        setExceptionOverrideRejections((current) => ({
                                          ...current,
                                          [item.id]: '',
                                        }));
                                        toast(
                                          'Override rejected; the exception can be reviewed again.',
                                          'success'
                                        );
                                        await load();
                                      } catch (e) {
                                        toast(
                                          apiError(e, 'Could not reject the override.'),
                                          'error'
                                        );
                                      } finally {
                                        setBusy(false);
                                      }
                                    }}
                                  >
                                    Reject with reason
                                  </Button>
                                </div>
                              )}
                            </div>
                          );
                        })}
                    </div>
                  )}
                {detail.truncated.exceptions && (
                  <div className="case-actions">
                    <Button
                      variant="secondary"
                      disabled={loadingHistory.exceptions}
                      onClick={() => loadMoreHistory('exceptions')}
                    >
                      {loadingHistory.exceptions ? 'Loading…' : 'Load older exceptions'}
                    </Button>
                  </div>
                )}
              </Card>
            </StepSection>
            <StepSection phase={1} hasContent={findings.length > 0} whenCurrent={nextStep}>
              {!closed && isUnknownProductCase && (
                <CaseResolutionPaths
                  exceptions={exceptions}
                  storeId={c.store_id}
                  businessDate={c.business_date}
                  reportedProductCode={reportedProductCode}
                  transactionId={singleReportedProductTransactionId(reconciliation)}
                  caseId={c.id}
                  canUploadFoundationBatch={['admin', 'finance', 'it'].includes(me?.role ?? '')}
                  canProposeCorrections={canProposeProductCorrection(me?.role)}
                  productCodeState={productCodeState}
                  appliedSnapshotRevision={appliedSnapshotRevision}
                  existingProductStatus={currentProductCheck?.status}
                  productEffectiveDateSupport={currentProductCheck?.effectiveDateSupport}
                  productValidOnBusinessDate={currentProductCheck?.validOnBusinessDate}
                  posCodeSuppressionConfirmed={posCodeSuppressionConfirmed}
                  posCodeSuppressionConflict={posCodeSuppressionConflict}
                  posSourceCodeMismatch={!!mismatchedPosProduct || !!agentProductCodeMismatch}
                  posSourceProductCode={
                    mismatchedPosProduct?.productCode ??
                    agentProductCodeMismatch?.source_product_code
                  }
                  posSourceCodeUnverified={posSourceCodeUnverified}
                  posCodeSuppressionIncomplete={posCodeSuppressionIncomplete}
                />
              )}
              {!closed && hasIdentityReferenceCase && (
                <CaseOperatorResolutionPaths
                  exceptions={exceptions}
                  reconciliation={reconciliation}
                  storeId={c.store_id}
                  businessDate={c.business_date}
                  caseId={c.id}
                  canUploadFoundationBatch={['admin', 'finance', 'it'].includes(me?.role ?? '')}
                />
              )}
              {!closed && <CaseReviewFocus focus={reviewFocus} focuses={reviewFocusItems} />}
              {demoComparison?.status === 'unavailable' && (
                <Alert tone="warning">
                  The synthetic scenario comparison is unavailable. Review the agent activity and
                  evidence directly.
                </Alert>
              )}
              {demoComparison?.status === 'review' && (
                <Alert tone="warning">
                  <b>Agent result differs from the synthetic scenario labels.</b>
                  {demoComparison.unsupported_claims.length > 0 && (
                    <p>
                      Agent supported a cause the scenario labels as uncertain, contradicted, or not
                      supported: {demoComparison.unsupported_claims.join(', ')}.
                    </p>
                  )}
                  {demoComparison.missing_expected.length > 0 && (
                    <p>
                      Expected supported cause not established:{' '}
                      {demoComparison.missing_expected.join(', ')}.
                    </p>
                  )}
                  {demoComparison.unassessed_expected.length > 0 && (
                    <p>
                      Labeled cause not assessed: {demoComparison.unassessed_expected.join(', ')}.
                    </p>
                  )}
                  {demoComparison.verdict_mismatches.length > 0 && (
                    <p>Labeled verdict mismatch: {demoComparison.verdict_mismatches.join('; ')}.</p>
                  )}
                  {demoComparison.state_mismatches.length > 0 && (
                    <p>Workflow outcome mismatch: {demoComparison.state_mismatches.join('; ')}.</p>
                  )}
                  <p>Review the evidence and agent activity before making a decision.</p>
                </Alert>
              )}
              {['finance', 'analyst'].includes(me?.role ?? '') &&
                exceptions.some(
                  (item) =>
                    item.exception_type === 'SHOPIFY_ORDER_REVISION_REVIEW' &&
                    ['Open', 'In Review', 'Pending Validation'].includes(item.status)
                ) && (
                  <Card className="case-section">
                    <h2>Shopify order revision</h2>
                    <p>
                      The revised source snapshot is preserved for review. The original canonical
                      order remains active until an approved correction is applied and audited.
                      Store Day close remains closed while follow-up reconciliation is handled.
                    </p>
                    {shopifyRevisions.map((entry) => (
                      <div
                        className="case-section"
                        key={`${entry.transaction_id}:${entry.revision.source_record_id}`}
                      >
                        <h3>Business day {entry.business_date}</h3>
                        <Link href={`/transactions/${encodeURIComponent(entry.transaction_id)}`}>
                          Open canonical transaction
                        </Link>
                        {me?.role === 'finance' && (
                          <p className="act-sub">
                            <Link
                              href={`/corrections/new?${new URLSearchParams({
                                transaction_id: entry.transaction_id,
                                source_record_id: entry.revision.source_record_id,
                              }).toString()}`}
                              aria-label={`Propose correction for Shopify revision ${entry.revision.source_record_id}`}
                            >
                              Propose governed correction
                            </Link>
                          </p>
                        )}
                        <DataTable
                          columns={[
                            { key: 'field', header: 'Field', render: (row) => row.field },
                            {
                              key: 'current',
                              header: 'Current canonical order',
                              render: (row) => row.current,
                            },
                            {
                              key: 'revision',
                              header: 'Quarantined revision',
                              render: (row) => row.revision,
                            },
                          ]}
                          rowKey={(row) => row.field}
                          rows={[
                            {
                              field: 'Amount',
                              current: caseMoney(
                                String(entry.original.amount ?? '0'),
                                entry.currency
                              ),
                              revision: caseMoney(
                                String(entry.revision.amount ?? '0'),
                                entry.currency
                              ),
                            },
                            {
                              field: 'Financial status',
                              current: pretty(entry.original.financial_status ?? 'Not supplied'),
                              revision: pretty(entry.revision.financial_status ?? 'Not supplied'),
                            },
                            {
                              field: 'Cancellation',
                              current: entry.original.cancelled_at
                                ? `${entry.original.cancelled_at} · ${entry.original.cancel_reason ?? 'reason not supplied'}`
                                : 'Not cancelled',
                              revision: entry.revision.cancelled_at
                                ? `${entry.revision.cancelled_at} · ${entry.revision.cancel_reason ?? 'reason not supplied'}`
                                : 'Not cancelled',
                            },
                            {
                              field: 'Detail counts (lines / discounts / taxes / tenders)',
                              current: `${entry.original.lines?.length ?? 0} / ${entry.original.discounts?.length ?? 0} / ${entry.original.taxes?.length ?? 0} / ${entry.original.tenders?.length ?? 0}`,
                              revision: `${entry.revision.lines?.length ?? 0} / ${entry.revision.discounts?.length ?? 0} / ${entry.revision.taxes?.length ?? 0} / ${entry.revision.tenders?.length ?? 0}`,
                            },
                            {
                              field: 'Revision received',
                              current: '—',
                              revision: when(entry.revision.received_at),
                            },
                          ]}
                        />
                        <section className="case-revision-details">
                          <h4>Line, discount, tax, and tender details</h4>
                          <h4>Current canonical order</h4>
                          <StructuredValue
                            value={{
                              lines: entry.original.lines ?? [],
                              discounts: entry.original.discounts ?? [],
                              taxes: entry.original.taxes ?? [],
                              tenders: entry.original.tenders ?? [],
                            }}
                          />
                          <h4>Quarantined revision</h4>
                          <StructuredValue
                            value={{
                              lines: entry.revision.lines ?? [],
                              discounts: entry.revision.discounts ?? [],
                              taxes: entry.revision.taxes ?? [],
                              tenders: entry.revision.tenders ?? [],
                            }}
                          />
                        </section>
                      </div>
                    ))}
                    {!shopifyRevisions.length && (
                      <Alert tone="warning">
                        Revision payload evidence could not be loaded. Keep this case open and
                        investigate the source record before deciding.
                      </Alert>
                    )}
                  </Card>
                )}
              {['finance', 'analyst'].includes(me?.role ?? '') &&
                exceptions.some(
                  (item) =>
                    item.exception_type === 'SHOPIFY_POSSIBLE_DUPLICATE_ORDER' &&
                    ['Open', 'In Review', 'Pending Validation'].includes(item.status)
                ) && (
                  <Card className="case-section">
                    <h2>Confirm the orders are distinct</h2>
                    <p>
                      Record this only after customer or merchant confirmation. It closes this
                      duplicate exception and leaves both Shopify orders unchanged.
                    </p>
                    {possibleDuplicatePairs.length ? (
                      <>
                        <Field label="Order pair reviewed">
                          <select
                            className="input"
                            value={selectedDistinctPair}
                            onChange={(event) => setSelectedDistinctPair(event.target.value)}
                          >
                            {possibleDuplicatePairs.map((pair, index) => (
                              <option key={pair.transaction_ids.join(':')} value={String(index)}>
                                {pair.labels.join(' ↔ ')}
                              </option>
                            ))}
                          </select>
                        </Field>
                        <Field label="Customer or merchant confirmation reference">
                          <input
                            className="input"
                            value={distinctConfirmation}
                            onChange={(event) => setDistinctConfirmation(event.target.value)}
                            placeholder="Call, ticket, or confirmation reference"
                            maxLength={255}
                          />
                        </Field>
                        <Field label="Review rationale" hint="At least 10 characters">
                          <textarea
                            className="input"
                            value={distinctRationale}
                            onChange={(event) => setDistinctRationale(event.target.value)}
                            rows={3}
                            maxLength={2000}
                          />
                        </Field>
                        <Button
                          disabled={busy || !selectedDistinctPair}
                          onClick={confirmDistinctOrders}
                        >
                          Record confirmed distinct
                        </Button>
                      </>
                    ) : (
                      <Alert tone="info">
                        No matching two order records are available for review yet. Keep this case
                        open, sync the latest Shopify source data, and rerun the investigation.
                      </Alert>
                    )}
                  </Card>
                )}
              {((findings.length === 0 && !hasInvestigationHistory && proposed.length > 0) ||
                additionalFindings.length > 0) && (
                <Card className="case-section">
                  <h2>
                    {financePostingCase
                      ? 'Agent findings · Finance reference'
                      : proposed.length > 0
                        ? 'Other agent findings'
                        : 'Agent findings'}
                  </h2>
                  {financePostingCase && findings.length > 0 && (
                    <p className="hint">
                      These findings are visible for context. Finance owns decisions about ledger
                      accounts, postings, and adjustments.
                    </p>
                  )}
                  {findings.length === 0 ? (
                    <p className="cc-empty">
                      {hasInvestigationHistory ? 'No cause confirmed.' : 'No agent findings yet.'}
                    </p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table" aria-label="Other agent findings">
                        <thead>
                          <tr>
                            <th scope="col">Finding</th>
                            <th scope="col">Assessment</th>
                            <th scope="col">Evidence</th>
                            <th scope="col">Rationale</th>
                          </tr>
                        </thead>
                        <tbody>
                          {groupedAdditionalFindings.map(({ finding: f, count }) => {
                            const investigationEvidence = recommendationTimelineEvidence(
                              timeline,
                              f.investigation_id
                            );
                            const runHypotheses = investigationEvidence.flatMap((event) => {
                              const activity = event.specialist_activity;
                              return activity && activity.kind !== 'routing_plan'
                                ? activity.hypotheses.map((hypothesis) => ({
                                    hypothesis,
                                    producer: evidenceAgentLabel(event.actor),
                                  }))
                                : [];
                            });
                            const matchingHypotheses = runHypotheses.filter(
                              ({ hypothesis }) => hypothesis.cause === f.conclusion
                            );
                            const evidenceHypotheses = matchingHypotheses.length
                              ? matchingHypotheses
                              : runHypotheses;
                            const groupedEvidenceHypotheses =
                              groupAgentHypotheses(evidenceHypotheses);
                            return (
                              <tr key={f.id}>
                                <td>
                                  {genericAuditTerms(f.conclusion)}
                                  {count > 1 && (
                                    <small className="act-sub">
                                      Same finding recorded {count} times; latest run shown
                                    </small>
                                  )}
                                  {f.investigation_id && (
                                    <small className="act-sub case-finding-run">
                                      Investigation run {f.investigation_id}
                                      {f.created_at ? ` · ${when(f.created_at)}` : ''}
                                    </small>
                                  )}
                                </td>
                                <td>
                                  <Badge variant={findingVariant(f.finding_type)} size="sm">
                                    {pretty(f.finding_type)}
                                  </Badge>
                                  {findingConfidence(f.confidence) && (
                                    <small className="act-sub">
                                      {findingConfidence(f.confidence)} confidence
                                    </small>
                                  )}
                                </td>
                                <td>
                                  {groupedEvidenceHypotheses.length > 0 ? (
                                    <ul className="summary-list">
                                      {groupedEvidenceHypotheses.map(
                                        ({ hypothesis, producers }, index) => (
                                          <li key={`${hypothesis.cause}-${index}`}>
                                            <Badge
                                              variant={findingVariant(hypothesis.verdict)}
                                              size="sm"
                                            >
                                              {pretty(hypothesis.verdict)}
                                            </Badge>{' '}
                                            {genericAuditTerms(hypothesis.cause)}
                                            {producers.length > 1 && (
                                              <small className="act-sub">
                                                Checked by {producers.join(' · ')}
                                              </small>
                                            )}
                                            {hypothesis.cited_ids.length > 0 ? (
                                              <ul className="summary-list">
                                                {hypothesis.cited_ids.map((recordId) => {
                                                  const evidenceType = citedEvidenceType(
                                                    recordId,
                                                    evidenceObservations,
                                                    latestEvidence,
                                                    investigationEvidence
                                                  );
                                                  const transactionLink = evidenceTransactionLink(
                                                    evidenceType,
                                                    recordId
                                                  );
                                                  return (
                                                    <li key={recordId}>
                                                      {transactionLink ? (
                                                        <Link
                                                          href={`/transactions/${encodeURIComponent(transactionLink.transactionId)}#source-record`}
                                                          aria-label={`Open cited record ${recordId}`}
                                                        >
                                                          {recordId}
                                                        </Link>
                                                      ) : (
                                                        <Link
                                                          href="#records"
                                                          aria-label={`Open cited evidence ${recordId}`}
                                                          onClick={() => pickTab('records')}
                                                        >
                                                          {recordId}
                                                        </Link>
                                                      )}
                                                      {evidenceType
                                                        ? ` · ${genericAuditTerms(evidenceType)}`
                                                        : ''}
                                                    </li>
                                                  );
                                                })}
                                              </ul>
                                            ) : (
                                              <small className="act-sub">
                                                No evidence IDs cited for this hypothesis.
                                              </small>
                                            )}
                                          </li>
                                        )
                                      )}
                                    </ul>
                                  ) : (
                                    <span className="hint">
                                      No investigation hypotheses or cited evidence IDs recorded.
                                    </span>
                                  )}
                                </td>
                                <td>
                                  {f.supporting_rationale?.trim() ? (
                                    <>
                                      {genericAuditTerms(
                                        fullFindingRationale(f.supporting_rationale)
                                      )}
                                      <Button
                                        size="sm"
                                        variant="secondary"
                                        onClick={() => pickTab('activity')}
                                      >
                                        View agent run details
                                      </Button>
                                    </>
                                  ) : (
                                    <span className="hint">No rationale recorded.</span>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {detail.truncated.findings && (
                    <div className="case-actions">
                      <Button
                        variant="secondary"
                        disabled={loadingHistory.findings}
                        onClick={() => loadMoreHistory('findings')}
                      >
                        {loadingHistory.findings ? 'Loading…' : 'Load older findings'}
                      </Button>
                    </div>
                  )}
                </Card>
              )}
            </StepSection>
            <StepSection
              phase={2}
              hasContent={decisions.length > 0 || earlier.length > 0 || policies.length > 0}
              whenCurrent={nextStep}
            >
              {policies.length > 0 && (
                <Card className="case-section">
                  <h2>Policy check</h2>
                  {policies.length === 0 ? (
                    <p className="cc-empty">No policy evaluation yet.</p>
                  ) : (
                    policies.map((x) => (
                      <div key={x.id} className="indicator">
                        <span
                          className={`badge badge-sm ${outcomeTone(x.outcome)}`}
                          title={x.outcome}
                        >
                          {statusLabel(String(humanizeKey(x.outcome)))}
                        </span>
                        <StructuredValue value={x.reasons.reasons} />
                      </div>
                    ))
                  )}
                </Card>
              )}

              {(decisions.length > 0 || earlier.length > 0 || needsReview.length > 0) && (
                <Card className="case-section">
                  <h2>Decisions &amp; follow-through</h2>
                  {needsReview.length > 0 && (
                    <Alert tone="warning">
                      Source data changed after this recommendation was made. It is no longer
                      actionable; review the updated case amounts and evidence, then rerun the
                      investigation.
                    </Alert>
                  )}
                  {earlier.map((r) => (
                    <div key={r.id} className="indicator">
                      <div style={{ flex: 1 }}>
                        <b>
                          {isSourceSyncRecheckRecommendation(r)
                            ? 'Awaiting source data'
                            : pretty(r.disposition_type)}
                        </b>
                        <p>
                          {isSourceSyncRecheckRecommendation(r)
                            ? 'This case remains unverified until matching source data is synchronized.'
                            : pretty(r.action_class)}{' '}
                          · confidence {r.confidence}
                        </p>
                      </div>
                      <Badge variant="secondary" size="sm">
                        {r.status}
                      </Badge>
                    </div>
                  ))}
                  {detail.truncated.recommendations && (
                    <div className="case-actions">
                      <Button
                        variant="secondary"
                        disabled={loadingHistory.recommendations}
                        onClick={() => loadMoreHistory('recommendations')}
                      >
                        {loadingHistory.recommendations ? 'Loading…' : 'Load older recommendations'}
                      </Button>
                    </div>
                  )}
                  {decisions.map((d) => (
                    <div key={d.id} className="indicator">
                      <div style={{ flex: 1 }}>
                        <b>{d.decision}</b> by {actorLabel(d.actor)}
                        <p>
                          {d.override_reason || 'No rationale recorded'} · {when(d.created_at)}
                        </p>
                      </div>
                      <span
                        className={`badge badge-sm ${d.authority_check === 'Passed' ? 'badge-success' : 'badge-secondary'}`}
                      >
                        Authority: {d.authority_check}
                      </span>
                    </div>
                  ))}
                  {detail.truncated.decisions && (
                    <div className="case-actions">
                      <Button
                        variant="secondary"
                        disabled={loadingHistory.decisions}
                        onClick={() => loadMoreHistory('decisions')}
                      >
                        {loadingHistory.decisions ? 'Loading…' : 'Load older decisions'}
                      </Button>
                    </div>
                  )}
                </Card>
              )}
            </StepSection>
            <StepSection phase={3} hasContent={workflows.length > 0} whenCurrent={nextStep}>
              {workflows.length > 0 && (
                <Card className="case-section">
                  {workflows.map((w) => (
                    <div key={w.id} className="indicator">
                      <div style={{ flex: 1 }}>
                        <b>{w.workflow_type} workflow</b>
                        <p>{w.current_step}</p>
                      </div>
                      <span
                        className={`badge badge-sm ${w.state === 'Pending' ? 'badge-warning' : 'badge-success'}`}
                      >
                        {statusLabel(String(w.state))}
                      </span>
                    </div>
                  ))}
                </Card>
              )}
            </StepSection>
            <StepSection phase={4} hasContent={validations.length > 0} whenCurrent={nextStep}>
              {validations.length > 0 && (
                <Card className="case-section">
                  {validations.map((v) => (
                    <div key={v.id} className="indicator">
                      <div style={{ flex: 1 }}>
                        <b>Validation</b>
                        <p>
                          {v.expected_observation}
                          {v.verification_result ? ` · Result: ${v.verification_result}` : ''}
                        </p>
                      </div>
                      <span
                        className={`badge badge-sm ${v.status === 'Complete' ? 'badge-success' : 'badge-warning'}`}
                      >
                        {statusLabel(String(v.status))}
                      </span>
                    </div>
                  ))}
                </Card>
              )}
            </StepSection>
          </CaseSteps>
        </>
      )}

      {tab === 'records' && (
        <div className="case-panel">
          <RelatedCasesPanel
            result={relatedCases}
            loading={relatedCasesLoading}
            error={relatedCasesError}
            showTenderPaymentNote={hasTenderAndPaymentPair}
            onRetry={retryRelatedCases}
            onLoadMore={() => void loadMoreRelatedCases()}
            loadingMore={loadingMoreRelatedCases}
            labelCaseType={pretty}
            labelException={codeLabel}
          />
          <Card className="case-section">
            <h2>Source records</h2>
            <p className="hint">
              <Link
                href={`/transactions?store_id=${encodeURIComponent(c.store_id)}&date_from=${c.business_date}&date_to=${c.business_date}`}
              >
                All transactions for this store day
              </Link>
            </p>
            {!reconciliation ? (
              <SkeletonRows rows={3} />
            ) : reconciliation.records.length === 0 ? (
              <p className="cc-empty">No reconciled source records are available.</p>
            ) : (
              <>
                {canProposeManualMatch &&
                  canUseSharedCaseOperations &&
                  manualMatches.length > 0 && (
                    <section className="case-section" aria-label="Manual match review">
                      <h3>Pending manual match review</h3>
                      <p className="case-help">
                        Compare the source records and variance before Finance approves. Approval
                        marks the selected transactions as manually matched and may prepare eligible
                        exports.
                      </p>
                      {manualMatches.map((match) => (
                        <article
                          key={match.id}
                          className="case-section"
                          data-testid="manual-match-review"
                        >
                          <div className="case-row">
                            <strong>{match.match_type}</strong>
                            <Badge variant="warning">Finance review</Badge>
                          </div>
                          <p>{match.rationale}</p>
                          <dl className="case-grid">
                            {match.transactions.map((transaction) => (
                              <div key={transaction.id}>
                                <dt>
                                  {sourceLabel(transaction.source_lineage)} ·{' '}
                                  {transaction.transaction_type}
                                </dt>
                                <dd>{money(transaction.amount, transaction.currency)}</dd>
                              </div>
                            ))}
                            {Object.entries(match.source_totals).map(([source, total]) => (
                              <div key={source}>
                                <dt>{sourceLabel(source)} total</dt>
                                <dd>{money(total, match.transactions[0]?.currency ?? 'USD')}</dd>
                              </div>
                            ))}
                            {match.pos_processor_variance !== null && (
                              <div>
                                <dt>POS − Processor variance</dt>
                                <dd>
                                  {money(
                                    match.pos_processor_variance,
                                    match.transactions[0]?.currency ?? 'USD'
                                  )}
                                </dd>
                              </div>
                            )}
                          </dl>
                          <p className="hint">
                            Proposed by {match.proposed_by} · {when(match.created_at)}
                          </p>
                          {me?.role === 'finance' ? (
                            <div className="case-actions">
                              <Button
                                disabled={busy}
                                onClick={() => reviewMatch(match.id, 'approve')}
                              >
                                Approve match
                              </Button>
                              <Button
                                variant="secondary"
                                disabled={busy}
                                onClick={() => reviewMatch(match.id, 'reject')}
                              >
                                Reject
                              </Button>
                            </div>
                          ) : (
                            <p className="hint">
                              A Finance approver must approve or reject this proposal.
                            </p>
                          )}
                        </article>
                      ))}
                    </section>
                  )}
                <div className="table-scroll">
                  <table className="data-table case-source-table">
                    <thead>
                      <tr>
                        {canProposeManualMatch && canUseSharedCaseOperations && (
                          <th aria-label="Select for manual match" />
                        )}
                        <th>Source record ID</th>
                        <th>Transaction · date</th>
                        <th>Source event</th>
                        <th className="num">Amount</th>
                        <th>References</th>
                        <th>Reconciliation</th>
                      </tr>
                    </thead>
                    <tbody>
                      {reconciliation.records.map((r) => (
                        <Fragment key={r.transaction_id}>
                          <tr key={r.transaction_id}>
                            {canProposeManualMatch && canUseSharedCaseOperations && (
                              <td data-mobile-label="Select for manual match" data-mobile-order="0">
                                <input
                                  type="checkbox"
                                  aria-label={`Select ${r.source_record_id ?? r.transaction_id} for manual match`}
                                  checked={matchIds.includes(r.transaction_id)}
                                  onChange={() =>
                                    setMatchIds((ids) =>
                                      ids.includes(r.transaction_id)
                                        ? ids.filter((x) => x !== r.transaction_id)
                                        : [...ids, r.transaction_id]
                                    )
                                  }
                                />
                              </td>
                            )}
                            <td
                              data-mobile-label="Source record ID"
                              data-mobile-order="1"
                              data-mobile-wide="true"
                            >
                              <div className="case-source-record">
                                <small>{sourceLabel(r.source_system)}</small>
                                <Link
                                  href={`/transactions/${encodeURIComponent(r.transaction_id)}#source-record`}
                                  aria-label={`Open source transaction ${r.source_record_id || r.transaction_id}`}
                                >
                                  {r.source_record_id || 'Open transaction'}
                                </Link>
                                <small>Transaction {r.transaction_id}</small>
                                {r.source_lineage && <small>Lineage {r.source_lineage}</small>}
                              </div>
                              {!closed &&
                                ['Sale', 'Return'].includes(r.transaction_type) &&
                                ['admin', 'analyst', 'finance', 'it'].includes(me?.role ?? '') &&
                                (!isUnknownProductCase ||
                                  (productCodeState === 'present' &&
                                    !posCodeSuppressionConflict &&
                                    !posCodeSuppressionIncomplete &&
                                    !posSourceCodeUnverified &&
                                    !mismatchedPosProduct)) && (
                                  <small className="act-sub" style={{ display: 'block' }}>
                                    <Link
                                      href={`/corrections/new?${new URLSearchParams({
                                        ...(isUnknownProductCase ? { kind: 'Item' } : {}),
                                        transaction_id: r.transaction_id,
                                        case_id: c.id,
                                      }).toString()}`}
                                      aria-label={`${isUnknownProductCase ? 'Propose Product correction' : 'Propose correction'} for ${r.source_record_id || r.transaction_id}`}
                                    >
                                      {isUnknownProductCase
                                        ? 'Propose Product correction'
                                        : 'Propose correction'}
                                    </Link>
                                  </small>
                                )}
                            </td>
                            <td
                              className="case-source-event"
                              data-mobile-label="Transaction · date"
                              data-mobile-order="2"
                            >
                              <b>{r.transaction_type}</b>
                              <small>{r.business_date}</small>
                              {(r.source_system === 'POS' || r.register_id || r.cashier_id) && (
                                <small>
                                  Register {r.register_id || 'not recorded'} · Cashier{' '}
                                  {r.cashier_id || 'not recorded'}
                                </small>
                              )}
                              {r.transaction_number && (
                                <small>Transaction number {r.transaction_number}</small>
                              )}
                            </td>
                            <td
                              className="case-source-event"
                              data-mobile-label="Source event"
                              data-mobile-order="3"
                            >
                              {when(r.event_timestamp)}
                            </td>
                            <td
                              className="num"
                              data-mobile-label="Amount · currency"
                              data-mobile-order="4"
                            >
                              {caseMoney(r.amount, r.currency)}
                            </td>
                            <td
                              className="case-source-payment"
                              data-mobile-label="References"
                              data-mobile-order="6"
                              data-mobile-wide="true"
                            >
                              {r.payment_reference && <div>Payment {r.payment_reference}</div>}
                              {r.original_reference && (
                                <div>Original Sale {r.original_reference}</div>
                              )}
                              {(r.settlement_reference || r.settlement_date) && (
                                <small>
                                  Settlement {r.settlement_reference || '—'}
                                  {r.settlement_date ? ` · ${r.settlement_date}` : ''}
                                </small>
                              )}
                              {!r.payment_reference &&
                                !r.original_reference &&
                                !r.settlement_reference &&
                                !r.settlement_date && <div>No reference</div>}
                            </td>
                            <td data-mobile-label="Reconciliation status" data-mobile-order="5">
                              <span
                                className={`badge badge-sm ${/match/i.test(r.reconciliation_status) && !/un/i.test(r.reconciliation_status) ? 'badge-success' : 'badge-warning'}`}
                              >
                                {statusLabel(String(r.reconciliation_status))}
                              </span>
                            </td>
                          </tr>
                          {['Sale', 'Return'].includes(r.transaction_type) && (
                            <tr
                              key={`${r.transaction_id}-detail`}
                              className="case-transaction-detail-row"
                            >
                              <td
                                colSpan={
                                  canProposeManualMatch && canUseSharedCaseOperations ? 7 : 6
                                }
                              >
                                <div className="case-transaction-details">
                                  <section
                                    aria-label={`Item lines for transaction ${r.transaction_id}`}
                                  >
                                    <h3>Item lines</h3>
                                    {(r.lines ?? []).length === 0 ? (
                                      <p>No item lines were received.</p>
                                    ) : (
                                      <div className="table-scroll">
                                        <table className="data-table">
                                          <thead>
                                            <tr>
                                              <th>Line</th>
                                              <th>Product</th>
                                              <th>Description</th>
                                              <th className="num">Qty</th>
                                              <th className="num">Unit price</th>
                                              <th className="num">Line amount</th>
                                              <th className="num">Tax</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {(r.lines ?? []).map((line) => (
                                              <tr key={`${r.transaction_id}-${line.line_no}`}>
                                                <td>{line.line_no}</td>
                                                <td>{line.item_code?.trim() || 'Not provided'}</td>
                                                <td>{line.description || '—'}</td>
                                                <td className="num">{line.quantity}</td>
                                                <td className="num">
                                                  {caseMoney(line.unit_price, r.currency)}
                                                </td>
                                                <td className="num">
                                                  {caseMoney(line.gross_amount, r.currency)}
                                                </td>
                                                <td className="num">
                                                  {line.tax_amount != null
                                                    ? caseMoney(line.tax_amount, r.currency)
                                                    : '—'}
                                                </td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      </div>
                                    )}
                                  </section>
                                  <section
                                    aria-label={`Tender rows for transaction ${r.transaction_id}`}
                                  >
                                    <h3>Tenders</h3>
                                    {(r.tenders ?? []).length === 0 ? (
                                      <p>No tender rows were received.</p>
                                    ) : (
                                      <div className="table-scroll">
                                        <table className="data-table">
                                          <thead>
                                            <tr>
                                              <th>Tender</th>
                                              <th>Reference</th>
                                              <th className="num">Amount</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {(r.tenders ?? []).map((tender, index) => (
                                              <tr key={`${r.transaction_id}-tender-${index}`}>
                                                <td>{tender.tender_type}</td>
                                                <td>{tender.reference || '—'}</td>
                                                <td className="num">
                                                  {caseMoney(tender.amount, r.currency)}
                                                </td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      </div>
                                    )}
                                  </section>
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
                {reconciliation.has_more && (
                  <div className="case-actions">
                    <Button
                      variant="secondary"
                      disabled={loadingMoreRecords}
                      onClick={loadMoreRecords}
                    >
                      {loadingMoreRecords ? 'Loading…' : 'Load more source records'}
                    </Button>
                  </div>
                )}
                {canProposeManualMatch && canUseSharedCaseOperations && (
                  <section className="case-manual" aria-label="Manual record match">
                    <h3>
                      Match records manually
                      {matchIds.length > 0 ? ` (${matchIds.length} selected)` : ''}
                    </h3>
                    <p className="hint">Select at least two records and explain why they match.</p>
                    <div className="cc-askrow">
                      <input
                        value={matchRationale}
                        onChange={(e) => setMatchRationale(e.target.value)}
                        placeholder="Why do these records match?"
                        aria-label="Manual match rationale"
                      />
                      <Button
                        disabled={busy || matchIds.length < 2 || !matchRationale.trim()}
                        onClick={proposeMatch}
                      >
                        Propose match
                      </Button>
                    </div>
                  </section>
                )}
              </>
            )}
          </Card>

          <Card className="case-section">
            <h2>Evidence</h2>
            {openEvidenceConflictCount > 0 && (
              <div className="case-evidence-conflicts" role="alert">
                <h3>Conflicting evidence needs an analyst decision</h3>
                <p>
                  Store Day closure remains complete. Resolve these source findings as part of the
                  audit review; they do not reopen or block the operational close.
                </p>
                {evidenceConflicts
                  .filter((conflict) => conflict.status === 'Open')
                  .map((conflict) => (
                    <section key={conflict.id}>
                      <h4>
                        {pretty(conflict.requirement)} · {genericAuditTerms(conflict.cause)}
                      </h4>
                      <div className="case-evidence-conflict-sides">
                        {(['left', 'right'] as const).map((side) => {
                          const finding = conflict[`${side}_evidence`] as Record<string, unknown>;
                          return (
                            <div key={side}>
                              <b>
                                {String(finding.producer ?? 'Evidence source')} ·{' '}
                                {pretty(String(finding.verdict ?? ''))}
                              </b>
                              <p>{String(finding.observation ?? '')}</p>
                              <small>
                                Cited:{' '}
                                {Array.isArray(finding.cited_ids)
                                  ? finding.cited_ids.join(', ')
                                  : 'None'}
                              </small>
                              {canResolveEvidenceConflict && (
                                <Button
                                  disabled={
                                    busy || (conflictReasons[conflict.id]?.trim().length ?? 0) < 10
                                  }
                                  onClick={() => resolveEvidenceConflict(conflict.id, side)}
                                >
                                  Select this finding
                                </Button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                      {canResolveEvidenceConflict && (
                        <Field label="Resolution rationale">
                          <textarea
                            value={conflictReasons[conflict.id] ?? ''}
                            onChange={(event) =>
                              setConflictReasons((current) => ({
                                ...current,
                                [conflict.id]: event.target.value,
                              }))
                            }
                            minLength={10}
                            placeholder="Explain which evidence is more reliable and why"
                          />
                        </Field>
                      )}
                    </section>
                  ))}
              </div>
            )}
            {productCatalogChecks.length > 0 && (
              <section className="case-evidence-subtable" aria-label="Product catalog checks">
                <h3>Product catalog checks</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Product code</th>
                        <th>Lookup result</th>
                        <th>Catalog snapshot</th>
                        <th>Sale-date history</th>
                        <th>Linked evidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {productCatalogChecks.map((check, index) => (
                        <tr key={`${check.itemCode}-${check.snapshotId ?? index}`}>
                          <td>{check.itemCode}</td>
                          <td>
                            {check.status === 'not_found_in_applied_snapshot'
                              ? 'Not found in applied snapshot'
                              : pretty(check.status)}
                          </td>
                          <td>
                            {check.catalogSource ? pretty(check.catalogSource) : 'Catalog'}
                            {check.catalogRevision != null
                              ? ` · revision ${check.catalogRevision}`
                              : ''}
                          </td>
                          <td>
                            {check.effectiveDateSupport === 'not_recorded'
                              ? 'History not recorded'
                              : check.effectiveDateSupport
                                ? pretty(check.effectiveDateSupport)
                                : 'Not provided'}
                          </td>
                          <td>
                            <ul className="case-evidence-linked-records">
                              {check.sourceRecordIds.map((sourceId) => (
                                <li key={sourceId}>Source record {sourceId}</li>
                              ))}
                              {check.transactionLineIds.map((lineId) => (
                                <li key={lineId}>Transaction line {lineId}</li>
                              ))}
                              {check.snapshotId && <li>Catalog snapshot {check.snapshotId}</li>}
                            </ul>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
            {productSourceChecks.length > 0 && (
              <section className="case-evidence-subtable" aria-label="POS source Product details">
                <h3>POS source Product details</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Source record</th>
                        <th>POS Product code</th>
                        <th>Product status</th>
                        <th>Status effect</th>
                        <th>Mapping</th>
                      </tr>
                    </thead>
                    <tbody>
                      {productSourceChecks.map((check, index) => (
                        <tr key={`${check.sourceRecordId ?? 'source'}-${index}`}>
                          <td>
                            {check.sourceRecordId
                              ? `${sourceLabel(check.sourceSystem ?? '')} · ${check.sourceRecordId}`
                              : 'Source record'}
                            {check.status ? (
                              <small className="case-evidence-subtable-meta">
                                Source status: {pretty(check.status)}
                              </small>
                            ) : null}
                            {check.truncated && (
                              <small className="case-evidence-subtable-meta">
                                Payload was truncated
                              </small>
                            )}
                          </td>
                          <td>
                            {check.productCode
                              ? humanizeCodesInText(check.productCode)
                              : 'No Product code field returned'}
                          </td>
                          <td>{check.itemStatus ? humanizeCodesInText(check.itemStatus) : '—'}</td>
                          <td>
                            {check.statusEffect ? humanizeCodesInText(check.statusEffect) : '—'}
                          </td>
                          <td>{check.mapping ? humanizeCodesInText(check.mapping) : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
            {latestEvidence.length === 0 ? (
              <p className="cc-empty">No source evidence has been retrieved for this case yet.</p>
            ) : (
              <div className="table-scroll">
                <table className="data-table case-evidence-table">
                  <thead>
                    <tr>
                      <th>Requirement</th>
                      <th>Status</th>
                      <th>Source</th>
                      <th>Last checked</th>
                      <th>Evidence details</th>
                      <th>Next step</th>
                    </tr>
                  </thead>
                  <tbody>
                    {latestEvidence.map((e) => (
                      <tr key={e.id}>
                        <td
                          className="font-medium"
                          data-mobile-label="Requirement"
                          data-mobile-order="1"
                        >
                          {(() => {
                            const summary = conciseEvidenceRequirement(e.evidence_type);
                            const requirement = /\b[A-Z0-9]+(?:[-_][A-Z0-9]+)+\b/.test(
                              e.evidence_type
                            )
                              ? e.evidence_type
                              : pretty(e.evidence_type);
                            return (
                              <div className="case-evidence-requirement">
                                {summary && <b>{summary}</b>}
                                {requirement !== summary && <p>{requirement}</p>}
                              </div>
                            );
                          })()}
                        </td>
                        <td data-mobile-label="Status" data-mobile-order="2">
                          <span className={`badge badge-sm ${evidenceTone(e.status)}`}>
                            {statusLabel(String(e.status))}
                          </span>
                          {e.status === 'Stale' && e.stale_reason && (
                            <small className="hint case-evidence-stale-reason">
                              {e.stale_reason}
                            </small>
                          )}
                        </td>
                        <td data-mobile-label="Source" data-mobile-order="3">
                          {sourceLabel(e.source_system)}
                        </td>
                        <td
                          className="nowrap"
                          data-mobile-label="Last checked"
                          data-mobile-order="4"
                        >
                          {when(e.retrieved_at)}
                        </td>
                        <td
                          data-mobile-label="Linked source records"
                          data-mobile-order="5"
                          data-mobile-wide="true"
                        >
                          <small className="hint case-evidence-detail-label">
                            Linked source records
                          </small>
                          {e.source_record_ids.length > 0 ? (
                            <ul className="case-evidence-linked-records">
                              {e.source_record_ids.map((recordId) => {
                                const transactionLink = evidenceTransactionLink(
                                  e.evidence_type,
                                  recordId
                                );
                                const displayId = transactionLink?.displayId ?? recordId;
                                return (
                                  <li key={recordId}>
                                    {transactionLink ? (
                                      <Link
                                        href={`/transactions/${encodeURIComponent(transactionLink.transactionId)}#source-record`}
                                        aria-label={`Open linked source record ${displayId}`}
                                      >
                                        {displayId}
                                      </Link>
                                    ) : (
                                      <code>{displayId}</code>
                                    )}
                                    <small>
                                      {transactionLink?.summary ??
                                        evidenceSourceRecordSummary(e.evidence_type, recordId)}
                                    </small>
                                  </li>
                                );
                              })}
                            </ul>
                          ) : (
                            <span className="hint">None linked</span>
                          )}
                          {e.reason && e.evidence_type !== 'Corrected detail recheck' && (
                            <small className="hint case-evidence-stale-reason">
                              {genericAuditTerms(e.reason)}
                            </small>
                          )}
                          {e.recheck_summary?.all_linked_transactions_passed && (
                            <section
                              className="case-evidence-recheck"
                              aria-label="Corrected detail recheck outcome"
                            >
                              <b>Recheck outcome</b>
                              <span>
                                {plural(
                                  e.recheck_summary.transactions_checked,
                                  'linked transaction'
                                )}{' '}
                                passed
                                {e.recheck_summary.error_code === 'SKU_NOT_FOUND'
                                  ? ' Product'
                                  : ' detail'}{' '}
                                validation.
                              </span>
                              {!!e.recheck_summary.product_codes_checked?.length && (
                                <span>
                                  Products checked:{' '}
                                  {e.recheck_summary.product_codes_checked.join(', ')}
                                </span>
                              )}
                              {e.recheck_summary.store_day_audit_version != null && (
                                <span>
                                  Current Store Day totals version{' '}
                                  {e.recheck_summary.store_day_audit_version}
                                </span>
                              )}
                              {(e.reviewer_rationale || e.reason) && (
                                <span>
                                  Finance review rationale:{' '}
                                  {genericAuditTerms(e.reviewer_rationale || e.reason || '')}
                                </span>
                              )}
                            </section>
                          )}
                        </td>
                        <td
                          data-mobile-label={
                            e.status === 'Unavailable' || e.status === 'Partial'
                              ? 'Action'
                              : undefined
                          }
                          data-mobile-order="6"
                          data-mobile-wide="true"
                        >
                          {closed &&
                          productCorrectionRechecked &&
                          evidenceTypeKey(e.evidence_type).includes('product') ? (
                            <small className="hint">
                              Product issue resolved by the approved correction and audit recheck.
                            </small>
                          ) : closed &&
                            tenderCorrectionRechecked &&
                            /tender|payment/.test(evidenceTypeKey(e.evidence_type)) ? (
                            <small className="hint">
                              Tender issue resolved by the approved correction and audit recheck;
                              original source evidence remains unavailable.
                            </small>
                          ) : e.next_action ? (
                            <small className="hint case-evidence-stale-reason">
                              {genericAuditTerms(e.next_action)}
                            </small>
                          ) : e.status === 'Unavailable' ? (
                            <small className="hint">
                              {evidenceTypeKey(e.evidence_type).includes('product')
                                ? 'After Product data sync, recheck.'
                                : evidenceTypeKey(e.evidence_type).includes('transaction')
                                  ? 'After the transaction arrives, recheck.'
                                  : 'Recheck once source data is available.'}
                            </small>
                          ) : e.status === 'Stale' ? (
                            <small className="hint">Refresh before deciding.</small>
                          ) : null}
                          {e.status === 'Partial' && !closed && !e.next_action && (
                            <small className="hint">
                              Narrow the source search before deciding.
                            </small>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {evidenceObservations.length > 0 && (
              <section className="case-evidence-subtable" aria-label="Agent observations">
                <h3>Agent observations</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Evidence</th>
                        <th>Verdict</th>
                        <th>Cause</th>
                        <th>Observation</th>
                        <th>Agents</th>
                        <th>Cited records</th>
                      </tr>
                    </thead>
                    <tbody>
                      {evidenceObservations.map((finding, index) => (
                        <tr
                          key={`${finding.evidenceTypes.join('|')}-${finding.producer}-${finding.cause}-${index}`}
                        >
                          <td>
                            {agentObservationEvidenceTypes(finding, timeline)
                              .map(pretty)
                              .join(' · ')}
                          </td>
                          <td>{pretty(finding.verdict)}</td>
                          <td>{genericAuditTerms(finding.cause)}</td>
                          <td className="case-evidence-observation">
                            {humanizeCodesInText(
                              finding.producers.length > 1
                                ? conciseAgentObservation(finding.observation)
                                : finding.observation
                            )}
                          </td>
                          <td>
                            {finding.producers.map(evidenceAgentLabel).join(' · ')}
                            {finding.producers.length > 1 && (
                              <small className="case-observation-meta">
                                {finding.producers.length} agents share this verdict; full rationale
                                is in Activity &amp; notes.
                              </small>
                            )}
                          </td>
                          <td>
                            <ul className="case-evidence-linked-records">
                              {evidenceCitationRows(finding).map(
                                ({ recordId, transactionLink, displayId }) => {
                                  return (
                                    <li key={recordId}>
                                      {transactionLink ? (
                                        <Link
                                          href={`/transactions/${encodeURIComponent(transactionLink.transactionId)}#source-record`}
                                        >
                                          {displayId}
                                        </Link>
                                      ) : (
                                        <code>{displayId}</code>
                                      )}
                                      <small>
                                        {transactionLink?.summary ??
                                          'Source record; no transaction link.'}
                                      </small>
                                    </li>
                                  );
                                }
                              )}
                            </ul>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
            {evidenceDecisions.length > 0 && (
              <section className="case-evidence-subtable" aria-label="Evidence decisions">
                <h3>Evidence decisions</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Source record</th>
                        <th>Source context</th>
                        <th>Decision</th>
                        <th>Reviewed by · time</th>
                        <th>Rationale</th>
                      </tr>
                    </thead>
                    <tbody>
                      {evidenceDecisions.map((decision) => (
                        <tr key={decision.source_record_id}>
                          <td>
                            {decision.transaction_id ? (
                              <Link
                                href={`/transactions/${encodeURIComponent(decision.transaction_id)}`}
                              >
                                {decision.source_record_id}
                              </Link>
                            ) : (
                              decision.source_record_id
                            )}
                          </td>
                          <td>
                            <ul className="case-evidence-linked-records">
                              {decision.source_type && (
                                <li>Source: {sourceLabel(decision.source_type)}</li>
                              )}
                              {decision.payment_reference && (
                                <li>Payment: {decision.payment_reference}</li>
                              )}
                              {decision.authority_check && (
                                <li>Authority: {pretty(decision.authority_check)}</li>
                              )}
                              {!decision.source_type &&
                                !decision.payment_reference &&
                                !decision.authority_check && <li>No additional source details</li>}
                            </ul>
                          </td>
                          <td>
                            {decision.decision_type || 'Manual reconciliation'}
                            {decision.decision && (
                              <small className="case-observation-meta">{decision.decision}</small>
                            )}
                          </td>
                          <td>
                            {decision.actor || 'Unknown reviewer'}
                            {decision.decided_at && (
                              <small className="case-observation-meta">
                                {when(decision.decided_at)}
                              </small>
                            )}
                          </td>
                          <td className="case-evidence-observation">
                            {decision.rationale || 'No rationale recorded'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
            {evidenceHasMore && (
              <div className="case-actions">
                <Button
                  variant="secondary"
                  disabled={loadingMoreEvidence}
                  onClick={loadMoreEvidence}
                >
                  {loadingMoreEvidence ? 'Loading…' : 'Load more evidence'}
                </Button>
                <span className="hint">
                  More evidence snapshots may include additional requirements.
                </span>
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === 'activity' && (
        <div className="case-panel case-two case-activity">
          <Card className="case-section">
            <h2>Timeline</h2>
            {specialistConflicts.length > 0 && (
              <Alert tone="warning">
                Conflicting findings: {specialistConflicts.map((item) => item.cause).join(', ')}.
                Review cited evidence before deciding.
              </Alert>
            )}
            {specialistInconclusive.length > 0 && specialistConflicts.length === 0 && (
              <Alert tone="warning">
                Some findings are inconclusive. Review cited evidence and check the source records.
              </Alert>
            )}
            {isUnknownProductCase &&
              (agentProductCodeMismatch || mismatchedPosProduct || posSourceCodeUnverified) && (
                <Alert tone="warning">
                  {agentProductCodeMismatch || mismatchedPosProduct ? (
                    <>
                      Current evidence conflicts with the historical Product finding. POS source
                      code{' '}
                      <b>
                        {agentProductCodeMismatch?.source_product_code ??
                          mismatchedPosProduct?.productCode}
                      </b>{' '}
                      differs from transaction Product code{' '}
                      <b>
                        {agentProductCodeMismatch?.normalized_product_code ?? reportedProductCode}
                      </b>
                      . Treat Product absence as unverified; confirm the receipt and approved
                      mapping, then rerun the investigation before choosing a remedy.
                    </>
                  ) : (
                    <>
                      Product status is unverified for transaction Product code{' '}
                      <b>{reportedProductCode}</b>. Review the linked POS record and rerun before
                      choosing a remedy.
                    </>
                  )}
                </Alert>
              )}
            {visibleTimeline.length === 0 ? (
              <p className="cc-empty">No case events recorded.</p>
            ) : (
              <ol className="case-timeline case-timeline-rail" aria-label="Case activity timeline">
                {visibleTimeline.map((ev) => {
                  const activity = ev.specialist_activity;
                  const currentProductEvidenceIncomplete =
                    isUnknownProductCase &&
                    (agentProductCodeMismatch || mismatchedPosProduct || posSourceCodeUnverified);
                  const historicalProductAbsenceUnverified =
                    currentProductEvidenceIncomplete &&
                    activity?.kind === 'evidence_fallback' &&
                    activity.hypotheses.some(
                      (hypothesis) =>
                        [
                          'Product code absent from applied Product snapshot',
                          'Product missing from the Product table',
                        ].includes(hypothesis.cause) &&
                        hypothesis.verdict.toLocaleLowerCase() === 'supported'
                    );
                  return (
                    <li key={ev.id}>
                      <time>{when(ev.created_at)}</time>
                      <div>
                        <b>{caseTimelineEventTitle(ev)}</b>
                        <p>{caseTimelineEventDescription(ev)}</p>
                        {ev.agent_run_id && agentRunLabels.has(ev.agent_run_id) && (
                          <small className="case-agent-run-label">
                            {agentRunLabels.get(ev.agent_run_id)}
                          </small>
                        )}
                        <small>
                          {actorLabel(ev.actor)} · #{ev.seq}
                        </small>
                        {ev.action_detail?.kind === 'duplicate_exclusion' && (
                          <div
                            className="case-agent-detail"
                            aria-label="Duplicate resolution evidence"
                          >
                            <b>Why the copy was excluded</b>
                            <div className="table-scroll">
                              <table className="data-table">
                                <thead>
                                  <tr>
                                    <th scope="col">Transaction</th>
                                    <th scope="col">Outcome</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  <tr>
                                    <td>
                                      <Link
                                        href={`/transactions/${encodeURIComponent(ev.action_detail.excluded_transaction_id)}`}
                                      >
                                        {ev.action_detail.excluded_transaction_id}
                                      </Link>
                                    </td>
                                    <td>Copy excluded from Store Day totals</td>
                                  </tr>
                                  <tr>
                                    <td>
                                      <Link
                                        href={`/transactions/${encodeURIComponent(ev.action_detail.retained_transaction_id)}`}
                                      >
                                        {ev.action_detail.retained_transaction_id}
                                      </Link>
                                    </td>
                                    <td>Original retained</td>
                                  </tr>
                                </tbody>
                              </table>
                            </div>
                            <p>
                              Exact match confirmed across {ev.action_detail.match_basis.length}{' '}
                              fingerprint checks. Open either transaction to review its source and
                              line details.
                            </p>
                            <div className="table-scroll">
                              <table
                                className="data-table"
                                aria-label="Duplicate fingerprint checks"
                              >
                                <thead>
                                  <tr>
                                    <th scope="col">Fingerprint check</th>
                                    <th scope="col">Result</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {ev.action_detail.match_basis.map((check) => (
                                    <tr key={check}>
                                      <td>{check}</td>
                                      <td>Matched</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        )}
                        {ev.specialist_activity?.kind === 'routing_plan' && (
                          <div className="case-agent-detail case-agent-review">
                            <b>Review plan · {ev.specialist_activity.selected.length} assigned</b>
                            {ev.specialist_activity.selected.length === 0 ? (
                              <p>No specialist assigned.</p>
                            ) : (
                              <ul>
                                {ev.specialist_activity.selected.map((item) => (
                                  <li key={`${item.specialist}-${item.exception_types.join('-')}`}>
                                    {specialistDisplayName(item.specialist)} ·{' '}
                                    {specialistStatusLabel(item.status)} ·{' '}
                                    {item.exception_types.map(pretty).join(', ')}
                                  </li>
                                ))}
                              </ul>
                            )}
                            {specialistPlanGuidance(ev.specialist_activity.selected).map(
                              (guidance) => (
                                <p key={guidance}>{guidance}</p>
                              )
                            )}
                            {ev.specialist_activity.deferred_exception_types.length > 0 && (
                              <p>
                                Lead investigator:{' '}
                                {ev.specialist_activity.deferred_exception_types
                                  .map(pretty)
                                  .join(', ')}
                              </p>
                            )}
                            {ev.specialist_activity.deferred_specialist_reviews.length > 0 && (
                              <p>
                                Lead investigator co-review:{' '}
                                {ev.specialist_activity.deferred_specialist_reviews
                                  .map(
                                    (item) =>
                                      `${specialistDisplayName(item.specialist)} (${item.exception_types.map(pretty).join(', ')})`
                                  )
                                  .join('; ')}
                              </p>
                            )}
                          </div>
                        )}
                        {(ev.specialist_activity?.kind === 'specialist_run' ||
                          ev.specialist_activity?.kind === 'agent_run' ||
                          ev.specialist_activity?.kind === 'evidence_fallback') && (
                          <div className="case-agent-review">
                            <b>
                              {ev.specialist_activity.kind === 'evidence_fallback'
                                ? 'Evidence recheck'
                                : specialistDisplayName(ev.specialist_activity.specialist)}{' '}
                              · {ev.specialist_activity.status}
                              {historicalProductAbsenceUnverified
                                ? ' · historical, needs recheck'
                                : ''}
                            </b>
                            <p>
                              {historicalProductAbsenceUnverified
                                ? 'This run marked Product absence as supported, but it did not verify the linked POS code against the transaction line. Current status is unverified; review the source record and rerun the investigation.'
                                : agentRunSummary(
                                    ev.specialist_activity.summary,
                                    ev.specialist_activity.status,
                                    ev.specialist_activity.hypotheses,
                                    ev.specialist_activity.failure_summary
                                  )}
                            </p>
                            {((ev.specialist_activity.steps?.length ?? 0) > 0 ||
                              (ev.specialist_activity.provider_attempts?.length ?? 0) > 0 ||
                              (ev.specialist_activity.provider_retries?.length ?? 0) > 0 ||
                              (ev.specialist_activity.failed_steps?.length ?? 0) > 0 ||
                              ev.specialist_activity.exception_types.length > 0 ||
                              ev.specialist_activity.hypotheses.length > 0 ||
                              ev.specialist_activity.contradictions.length > 0) && (
                              <div className="case-agent-detail">
                                {(() => {
                                  const activity = ev.specialist_activity;
                                  if (activity.provider_attempts?.length) {
                                    return (
                                      <section aria-label="Provider attempts">
                                        <b>Provider attempts</b>
                                        <ul>
                                          {activity.provider_attempts.map((attempt, index) => (
                                            <li key={`${attempt.provider}-${index}`}>
                                              {pretty(attempt.provider)} ·{' '}
                                              {attempt.result_returned
                                                ? 'findings returned'
                                                : attempt.failure_summary
                                                  ? 'failed before findings'
                                                  : 'no conclusion'}{' '}
                                              · {attempt.tool_calls} tool calls
                                              {attempt.failure_summary
                                                ? ` · ${attempt.failure_summary}`
                                                : ''}
                                            </li>
                                          ))}
                                        </ul>
                                      </section>
                                    );
                                  }
                                  return null;
                                })()}
                                {ev.specialist_activity.provider_retries?.length ? (
                                  <section aria-label="Provider retries">
                                    <b>Rate limit retries</b>
                                    <ul>
                                      {ev.specialist_activity.provider_retries.map(
                                        (retry, index) => (
                                          <li key={`${retry.turn}-${retry.retry}-${index}`}>
                                            {retry.provider
                                              ? `${retry.provider === 'claude-agent-sdk' ? 'Claude Agent SDK' : retry.provider === 'messages-api' ? 'Messages API' : pretty(retry.provider)}: `
                                              : ''}
                                            Turn {retry.turn}: retried once after{' '}
                                            {retry.wait_seconds} second
                                            {retry.wait_seconds === 1 ? '' : 's'}.
                                          </li>
                                        )
                                      )}
                                    </ul>
                                  </section>
                                ) : null}
                                {(() => {
                                  const activity = ev.specialist_activity;
                                  if (!activity.steps?.length) return null;
                                  const outcomes =
                                    activity.step_statuses?.length === activity.steps.length
                                      ? activity.step_statuses
                                      : undefined;
                                  const missingRecordCounts = outcomes
                                    ? hasMissingAgentRecordCounts(outcomes)
                                    : false;
                                  const lookupScope = outcomes
                                    ? sharedAgentLookupScope(outcomes)
                                    : null;
                                  const runs = groupConsecutiveAgentSteps(activity.steps, outcomes);
                                  return (
                                    <div>
                                      <b>
                                        {activity.kind === 'evidence_fallback'
                                          ? 'Evidence checks'
                                          : 'Checks performed'}
                                      </b>
                                      {!outcomes && (
                                        <p className="hint">
                                          Result details were not recorded for this run.
                                        </p>
                                      )}
                                      {outcomes && missingRecordCounts && (
                                        <p className="hint">
                                          Record counts are unavailable for some checks in this run.
                                        </p>
                                      )}
                                      {lookupScope && (
                                        <small className="case-agent-observation">
                                          Lookup scope: {humanizeCodesInText(lookupScope)}
                                        </small>
                                      )}
                                      <div className="case-agent-steps-wrap">
                                        <table className="case-agent-steps">
                                          <thead>
                                            <tr>
                                              <th scope="col">Check</th>
                                              <th scope="col">Result</th>
                                              <th scope="col" className="num records">
                                                Records
                                              </th>
                                              <th scope="col" className="num">
                                                Calls
                                              </th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {runs.map(({ step, count, firstIndex }) => {
                                              const outcome = outcomes?.[firstIndex];
                                              const outcomeView = agentStepOutcome(outcome);
                                              const skippedReason =
                                                outcome?.status.toLowerCase() === 'not_applicable'
                                                  ? outcome.input_summary
                                                      ?.replace(/^skipped:\s*/i, '')
                                                      .trim()
                                                  : '';
                                              const inputDetail = agentLookupInputDetail(
                                                outcome?.input_summary,
                                                lookupScope
                                              );
                                              return (
                                                <tr key={`${step}-${firstIndex}`}>
                                                  <td>
                                                    {agentStepLabel(step)}
                                                    {skippedReason && (
                                                      <small className="case-agent-observation">
                                                        Skipped:{' '}
                                                        {humanizeCodesInText(skippedReason)}
                                                      </small>
                                                    )}
                                                    {inputDetail && (
                                                      <small className="case-agent-observation">
                                                        {humanizeCodesInText(inputDetail)}
                                                      </small>
                                                    )}
                                                    {outcome?.observation?.items?.map((item) => (
                                                      <small
                                                        className="case-agent-observation"
                                                        key={`${item.item_code}-${item.catalog_reference_id ?? 'catalog'}`}
                                                      >
                                                        <b>{item.item_code}</b>
                                                        {item.name ? ` · ${item.name}` : ''}
                                                        {` · ${pretty(item.status)}`}
                                                        {item.updated_at
                                                          ? ` · Updated ${when(item.updated_at)}`
                                                          : ''}
                                                        {item.updated_after_case_detection === true
                                                          ? ' · after the case was raised'
                                                          : item.updated_after_case_detection ===
                                                              false
                                                            ? ' · at or before the case was raised'
                                                            : ''}
                                                        {item.effective_date_support ===
                                                        'not_recorded'
                                                          ? ' · effective-date history not recorded'
                                                          : ''}
                                                      </small>
                                                    ))}
                                                    {outcome?.tool === 'lookup_store_references' &&
                                                      outcome.observation?.transactions?.map(
                                                        (transaction) => (
                                                          <small
                                                            className="case-agent-observation"
                                                            key={`${transaction.transaction_id ?? 'transaction'}-${transaction.source_record_id ?? 'source'}`}
                                                          >
                                                            {storeReferenceLookupSummary(
                                                              transaction
                                                            )}
                                                          </small>
                                                        )
                                                      )}
                                                    {outcome?.tool ===
                                                      'lookup_register_cashier_references' &&
                                                      outcome.observation?.transactions?.map(
                                                        (transaction) => (
                                                          <small
                                                            className="case-agent-observation"
                                                            key={`${transaction.transaction_id ?? 'transaction'}-operator-references`}
                                                          >
                                                            {registerCashierLookupSummary(
                                                              transaction
                                                            )}
                                                          </small>
                                                        )
                                                      )}
                                                    {outcome?.tool === 'lookup_tender_references' &&
                                                      (outcome.observation?.tender_types?.length ? (
                                                        outcome.observation.tender_types.map(
                                                          (tender) => (
                                                            <small
                                                              className="case-agent-observation"
                                                              key={`${tender.tender_type ?? 'tender'}-${tender.reference_id ?? tender.status ?? 'status'}`}
                                                            >
                                                              {tenderReferenceLookupSummary(tender)}
                                                            </small>
                                                          )
                                                        )
                                                      ) : outcome.observation?.note ? (
                                                        <small className="case-agent-observation">
                                                          {humanizeCodesInText(
                                                            outcome.observation.note
                                                          )}
                                                        </small>
                                                      ) : null)}
                                                    {outcome?.tool ===
                                                      'lookup_tax_code_references' &&
                                                      (outcome.observation?.tax_codes?.length ? (
                                                        outcome.observation.tax_codes.map((tax) => (
                                                          <small
                                                            className="case-agent-observation"
                                                            key={`${tax.tax_code ?? 'tax'}-${tax.reference_id ?? tax.status ?? 'status'}`}
                                                          >
                                                            {taxReferenceLookupSummary(tax)}
                                                          </small>
                                                        ))
                                                      ) : outcome.observation?.note ? (
                                                        <small className="case-agent-observation">
                                                          {humanizeCodesInText(
                                                            outcome.observation.note
                                                          )}
                                                        </small>
                                                      ) : null)}
                                                    {outcome?.tool === 'list_transaction_details' &&
                                                      outcome.observation &&
                                                      transactionDetailLookupSummaries(
                                                        outcome.observation
                                                      ).map((summary, index) => (
                                                        <small
                                                          className="case-agent-observation"
                                                          key={`transaction-detail-${index}`}
                                                        >
                                                          {summary}
                                                        </small>
                                                      ))}
                                                    {outcome?.observation?.source_context && (
                                                      <small
                                                        className="case-agent-observation"
                                                        aria-label="Source record evidence"
                                                      >
                                                        {outcome.observation.source_system
                                                          ? `${pretty(outcome.observation.source_system)} source`
                                                          : 'Source record'}
                                                        {Object.entries(
                                                          outcome.observation.source_context
                                                        )
                                                          .filter(([, value]) => value != null)
                                                          .map(
                                                            ([field, value]) =>
                                                              ` · ${sourceContextFieldLabel(field)}: ${humanizeCodesInText(String(value))}`
                                                          )
                                                          .join('')}
                                                      </small>
                                                    )}
                                                  </td>
                                                  <td>
                                                    <Badge
                                                      variant={outcomeView.variant}
                                                      size="sm"
                                                      title={
                                                        outcome?.status.toLowerCase() ===
                                                          'completed' &&
                                                        outcome.records_returned === 0
                                                          ? 'The lookup completed and returned no matching records.'
                                                          : undefined
                                                      }
                                                    >
                                                      {outcomeView.label}
                                                    </Badge>
                                                    {outcome?.truncated && (
                                                      <Badge variant="warning" size="sm">
                                                        Sample truncated
                                                      </Badge>
                                                    )}
                                                  </td>
                                                  <td className="num records">
                                                    {typeof outcome?.records_returned ===
                                                    'number' ? (
                                                      outcome.records_returned
                                                    ) : (
                                                      <span title="Not recorded">—</span>
                                                    )}
                                                  </td>
                                                  <td className="num">
                                                    {outcome?.status.toLowerCase() ===
                                                    'not_applicable'
                                                      ? 0
                                                      : count}
                                                  </td>
                                                </tr>
                                              );
                                            })}
                                          </tbody>
                                        </table>
                                      </div>
                                      {outcomes?.map((outcome, index) => {
                                        const context =
                                          outcome.observation?.configured_transaction_rule_context;
                                        const refundActivity = outcome.observation?.refund_activity;
                                        return context || refundActivity ? (
                                          <div key={`evidence-context-${index}`}>
                                            {context && (
                                              <TransactionRuleContext context={context} />
                                            )}
                                            {refundActivity && (
                                              <RefundActivityContext context={refundActivity} />
                                            )}
                                          </div>
                                        ) : null;
                                      })}
                                    </div>
                                  );
                                })()}
                                {(ev.specialist_activity.failed_steps?.length ?? 0) > 0 && (
                                  <p>
                                    Unavailable evidence:{' '}
                                    {ev.specialist_activity.failed_steps?.map(pretty).join(', ')}.
                                  </p>
                                )}
                                {ev.specialist_activity.exception_types.length > 0 && (
                                  <small>
                                    Scope:{' '}
                                    {ev.specialist_activity.exception_types
                                      .map(codeLabel)
                                      .join(', ')}
                                  </small>
                                )}
                                {ev.specialist_activity.hypotheses.length > 0 && (
                                  <ul>
                                    {ev.specialist_activity.hypotheses.map((hypothesis, index) => (
                                      <li key={`${hypothesis.cause}-${index}`}>
                                        <Badge
                                          variant={
                                            historicalProductAbsenceUnverified &&
                                            [
                                              'Product code absent from applied Product snapshot',
                                              'Product missing from the Product table',
                                            ].includes(hypothesis.cause) &&
                                            hypothesis.verdict.toLocaleLowerCase() === 'supported'
                                              ? 'warning'
                                              : findingVariant(hypothesis.verdict)
                                          }
                                          size="sm"
                                        >
                                          {historicalProductAbsenceUnverified &&
                                          [
                                            'Product code absent from applied Product snapshot',
                                            'Product missing from the Product table',
                                          ].includes(hypothesis.cause) &&
                                          hypothesis.verdict.toLocaleLowerCase() === 'supported'
                                            ? 'Historical: supported'
                                            : pretty(hypothesis.verdict)}
                                        </Badge>{' '}
                                        <b>{genericAuditTerms(hypothesis.cause)}</b>:{' '}
                                        {humanizeCodesInText(hypothesis.reasoning)}
                                        {hypothesis.cited_ids.length > 0 && (
                                          <small>
                                            {' Evidence IDs: '}
                                            {hypothesis.cited_ids.map((recordId, citedIndex) => {
                                              const transactionLink = evidenceTransactionLink(
                                                null,
                                                recordId
                                              );
                                              return (
                                                <Fragment key={recordId}>
                                                  {citedIndex > 0 && ', '}
                                                  {transactionLink ? (
                                                    <Link
                                                      href={`/transactions/${encodeURIComponent(transactionLink.transactionId)}#source-record`}
                                                      aria-label={`Open cited record ${recordId}`}
                                                    >
                                                      {recordId}
                                                    </Link>
                                                  ) : (
                                                    <Link
                                                      href="#records"
                                                      aria-label={`Open cited evidence ${recordId}`}
                                                      onClick={() => pickTab('records')}
                                                    >
                                                      {recordId}
                                                    </Link>
                                                  )}
                                                </Fragment>
                                              );
                                            })}
                                            .
                                          </small>
                                        )}
                                      </li>
                                    ))}
                                  </ul>
                                )}
                                {ev.specialist_activity.contradictions.length > 0 && (
                                  <p>
                                    Contradictions:{' '}
                                    {humanizeCodesInText(
                                      ev.specialist_activity.contradictions.join('; ')
                                    )}
                                  </p>
                                )}
                              </div>
                            )}
                            {ev.specialist_activity.missing_evidence.length > 0 && (
                              <div className="case-agent-evidence-gaps">
                                <b>Source data gaps</b>
                                {ev.specialist_activity.missing_evidence.map((gap, index) => {
                                  const fullRequirement = genericAuditTerms(gap);
                                  const summary = conciseEvidenceRequirement(gap);
                                  return (
                                    <div
                                      className="case-agent-evidence-gap"
                                      key={`${gap}-${index}`}
                                    >
                                      <div className="case-agent-evidence-label">
                                        <div className="case-evidence-requirement">
                                          <b>{summary ?? fullRequirement}</b>
                                        </div>
                                      </div>
                                    </div>
                                  );
                                })}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ol>
            )}
            {timelineHasMore && (
              <div className="case-actions">
                <Button
                  variant="secondary"
                  disabled={loadingMoreTimeline}
                  onClick={loadMoreTimeline}
                >
                  {loadingMoreTimeline ? 'Loading…' : 'Load older activity'}
                </Button>
              </div>
            )}
          </Card>

          <div className="case-stack">
            <Card className="case-section">
              <h2>Notes</h2>
              {canRunValidation && (
                <div className="cc-askrow">
                  <input
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') addNote();
                    }}
                    placeholder="Add an investigation note"
                    aria-label="Note"
                  />
                  <Button variant="primary" disabled={busy || !note.trim()} onClick={addNote}>
                    Add
                  </Button>
                </div>
              )}
              {collab.notes.length === 0 ? (
                <p className="cc-empty" style={{ marginTop: '.6rem' }}>
                  No notes yet.
                </p>
              ) : (
                collab.notes.map((n) => (
                  <div key={n.id} className="case-note">
                    <b>{n.author}</b>
                    <span>{when(n.created_at)}</span>
                    <p>{n.body}</p>
                  </div>
                ))
              )}
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
