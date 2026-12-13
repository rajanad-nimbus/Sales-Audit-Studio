import axios from 'axios';
import { notifyDataChanged } from './sync';
import { currentUserPreferences, formatNumber } from './preferences';
import { describeValidationErrors } from './humanize';

export const api = axios.create({
  baseURL: process.env.NEXT_PUBLIC_API_URL,
  withCredentials: true,
});

api.interceptors.request.use((config) => {
  try {
    const as = localStorage.getItem('nimbus_impersonate');
    if (as) config.headers['X-Impersonate-Role'] = as;
  } catch {
    /* storage unavailable */
  }
  return config;
});

// Any successful write means other screens' numbers may be stale.
api.interceptors.response.use(
  (res) => {
    const m = (res.config.method ?? 'get').toLowerCase();
    if (m !== 'get' && !(res.config.url ?? '').includes('/api/chat')) notifyDataChanged();
    return res;
  },
  (error) => {
    // Validation errors arrive as a list of objects; screens show detail as text, so make it a sentence.
    const data = error?.response?.data;
    if (data && Array.isArray(data.detail)) {
      data.detail_items = data.detail;
      data.detail = describeValidationErrors(data.detail);
    }
    // The session ended while using the app: go back to sign in. (/api/me answering 401 is handled by the access guard.)
    const url: string = error?.config?.url ?? '';
    if (
      error?.response?.status === 401 &&
      typeof window !== 'undefined' &&
      !window.location.pathname.startsWith('/login') &&
      !url.includes('/api/me') &&
      !url.includes('/api/auth/logout')
    ) {
      try {
        sessionStorage.setItem('nimbus_next', window.location.pathname + window.location.search);
      } catch {
        /* ignore */
      }
      window.location.assign('/login');
    }
    return Promise.reject(error);
  }
);

export interface Case {
  id: string;
  case_number: string;
  status: string;
  case_type: string;
  business_date: string;
  store_id: string;
  currency: string | null;
  amount_needs_review: boolean;
  total_exception_amount: string;
  total_exposure: string;
  investigation_status: string;
  evidence_completeness: number;
  assigned_to: string | null;
  priority: string;
  sla_due_at: string | null;
  sla_state?: 'breached' | 'at_risk' | 'ok' | 'none';
  snoozed_until: string | null;
  created_at: string;
}

export interface NimbusException {
  id: string;
  case_id?: string;
  exception_type: string;
  exception_family: string;
  source_system: string;
  detection_rule_id: string;
  detection_rule_name?: string | null;
  balance_level?: string | null;
  balance_dimension?: string | null;
  exception_amount: string;
  estimated_exposure: string;
  severity: string;
  close_impact: string;
  status: string;
  override_authority?: 'Store' | 'HQ' | 'Both';
  override_reason?: string | null;
  override_requested_by?: string | null;
  override_requested_at?: string | null;
  override_approved_by?: string | null;
  override_approved_at?: string | null;
}

export interface Finding {
  id: string;
  investigation_id?: string;
  created_at?: string;
  conclusion: string;
  finding_type: string;
  confidence: string;
  supporting_rationale?: string;
}

export interface Recommendation {
  id: string;
  investigation_id?: string;
  disposition_type: string;
  action_class: string;
  expected_workflow: string;
  financial_impact: string;
  confidence: string;
  status: string;
}

export interface Decision {
  id: string;
  decision: string;
  decision_type: string;
  actor: string;
  authority_check: string;
  override_reason: string | null;
  created_at: string;
}

export interface ReconciliationRecord {
  transaction_id: string;
  source_system: string;
  source_record_id: string | null;
  source_record_key?: string | null;
  source_store_id?: string | null;
  source_register_id?: string | null;
  source_cashier_id?: string | null;
  transaction_type: string;
  transaction_number?: string | null;
  register_id?: string | null;
  cashier_id?: string | null;
  business_date: string;
  event_timestamp: string;
  amount: string;
  currency: string;
  payment_reference: string | null;
  original_reference?: string | null;
  settlement_reference: string | null;
  settlement_date: string;
  reconciliation_status: string;
  source_lineage: string;
  lines?: {
    line_no: number;
    item_code: string;
    description: string | null;
    quantity: string;
    unit_price: string;
    gross_amount: string;
    tax_code: string | null;
    tax_amount: string;
  }[];
  tenders?: { tender_type: string; amount: string; reference: string | null }[];
}

export interface ReconciliationDetail {
  linked: boolean;
  message: string;
  sources: string[];
  records: ReconciliationRecord[];
  has_more: boolean;
  next_cursor: { event_timestamp: string; transaction_id: string } | null;
}

export interface ManualMatchTransaction {
  id: string;
  source_lineage: string;
  transaction_type: string;
  amount: string;
  currency: string;
  payment_reference: string | null;
  settlement_reference: string | null;
  reconciliation_status: string;
}

export interface ManualMatch {
  id: string;
  transaction_ids: string[];
  transactions: ManualMatchTransaction[];
  source_totals: Record<string, number>;
  pos_processor_variance: number | null;
  match_type: string;
  status: string;
  rationale: string;
  proposed_by: string;
  reviewed_by: string | null;
  created_at: string;
}

export interface CaseDetail {
  case: Case;
  exceptions: NimbusException[];
  findings: Finding[];
  recommendations: Recommendation[];
  decisions: Decision[];
  required_evidence?: string[];
  truncated: Record<string, boolean>;
  next_cursor: Record<string, string | null>;
}

export interface AuditEvent {
  id: string;
  event_type: string;
  actor: string;
  object_type: string;
  case_id: string | null;
  action_description: string;
  created_at: string;
}

export const money = (v: string | number, currency = 'USD') =>
  formatNumber(Number(v), { style: 'currency', currency });

export const caseMoney = (v: string | number, currency: string | null | undefined) => {
  if (currency) return money(v, currency);
  const amount = Number(v);
  return amount === 0 ? '0' : `${formatNumber(amount)} (currency unknown)`;
};

export interface CurrencyAmount {
  currency: string | null;
  amount: string;
  exposure: string;
}

export const currencyBreakdown = (rows: CurrencyAmount[], field: 'amount' | 'exposure') =>
  rows.length
    ? rows.map((r) => caseMoney(r[field], r.currency)).join(' · ')
    : 'Multiple or unknown currencies';

export interface Workflow {
  id: string;
  case_id: string;
  workflow_type: string;
  state: string;
  current_step: string;
}

export interface Validation {
  id: string;
  case_id: string;
  workflow_id: string;
  status: string;
  validation_route?:
    | 'generic'
    | 'corrected_detail'
    | 'configured_total'
    | 'register_event_correction'
    | 'shopify_duplicate_review'
    | 'shopify_revision_review'
    | 'finance_waiver'
    | 'finance_review'
    | 'unmapped';
  validation_guidance?: string[];
  expected_observation: string;
  verification_result: string | null;
}

export interface ValidationCandidate {
  source_record_id: string;
  transaction_id: string | null;
  source_system: string;
  transaction_type: string;
  register_id?: string | null;
  transaction_number?: string | null;
  amount: string;
  currency: string;
  received_at: string;
  payment_reference: string | null;
  settlement_reference: string | null;
  manifest_declared_count?: number;
  shopify_order_count?: number;
  shopify_refund_count?: number | null;
  shopify_refund_total?: string | null;
}

export interface ValidationCandidatePage {
  items: ValidationCandidate[];
  has_more: boolean;
  next_cursor: { received_at: string; source_record_id: string } | null;
}

export interface PolicyEval {
  id: string;
  outcome: string;
  rule_version: string;
  reasons: { reasons: string[] };
}

export interface Connector {
  id: string;
  name: string;
  state: string;
  mode: string;
  last_error: string | null;
}

export interface ACRow {
  id: string;
  case_number: string;
  case_type: string;
  store_id: string;
  currency: string | null;
  amount_needs_review: boolean;
  business_date: string;
  status: string;
  priority: string;
  amount: string;
  exposure: string;
  evidence: number;
  investigation_status: string;
  assigned_to: string | null;
  sla_due_at: string | null;
  sla_state: 'breached' | 'at_risk' | 'ok' | 'none';
  snoozed_until: string | null;
  age_hours: number;
}
export interface BatchStatus {
  freshness: 'fresh' | 'stale' | 'never';
  data_as_of: string | null;
  hours_since_success?: number;
  last_success?: {
    finished_at: string;
    business_date: string;
    transactions_loaded: number;
    cases_created: number;
  } | null;
  last_failed?: boolean;
}
export const compact = (n: number) =>
  new Intl.NumberFormat(currentUserPreferences().locale, {
    notation: 'compact',
    maximumFractionDigits: 1,
  }).format(n);

export interface ExportDest {
  id: string;
  name: string;
  kind: 'webhook' | 'file';
  format: 'json' | 'csv' | 'flat' | 'xml';
  enabled: boolean;
  config: {
    url?: string;
    uar_usage_type?: 'Lottery' | 'Bank Deposit' | 'Money Order' | 'Credit Card';
  };
  target_application?: 'generic' | 'ReIM' | 'SalesAudit' | 'RMS' | 'SIM' | 'UAR';
  uar_usage_type?: 'Lottery' | 'Bank Deposit' | 'Money Order' | 'Credit Card';
}
export interface ExportBatchRow {
  id: string;
  destination: string;
  dataset: string;
  status: 'Pending' | 'Sent' | 'Acknowledged' | 'Failed' | 'Cancelled';
  record_count: number;
  payload_hash: string | null;
  created_by: string;
  created_at: string;
  sent_at: string | null;
  acked_at: string | null;
  response_code: number | null;
  response_ref: string | null;
  error: string | null;
  retries: number;
  backposted_count: number;
}
export interface AuditRow {
  seq: number;
  id: string;
  created_at: string;
  event_type: string;
  actor: string;
  object_type: string;
  object_id: string;
  case_id: string | null;
  description: string;
  hash: string;
  prev_hash: string | null;
}
export interface EvidenceItem {
  id: string;
  evidence_type: string;
  status: string;
  source_system: string;
  retrieved_at: string;
  source_record_ids: string[];
  source_details?: {
    source_record_id: string;
    transaction_id?: string;
    source_type?: string;
    payment_reference?: string;
    decision?: string;
    decision_type?: string;
    authority_check?: string;
    actor?: string;
    decided_at?: string;
    rationale?: string;
  }[];
  findings?: {
    cause: string;
    verdict: 'supported' | 'contradicted' | 'inconclusive';
    observation: string;
    cited_ids: string[];
    producer: string;
    model?: string;
  }[];
  reason?: string | null;
  reviewer_rationale?: string | null;
  next_action?: string | null;
  stale_reason?: string | null;
  stale_at?: string | null;
  recheck_summary?: {
    all_linked_transactions_passed: boolean;
    transactions_checked: number;
    error_code: string | null;
    store_day_audit_version: number | null;
    product_codes_checked?: string[];
  } | null;
}
export interface EvidenceConflict {
  id: string;
  investigation_id: string;
  requirement: string;
  conflict_type: string;
  cause: string;
  left_evidence: Record<string, unknown>;
  right_evidence: Record<string, unknown>;
  status: string;
  selected_side?: string | null;
  resolution_reason?: string | null;
  resolved_by?: string | null;
  resolved_at?: string | null;
  created_at: string;
}
export interface TimelineItem {
  id: string;
  seq: number;
  investigation_id?: string | null;
  agent_run_id?: string | null;
  event_type: string;
  actor: string;
  description: string;
  created_at: string;
  action_detail?:
    | {
        kind: 'duplicate_exclusion';
        excluded_transaction_id: string;
        retained_transaction_id: string;
        match_basis: string[];
      }
    | {
        kind: 'assignment_change';
        previous_owner: string | null;
        new_owner: string | null;
      }
    | null;
  specialist_activity?:
    | {
        kind: 'routing_plan';
        selected: { specialist: string; exception_types: string[]; status: string }[];
        deferred_exception_types: string[];
        deferred_specialist_reviews: { specialist: string; exception_types: string[] }[];
      }
    | {
        kind: 'specialist_run' | 'agent_run' | 'evidence_fallback';
        specialist: string;
        exception_types: string[];
        status: string;
        summary: string;
        failure_summary?: string;
        provider_attempts?: {
          provider: string;
          result_returned: boolean;
          tool_calls: number;
          failure_summary?: string;
        }[];
        provider_retries?: {
          turn: number;
          retry: number;
          reason: string;
          wait_seconds: number;
          provider?: string;
        }[];
        hypotheses: {
          cause: string;
          verdict: string;
          reasoning: string;
          cited_ids: string[];
          source_product_code?: string;
          normalized_product_code?: string;
        }[];
        contradictions: string[];
        missing_evidence: string[];
        steps?: string[];
        step_statuses?: {
          tool: string;
          status: string;
          provider?: string;
          input_summary?: string;
          records_returned?: number | null;
          truncated?: boolean;
          observation?: {
            source_record_id?: string;
            source_system?: string;
            status?: string;
            truncated?: boolean;
            source_context?: Record<string, SafeEvidenceValue>;
            reference_scope?: string | null;
            transactions?: {
              transaction_id?: string;
              source_system?: string | null;
              store_id?: string | null;
              source_store_id?: string | null;
              source_record_id?: string | null;
              status?: string | null;
              reference_id?: string | null;
              effective_date_state?: string | null;
              effective_on_transaction_date?: boolean | null;
              business_date?: string | null;
              register?: {
                code?: string | null;
                status?: string | null;
                reference_id?: string | null;
                effective_date_state?: string | null;
                effective_on_transaction_date?: boolean | null;
              };
              cashier?: {
                code?: string | null;
                status?: string | null;
                reference_id?: string | null;
                effective_date_state?: string | null;
                effective_on_transaction_date?: boolean | null;
              };
            }[];
            note?: string;
            tender_types?: {
              tender_type?: string | null;
              status?: string | null;
              reference_id?: string | null;
              name?: string | null;
              reference_updated_at?: string | null;
              updated_after_case_detection?: boolean;
              transaction_tender_ids?: string[];
              transaction_ids?: string[];
              source_record_ids?: string[];
              configuration?: {
                tender_group?: string;
                requires_reference?: boolean;
                max_amount?: number;
              };
            }[];
            tax_codes?: {
              tax_code?: string | null;
              status?: string | null;
              reference_id?: string | null;
              name?: string | null;
              source?: string | null;
              rate_status?: string | null;
              effective_date_status?: string | null;
              configuration?: {
                rate?: string | number | null;
                tax_rate?: string | number | null;
                effective_from?: string | null;
                effective_to?: string | null;
                jurisdiction?: string | null;
                tax_type?: string | null;
                inclusive?: boolean | null;
                exempt?: boolean | null;
              };
            }[];
            component_counts?: {
              transaction_id: string;
              lines: number;
              taxes: number;
              discounts: number;
              tenders: number;
              truncated_components?: string[];
            }[];
            transaction_ids?: string[];
            balance_checks?: {
              transaction_id?: string;
              status?: string;
              header_amount?: string | null;
              gross?: string | null;
              discounts?: string | null;
              tax?: string | null;
              expected_total?: string | null;
              tendered?: string | null;
              total_variance?: string | null;
              tender_variance?: string | null;
            }[];
            line_count_checks?: {
              transaction_id?: string;
              source_record_id?: string | null;
              source_system?: string | null;
              expected_line_count?: number | null;
              canonical_line_count?: number;
              comparison?: string;
            }[];
            source_records?: {
              source_record_id?: string;
              source_system?: string;
              status?: string;
              truncated?: boolean;
              source_context?: Record<string, SafeEvidenceValue>;
            }[];
            catalog_recheck?: {
              catalog_status?: string | null;
              catalog_source?: string | null;
              catalog_revision?: number | null;
              effective_date_support?: string | null;
              items?: {
                item_code: string;
                status: string;
                name?: string | null;
                updated_at?: string | null;
                updated_after_case_detection?: boolean;
                effective_date_support?: string | null;
                valid_on_business_date?: boolean | null;
                catalog_reference_id?: string | null;
                catalog_snapshot_id?: string | null;
                source_record_ids?: string[];
                transaction_line_ids?: string[];
              }[];
            };
            catalog_status?: string | null;
            catalog_source?: string | null;
            catalog_revision?: number | null;
            effective_date_support?: string | null;
            items?: {
              item_code: string;
              status: string;
              name?: string | null;
              updated_at?: string | null;
              updated_after_case_detection?: boolean;
              effective_date_support?: string | null;
              valid_on_business_date?: boolean | null;
              catalog_reference_id?: string | null;
              catalog_snapshot_id?: string | null;
              source_record_ids?: string[];
              transaction_line_ids?: string[];
            }[];
            configured_transaction_rule_context?: {
              status?: string | null;
              release_id?: string | null;
              reason?: string | null;
              historical_revision_warning?: string | null;
              case_scope?: { store_id?: string; business_date?: string } | null;
              findings?: {
                exception_source_record_id?: string;
                exception_type?: string;
                detection_origin?: string;
                detected_rule_id?: string;
                detected_rule_name?: string | null;
                current_rule_status?: string;
                current_rules?: {
                  source_record_id?: string;
                  rule_id?: string;
                  name?: string;
                  error_code?: string;
                  record_type?: string | null;
                  conditions?: {
                    field?: string;
                    operator?: string;
                    value?: string | number | boolean | null;
                  }[];
                  match_mode?: string;
                  evaluation_scope?: string;
                  start_date?: string | null;
                  end_date?: string | null;
                  location_traits?: string[];
                  execution_order?: number;
                  stop_processing?: boolean;
                  owner?: string | null;
                  revision?: number;
                  enabled?: boolean;
                  status?: string;
                }[];
              }[];
            };
            refund_activity?: {
              policy_status?: string;
              release_id?: string | number | null;
              scope?: string | null;
              truncated?: boolean;
              counts?: {
                rule_id?: string;
                rule_name?: string;
                transaction_types?: string[];
                balance_level?: string;
                dimension_value?: string | null;
                currency?: string | null;
                count?: number;
                comparison?: string;
                limit?: number;
                over_limit?: boolean;
                effective_start_date?: string | null;
                effective_end_date?: string | null;
              }[];
            };
          };
        }[];
        failed_steps?: string[];
      }
    | null;
}

type SafeEvidenceValue =
  string | number | boolean | null | SafeEvidenceValue[] | { [key: string]: SafeEvidenceValue };
