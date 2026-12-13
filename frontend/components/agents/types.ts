export interface AgentCfg {
  actor: string;
  name: string;
  kind: string;
  enabled: boolean;
  role: string;
  can: string[];
  cannot: string[];
  model: string | null;
  tools: string[];
  mode_note?: string;
  limits: Record<string, any>;
  events_total: number;
  events_24h: number;
  last_active: string | null;
}

/** Every editable agent setting, by key. The server validates each one. */
export type AgentSettings = Record<string, any> & {
  investigator_enabled: boolean;
  model: string;
  tools: string[];
};

export interface AgentConfig {
  settings: AgentSettings;
  options: { models: string[]; tools: string[] };
  llm_key_configured: boolean;
  settings_history: { at: string; by: string; setting: string; before: any; after: any }[];
  agents: AgentCfg[];
  human_in_loop: string;
  agent_runs: { recent: number; failed: number; input_tokens: number; output_tokens: number };
}

export interface PromptSummary {
  name: string;
  label: string;
  description: string;
  group: string;
  placeholders: string[];
  required: string[];
  active_version: number | null;
  versions: number;
  text: string;
  default: string;
  modified: boolean;
  updated_by: string | null;
  updated_at: string | null;
  pending_proposal?: string | null;
  preview?: string;
}
export interface PromptProposal {
  id: string;
  name: string;
  label: string;
  kind: 'edit' | 'restore';
  text: string;
  preview: string;
  restore_version: number | null;
  base_version: number | null;
  reason: string;
  status: 'Pending' | 'Approved' | 'Rejected' | 'Withdrawn';
  proposed_by: string;
  proposed_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  resulting_version: number | null;
}
export interface PromptVersionRow {
  version: number;
  text: string;
  note: string;
  active: boolean;
  created_by: string;
  created_at: string;
}
export interface PromptDetail extends PromptSummary {
  history: PromptVersionRow[];
  proposals?: PromptProposal[];
}

export interface Bucket {
  runs: number;
  failed: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  tool_calls: number;
  failed_tool_calls?: number;
}
export interface RunRow {
  id: string;
  at: string;
  case_id: string | null;
  case_number: string | null;
  agent: string;
  run_source?: string;
  model: string | null;
  via: string | null;
  ok: boolean;
  turns: number | null;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  usage_recorded?: boolean;
  failed_tool_calls?: number;
  cost_usd: number | null;
  terminal_reason: string | null;
  latency_ms?: number | null;
  prompt_versions: Record<string, number>;
}
export interface RunDetail extends RunRow {
  summary: string | null;
  hypotheses: { cause?: string; verdict?: string; reasoning?: string; cited_ids?: string[] }[];
  missing_evidence: string[];
  provider_attempts?: {
    provider: string;
    result_returned: boolean;
    tool_calls: number;
    failed_tool_calls?: number;
    failure_summary?: string | null;
    terminal_reason?: string | null;
  }[];
  provider_retries?: {
    turn: number;
    retry: number;
    reason: string;
    wait_seconds: number;
    provider?: string;
  }[];
  tool_trace: {
    provider?: string;
    tool?: string;
    input_summary?: string | null;
    status?: string;
    records_returned?: number;
    truncated?: boolean;
  }[];
  error: string | null;
  failure_code?: string | null;
  failure_summary?: string | null;
  failure_type?: string | null;
  failure_phase?: 'initial_investigation' | 'evidence_resumption' | null;
}
export interface Observability {
  days: number;
  totals: Bucket & { success_rate: number | null };
  by_day: (Bucket & { date: string })[];
  by_agent: (Bucket & { agent: string })[];
  by_source?: (Bucket & { run_source: string })[];
  by_model: (Bucket & { model: string })[];
  tools: { tool: string; calls: number; failed?: number }[];
  failure_reasons: { reason: string; count: number }[];
  recent: RunRow[];
  recent_offset: number;
  recent_limit: number;
  recent_has_more: boolean;
}

export interface Rates {
  decisions: number;
  approved: number;
  rejected: number;
  other: number;
  agreement: number | null;
}
export interface Evaluation {
  days: number;
  recommendations: Rates & { high_confidence_approved: number | null };
  by_scenario: (Rates & { exception_type: string })[];
  by_confidence: (Rates & { confidence: string })[];
  trend: (Rates & { week: string })[];
  needs_attention: (Rates & { exception_type: string; why: string })[];
  automation: { handled: number; undone: number; undo_rate: number | null };
  assistant: { answers: number; model_answered: number; fallback_rate: number | null };
  learned_rules: { applied: number; decided: number; accepted: number; acceptance: number | null };
  findings: {
    hypotheses: number;
    supported: number;
    supported_with_citations: number;
    citation_rate: number | null;
  };
}
