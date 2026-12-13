import { describeValidationErrors } from './humanize';
import type { BadgeVariant } from '@/components/ui';

export interface Readiness {
  data_status?: string;
  data_status_detail?: string;
  ingest: {
    state: string;
    transactions: number;
    detail: string;
    day_close?: {
      state: string;
      events: number;
      markers: number;
      registers?: number;
      closed_registers?: number;
      markers_complete?: boolean;
      expected_register_ids?: string[];
      missing_register_ids?: string[];
      required?: boolean;
      expected_deliveries?: number | null;
      received_deliveries?: number;
      deliveries_complete?: boolean;
    };
  };
  source_boundary?: { ready: boolean; detail: string };
  audit: {
    state: string;
    audit_status?: string;
    overall_status?: string;
    open_cases: number;
    unexplained_variances: number;
    missing_transactions?: number;
    detail: string;
    audited?: boolean;
    retotal_blocker?: string | null;
  };
  export: { state: string; records: number; pending: number; acknowledged: number };
  ready_to_close: boolean;
  operational_close_ready?: boolean;
  operational_close_blockers?: string[];
}
export interface StoreDay {
  store_id: string;
  business_date: string;
  status: string;
  audit_version: number;
  totals_stale: boolean;
  closed_by?: string | null;
  readiness?: Readiness;
}
export interface Explanation {
  id: string;
  audit_version: number;
  rollup_key?: string | null;
  variance_amount: string;
  outcome: string;
  reason: string;
  case_id: string | null;
  correction_id: string | null;
  explained_by: string;
  created_at: string;
}
export interface Reopen {
  id: string;
  reopened_by: string;
  reopened_at: string;
  reason: string;
  closed_by: string | null;
  closed_at: string | null;
  audit_version: number | null;
}
export interface Total {
  id: string;
  name: string;
  code?: string | null;
  label?: string | null;
  display_description?: string | null;
  display_group?: number | null;
  category?: string | null;
  reporting_category?: string | null;
  corresponds_to_rtlog?: boolean | null;
  system_calculated?: boolean | null;
  required_by_system?: boolean | null;
  over_short_group?: string | null;
  over_short_operator?: string | null;
  level: string;
  dimension: string | null;
  rollup_key?: string | null;
  calculated_amount: string;
  declared_amount: string | null;
  variance_amount: string | null;
  comparison_status?: string | null;
  currency: string;
  outcome?: string | null;
  resolved?: boolean;
  tolerance?: {
    within_amount: string;
    case_amount: string;
    rule_id: string | null;
    total_name: string | null;
    location_trait: string | null;
  };
  explanation?: Explanation | null;
  data_quality?: string;
}

export function formatRollupKey(key?: string | null): string {
  if (!key) return '';
  try {
    return (JSON.parse(key) as [string, string, unknown][])
      .map(([realm, field, value]) => `${realm}.${field}: ${value ?? '—'}`)
      .join(' · ');
  } catch {
    return key;
  }
}
export interface DayCase {
  id: string;
  case_number: string;
  case_type: string;
  status: string;
  exposure: string;
  currency?: string | null;
}
export interface Closure {
  id: string;
  requested_by: string;
  evidence_basis: string;
  status: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_reason: string | null;
  created_at: string;
}
export interface StoreDayAgentStep {
  id: string;
  event_type: string;
  actor: string;
  step: string;
  outcome: string;
  occurred_at: string;
  audit_version: number | null;
  reason: string | null;
  source_boundary: string | null;
  rule_name: string | null;
  total_name: string | null;
  comparison: string | null;
  threshold: string | null;
  threshold_currency: string | null;
  dimensions: { dimension: string | null; observed: string; breached: boolean }[];
}
export interface EvidenceOverride {
  case_id: string;
  case_number: string;
  requirement: string;
  status: string;
  reason: string | null;
  financial_impact: string;
  currency?: string | null;
  requested_by: string | null;
  approved_by: string | null;
}
export interface HistoryItem {
  id: string;
  event_type: string;
  actor: string;
  description: string;
  created_at: string;
}

export const dayStatusVariant = (s: string): BadgeVariant =>
  s === 'Closed'
    ? 'success'
    : s === 'Pending'
      ? 'warning'
      : s === 'Rejected'
        ? 'error'
        : 'secondary';
export const storeDayStatusLabel = (status: string): string =>
  status === 'Closed' ? 'Operationally closed' : status;
export const apiError = (e: unknown, fallback: string): string => {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) return describeValidationErrors(detail) || fallback;
  if (detail && typeof detail === 'object') {
    const d = detail as { message?: unknown; errors?: unknown };
    if (typeof d.message === 'string') return d.message;
    if (Array.isArray(d.errors) && d.errors.length) return describeValidationErrors(d.errors);
  }
  return fallback;
};
export const dayPath = (d: { store_id: string; business_date: string }) =>
  `/store-days/${encodeURIComponent(d.store_id)}/${d.business_date}`;
export const dayApi = (d: { store_id: string; business_date: string }) =>
  `/api/store-days/${d.store_id}/${d.business_date}`;
export const dayKey = (d: { store_id: string; business_date: string }) =>
  `${d.store_id}|${d.business_date}`;

export type StoreDayReviewTab =
  'analysis' | 'closure' | 'cases' | 'errors' | 'io' | 'missing' | 'totals';

/** Route a plain-language Store Day blocker to the section that can resolve it. */
export function storeDayBlockerAction(reason: string): {
  label: string;
  tab: StoreDayReviewTab;
} {
  const lower = reason.toLowerCase();
  if (lower.includes('case')) return { label: 'Review cases', tab: 'cases' };
  if (lower.includes('transaction number gap')) {
    return { label: 'Review missing transactions', tab: 'missing' };
  }
  if (lower.includes('variance') || lower.includes('total') || lower.includes('stale')) {
    return { label: 'Review totals', tab: 'totals' };
  }
  if (lower.includes('error') || lower.includes('exception')) {
    return { label: 'Review audit errors', tab: 'errors' };
  }
  if (lower.includes('data') || lower.includes('feed') || lower.includes('day close')) {
    return { label: 'Review data', tab: 'analysis' };
  }
  if (lower.includes('export')) return { label: 'Review exports', tab: 'io' };
  return { label: 'Review closure', tab: 'closure' };
}

/** Readiness states that are done; anything else needs attention. */
const GOOD = new Set([
  'Complete',
  'Clean',
  'Final',
  'Exported',
  'Audited',
  'Sales Audit Complete',
  'Received',
]);
const NEUTRAL = new Set(['Not exported', 'In progress', 'Not totaled', 'Totaled', 'Not provided']);
export const readinessVariant = (state: string): BadgeVariant =>
  GOOD.has(state)
    ? 'success'
    : NEUTRAL.has(state)
      ? 'secondary'
      : state === 'Incomplete' ||
          state === 'Needs attention' ||
          state === 'Control variance' ||
          state === 'Audit Failed' ||
          state === 'Audit failed'
        ? 'error'
        : 'warning';
export const outcomeVariant = (
  outcome: string | null | undefined,
  resolved?: boolean
): BadgeVariant =>
  !outcome || outcome === 'Balanced' || outcome === 'Within tolerance'
    ? 'success'
    : resolved
      ? 'info'
      : outcome === 'Needs case'
        ? 'error'
        : 'warning';
export const qualityVariant = (q: string | undefined): BadgeVariant =>
  q === 'Final'
    ? 'success'
    : q === 'Partial'
      ? 'error'
      : q === 'Superseded'
        ? 'secondary'
        : 'warning';

/** What an expanded row of the Store Days list shows (GET .../brief). */
export interface StoreDayBrief {
  store_day: StoreDay;
  readiness: Readiness;
  blockers: string[];
  variances: {
    with_variance: number;
    unexplained: number;
    top_unexplained: {
      name: string;
      level: string;
      dimension: string | null;
      rollup_key?: string | null;
      variance: string;
      currency: string;
      outcome: string | null;
    }[];
  };
  cases: {
    open: number;
    top: {
      id: string;
      case_number: string;
      case_type: string;
      status: string;
      exposure: string;
      currency: string | null;
    }[];
  };
  registers_with_gaps: number;
}
