'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { actorLabel, ago } from '@/lib/activityUtil';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import { hypothesisStatusLabel } from '@/lib/agentHypotheses';
import { genericAuditTerms, humanizeKey } from '@/lib/humanize';
import { useMe } from '@/components/MeProvider';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Drawer,
  MetricGrid,
  MetricTile,
  Segmented,
} from '@/components/ui';
import type { Column } from '@/components/ui';
import { RunBars, pct } from './charts';
import type { Bucket, Observability, RunDetail, RunRow } from './types';

const RANGES = [
  { value: '7', label: '7 days' },
  { value: '14', label: '14 days' },
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
];
const agentLabel = actorLabel;
const usd = (v: number) => `$${v.toFixed(2)}`;
const durationLabel = (ms: number) => {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = Math.round(ms / 1000);
  return seconds >= 60
    ? `${Math.floor(seconds / 60)}m ${seconds % 60}s`
    : `${(ms / 1000).toFixed(1)}s`;
};
const tokens = (b: Bucket) => formatNumber(b.input_tokens + b.output_tokens);
const recordCount = (count?: number) =>
  count == null ? 'Count unavailable' : `${formatNumber(count)} record${count === 1 ? '' : 's'}`;
const AGENT_CHECK_LABELS: Record<string, string> = {
  list_related_cases: 'Check related cases',
  list_transactions: 'Find transactions',
  get_source_record: 'Read source record',
  list_transaction_details: 'Check transaction details',
  lookup_item_catalog: 'Check Product records',
  lookup_tax_code_references: 'Check Tax references',
  lookup_tender_references: 'Check Tender references',
  lookup_register_cashier_references: 'Check Register and Cashier references',
  lookup_store_references: 'Check Store references',
  list_control_manifests: 'Check POS control totals',
  list_shopify_day_totals: 'Check online order totals',
  list_shopify_order_revisions: 'Review online order revisions',
  list_related_shopify_decisions: 'Check prior Finance decisions',
  list_connector_logs: 'Review source sync activity',
  list_bank_settlement_records: 'Compare settlement and deposit records',
  list_configured_rule_definitions: 'Check applied total rules',
  list_configured_transaction_rule_context: 'Check transaction rule context',
  list_register_events: 'Review register events',
  get_store_day_totals: 'Review Store Day totals',
  list_audited_totals_exports: 'Check audited-total exports',
  get_store_day: 'Check Store Day details',
  lookup_ontology: 'Look up approved business guidance',
};
const agentCheckLabel = (tool: string) =>
  AGENT_CHECK_LABELS[tool] ?? genericAuditTerms(humanizeKey(tool));
const runOutcome = (run: RunDetail) => {
  if (run.agent === 'nimbus-assistant')
    return run.summary ? 'Answer returned' : 'No answer returned';
  if (run.hypotheses.length > 0) {
    const counts = new Map<string, number>();
    for (const hypothesis of run.hypotheses) {
      const verdict = hypothesis.verdict?.trim().toLocaleLowerCase() || 'unclassified';
      counts.set(verdict, (counts.get(verdict) ?? 0) + 1);
    }
    if (counts.size === 1 && counts.has('inconclusive')) {
      const count = counts.get('inconclusive')!;
      return `${formatNumber(count)} inconclusive candidate${count === 1 ? '' : 's'}`;
    }
    const verdictOrder = ['supported', 'contradicted', 'inconclusive'];
    const outcomes = verdictOrder.flatMap((verdict) => {
      const count = counts.get(verdict);
      return count ? [`${formatNumber(count)} ${verdict}`] : [];
    });
    for (const [verdict, count] of counts) {
      if (!verdictOrder.includes(verdict)) {
        const label = verdict === 'unclassified' ? verdict : verdict.replace(/_/g, ' ');
        outcomes.push(`${formatNumber(count)} ${label}`);
      }
    }
    return outcomes.join(' · ') || `${formatNumber(run.hypotheses.length)} candidates returned`;
  }
  return run.ok ? 'No grounded finding' : 'No finding returned';
};
const FAILURE_LABELS: Record<string, string> = {
  max_turns: 'Max turns',
  timeout: 'Timed out',
  provider_auth: 'Provider authorization',
  provider_rate_limit: 'Provider rate limit',
  provider_unavailable: 'Provider unavailable',
  provider_request: 'Provider request rejected',
  provider_error: 'Provider error',
  turn_limit: 'Turn limit',
  runtime_error: 'Runtime error',
  investigation_runtime_error: 'Investigation runtime error',
};
const RUN_SOURCE_LABELS: Record<string, string> = {
  manual: 'Case detail',
  bulk_action: 'Action Center',
  automatic_batch: 'Automatic batch',
  assistant_chat: 'Assistant chat',
  not_recorded: 'Not recorded',
};
const runSourceLabel = (source?: string) => (source && RUN_SOURCE_LABELS[source]) || 'Not recorded';
const PROVIDER_RETRY_LABELS: Record<string, string> = {
  provider_rate_limit: 'rate limit',
  provider_unavailable: 'temporary provider failure',
  timeout: 'timeout',
};
const terminalReasonLabel = (reason: string) =>
  FAILURE_LABELS[reason] ??
  reason
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/_/g, ' ')
    .replace(/^\w/, (letter) => letter.toUpperCase());

function recommendationFor(data: Observability | null) {
  if (!data) return null;
  const unrecordedRuns =
    data.by_source?.find((source) => source.run_source === 'not_recorded')?.runs ?? 0;
  const provenanceGuidance = unrecordedRuns
    ? `${formatNumber(unrecordedRuns)} run${unrecordedRuns === 1 ? '' : 's'} have no recorded trigger; verify source logging for new investigations.`
    : '';
  if (data.totals.failed < 1 || data.failure_reasons.length === 0) {
    return provenanceGuidance ? { title: 'Recommended next step', text: provenanceGuidance } : null;
  }
  const counts = new Map(data.failure_reasons.map(({ reason, count }) => [reason, count]));
  const providerFailures = [
    'provider_rate_limit',
    'provider_unavailable',
    'provider_error',
    'provider_auth',
    'provider_request',
    'timeout',
  ].reduce((sum, reason) => sum + (counts.get(reason) ?? 0), 0);
  if (providerFailures > 0) {
    const rateLimited = counts.get('provider_rate_limit') ?? 0;
    const failedRuns = `${formatNumber(data.totals.failed)} failed run${data.totals.failed === 1 ? '' : 's'}`;
    const rateLimitedRuns = `${formatNumber(rateLimited)} run${rateLimited === 1 ? '' : 's'}`;
    const providerFailedRuns = `${formatNumber(providerFailures)} run${providerFailures === 1 ? '' : 's'}`;
    const cause = rateLimited
      ? `Rate limits affected ${rateLimitedRuns} of ${failedRuns}. `
      : `Provider failures affected ${providerFailedRuns}. `;
    return {
      title: 'Recommended next step',
      text: `${cause}Have the IT Admin check provider quota, rate limits, and service health; review affected cases and retry after recovery.${provenanceGuidance ? ` ${provenanceGuidance}` : ''}`,
    };
  }
  if ((counts.get('turn_limit') ?? 0) + (counts.get('max_turns') ?? 0) > 0) {
    return {
      title: 'Recommended next step',
      text: `Review the failed run trace and its evidence steps before changing turn limits or retrying.${provenanceGuidance ? ` ${provenanceGuidance}` : ''}`,
    };
  }
  return {
    title: 'Recommended next step',
    text: `Review failed run traces before retrying. A failed run is not a validated case conclusion.${provenanceGuidance ? ` ${provenanceGuidance}` : ''}`,
  };
}

/** What the agents did: runs, execution status, cost, tools used, why runs failed, and every recent run with its trace. */
export function ObservabilityPanel() {
  const { me } = useMe();
  const canSeeFailureType = me?.role === 'it' || me?.role === 'admin';
  const [days, setDays] = useState('14');
  const [data, setData] = useState<Observability | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedRun, setSelectedRun] = useState<RunRow | null>(null);
  const [run, setRun] = useState<RunDetail | null>(null);
  const [runLoading, setRunLoading] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const runRequest = useRef(0);
  const historyRequest = useRef(0);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [earlierError, setEarlierError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const request = ++historyRequest.current;
    setData(null);
    setError(null);
    setLoading(true);
    setLoadingEarlier(false);
    setEarlierError(null);
    try {
      const response = await api.get('/api/agent/observability', {
        params: { days: Number(days), limit: 30, offset: 0 },
      });
      if (request === historyRequest.current) {
        setData(response.data);
        setError(null);
        setEarlierError(null);
        setLoadingEarlier(false);
      }
    } catch {
      if (request === historyRequest.current) setError('Could not load agent activity.');
    } finally {
      if (request === historyRequest.current) setLoading(false);
    }
  }, [days]);
  useEffect(() => {
    load();
    return () => {
      historyRequest.current += 1;
    };
  }, [load]);

  const loadEarlier = async () => {
    if (!data?.recent_has_more || loadingEarlier) return;
    const request = historyRequest.current;
    const offset = data.recent.length;
    setLoadingEarlier(true);
    setEarlierError(null);
    try {
      const response = await api.get('/api/agent/observability', {
        params: { days: Number(days), limit: 30, offset },
      });
      if (request === historyRequest.current) {
        setData((current) => {
          if (!current || current.days !== Number(days) || current.recent.length !== offset)
            return current;
          const seen = new Set(current.recent.map((row) => row.id));
          const additions = (response.data.recent ?? []).filter((row: RunRow) => !seen.has(row.id));
          return {
            ...current,
            recent: [...current.recent, ...additions],
            recent_has_more: response.data.recent_has_more,
          };
        });
      }
    } catch {
      if (request === historyRequest.current) setEarlierError('Could not load earlier agent runs.');
    } finally {
      if (request === historyRequest.current) setLoadingEarlier(false);
    }
  };

  const open = async (r: RunRow) => {
    const request = ++runRequest.current;
    setSelectedRun(r);
    setRun(null);
    setRunError(null);
    setRunLoading(true);
    try {
      const detail = (await api.get(`/api/agent/runs/${r.id}`)).data as RunDetail;
      if (request === runRequest.current) setRun(detail);
    } catch {
      if (request === runRequest.current) setRunError('Could not load this run’s details.');
    } finally {
      if (request === runRequest.current) setRunLoading(false);
    }
  };

  const closeRun = () => {
    runRequest.current += 1;
    setSelectedRun(null);
    setRun(null);
    setRunLoading(false);
    setRunError(null);
  };

  const bucketCols = <T extends Bucket>(name: string, label: (r: T) => string): Column<T>[] => [
    { key: name, header: name, primary: true, render: (r) => label(r) },
    { key: 'runs', header: 'Runs', numeric: true, render: (r) => r.runs },
    { key: 'failed', header: 'Failed', numeric: true, render: (r) => r.failed },
    { key: 'tokens', header: 'Tokens recorded', numeric: true, render: (r) => tokens(r) },
    { key: 'cost', header: 'Cost', numeric: true, render: (r) => usd(r.cost_usd) },
  ];
  const runCols: Column<RunRow>[] = [
    {
      key: 'at',
      header: 'When',
      render: (r) => (
        <span className="ag-run-time">
          <time dateTime={r.at}>{formatDateTime(r.at)}</time>
          <small>{ago(r.at)}</small>
        </span>
      ),
    },
    {
      key: 'case',
      header: 'Case',
      primary: true,
      render: (r) => r.case_number ?? (r.case_id ? 'Case number unavailable' : 'No linked case'),
    },
    { key: 'agent', header: 'Agent', render: (r) => agentLabel(r.agent) },
    { key: 'model', header: 'Model', render: (r) => r.model ?? '—' },
    {
      key: 'status',
      header: 'Execution status',
      render: (r) => (
        <span className="ag-run-result">
          <Badge variant={r.ok ? 'success' : 'error'}>{r.ok ? 'Completed' : 'Failed'}</Badge>
          {(r.failed_tool_calls ?? 0) > 0 && (
            <small>
              {formatNumber(r.failed_tool_calls!)} failed evidence check
              {r.failed_tool_calls === 1 ? '' : 's'}
            </small>
          )}
          {!r.ok && r.terminal_reason && (
            <small>Stopped: {terminalReasonLabel(r.terminal_reason)}</small>
          )}
        </span>
      ),
    },
    { key: 'tools', header: 'Tool calls', numeric: true, render: (r) => r.tool_calls },
    {
      key: 'tok',
      header: 'Tokens',
      numeric: true,
      render: (r) =>
        r.usage_recorded === false
          ? 'Not recorded'
          : formatNumber(r.input_tokens + r.output_tokens),
    },
  ];

  if (error && !data)
    return (
      <Alert
        tone="error"
        action={
          <Button size="sm" onClick={load}>
            Retry
          </Button>
        }
      >
        {error}
      </Alert>
    );
  if (loading && !data)
    return (
      <p className="hint" role="status" aria-live="polite">
        Loading agent activity for the last {days} days…
      </p>
    );
  const t = data?.totals;
  const recommendation = recommendationFor(data);
  return (
    <div className="ag-stack">
      <div className="ag-toolbar">
        <Segmented options={RANGES} value={days} onChange={setDays} />
        <span className="hint">Runs recorded by the investigation agent and its specialists.</span>
      </div>
      {error && (
        <Alert
          tone="error"
          action={
            <Button size="sm" onClick={load}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}
      {recommendation && (
        <Alert tone="warning">
          <strong>{recommendation.title}:</strong> {recommendation.text}
        </Alert>
      )}
      <MetricGrid>
        <MetricTile label="Runs" value={t ? formatNumber(t.runs) : '—'} />
        <MetricTile
          label="Run completion"
          value={t ? pct(t.success_rate) : '—'}
          detail="Run status; evidence checks tracked separately"
        />
        <MetricTile label="Tokens recorded" value={t ? tokens(t) : '—'} />
        <MetricTile label="Spend" value={t ? usd(t.cost_usd) : '—'} />
        <MetricTile
          label="Tool calls"
          value={t ? formatNumber(t.tool_calls) : '—'}
          detail={t ? `${formatNumber(t.failed_tool_calls ?? 0)} failed` : undefined}
        />
      </MetricGrid>
      <Card title="Runs per day">
        <RunBars
          label="Agent runs per day, completed and failed"
          data={(data?.by_day ?? []).map((d) => ({
            key: d.date,
            ok: d.runs - d.failed,
            failed: d.failed,
          }))}
        />
        <DataTable
          className="ag-daily-runs"
          columns={[
            { key: 'date', header: 'Business date', primary: true, render: (r) => r.date },
            {
              key: 'completed',
              header: 'Completed',
              numeric: true,
              render: (r) => formatNumber(r.runs - r.failed),
            },
            {
              key: 'failed',
              header: 'Failed',
              numeric: true,
              render: (r) => formatNumber(r.failed),
            },
            {
              key: 'runs',
              header: 'Total runs',
              numeric: true,
              render: (r) => formatNumber(r.runs),
            },
          ]}
          rows={data?.by_day ?? null}
          rowKey={(r) => r.date}
          emptyTitle="No runs in this period"
        />
      </Card>
      <div className="ag-grid">
        <DataTable
          columns={bucketCols<Bucket & { agent: string }>('Agent', (r) => agentLabel(r.agent))}
          rows={data?.by_agent ?? null}
          rowKey={(r) => r.agent}
          emptyTitle="No runs yet"
        />
        {!!data?.by_source?.length && (
          <DataTable
            columns={bucketCols<Bucket & { run_source: string }>('Run trigger', (r) =>
              runSourceLabel(r.run_source)
            )}
            rows={data.by_source}
            rowKey={(r) => r.run_source}
            emptyTitle="No runs yet"
          />
        )}
        <DataTable
          columns={bucketCols<Bucket & { model: string }>('Model', (r) => r.model)}
          rows={data?.by_model ?? null}
          rowKey={(r) => r.model}
          emptyTitle="No runs yet"
        />
        <DataTable
          columns={[
            {
              key: 'tool',
              header: 'Agent check',
              primary: true,
              render: (r) => agentCheckLabel(r.tool),
            },
            { key: 'calls', header: 'Calls', numeric: true, render: (r) => r.calls },
            { key: 'failed', header: 'Failed', numeric: true, render: (r) => r.failed ?? 0 },
          ]}
          rows={data?.tools ?? null}
          rowKey={(r) => r.tool}
          emptyTitle="No tool calls"
        />
        <DataTable
          columns={[
            {
              key: 'reason',
              header: 'Why runs failed',
              primary: true,
              render: (r) => terminalReasonLabel(r.reason),
            },
            { key: 'count', header: 'Runs', numeric: true, render: (r) => r.count },
          ]}
          rows={data?.failure_reasons ?? null}
          rowKey={(r) => r.reason}
          emptyTitle="No failed runs"
        />
      </div>
      <DataTable
        columns={runCols}
        rows={data?.recent ?? null}
        rowKey={(r) => r.id}
        onRowClick={open}
        emptyTitle="No runs in this period"
        emptyHint="Runs appear after the investigation agent works a case."
      />
      {data && data.totals.runs > 0 && (
        <div className="ag-run-pagination">
          <span className="hint">
            Showing {formatNumber(data.recent.length)} of {formatNumber(data.totals.runs)} runs
          </span>
          {data.recent_has_more && (
            <Button size="sm" onClick={() => void loadEarlier()} disabled={loadingEarlier}>
              {loadingEarlier ? 'Loading earlier runs…' : 'Load earlier runs'}
            </Button>
          )}
          {earlierError && (
            <Alert
              tone="error"
              action={
                <Button size="sm" onClick={() => void loadEarlier()} disabled={loadingEarlier}>
                  Retry
                </Button>
              }
            >
              {earlierError}
            </Alert>
          )}
        </div>
      )}
      {selectedRun && (
        <Drawer
          title={
            selectedRun.case_number
              ? `Agent run · ${selectedRun.case_number}`
              : `Agent run · ${formatDateTime(selectedRun.at)}`
          }
          onClose={closeRun}
          wide
        >
          {runLoading && <p role="status">Loading run details…</p>}
          {runError && (
            <Alert
              tone="error"
              action={
                <Button size="sm" onClick={() => open(selectedRun)}>
                  Retry
                </Button>
              }
            >
              {runError}
            </Alert>
          )}
          {run && (
            <>
              <p>
                <Badge variant={run.ok ? 'success' : 'error'}>
                  {run.ok ? 'Completed' : 'Failed'}
                </Badge>{' '}
                <Badge variant={run.hypotheses.length > 0 ? 'info' : 'secondary'}>
                  {runOutcome(run)}
                </Badge>{' '}
                {agentLabel(run.agent)} · {run.model ?? 'unknown model'} · Started from:{' '}
                {run.run_source ? runSourceLabel(run.run_source) : 'Trigger not recorded'} ·{' '}
                <time dateTime={run.at}>{formatDateTime(run.at)}</time> ·{' '}
                {run.turns == null ? 'Turns not recorded' : `${run.turns} turns`} ·{' '}
                {run.latency_ms != null ? `Duration ${durationLabel(run.latency_ms)} · ` : ''}
                {run.usage_recorded === false
                  ? 'Token usage not recorded'
                  : `${formatNumber(run.input_tokens + run.output_tokens)} tokens`}
                {run.cost_usd != null ? ` · ${usd(run.cost_usd)}` : ''}
              </p>
              {run.case_id && (
                <p>
                  <Link href={`/cases/${run.case_id}`}>Review case</Link>
                  {run.ok && (
                    <>
                      {' · '}
                      <Link href={`/cases/${run.case_id}#records`}>Open case evidence</Link>
                    </>
                  )}
                </p>
              )}
              {!run.case_id && (
                <Alert tone="info">
                  This run is not linked to a case. Review its summary and evidence trace here; case
                  navigation is unavailable.
                </Alert>
              )}
              {run.error && !run.failure_summary && <Alert tone="error">{run.error}</Alert>}
              {run.failure_summary && <Alert tone="warning">{run.failure_summary}</Alert>}
              {(run.failure_phase || (canSeeFailureType && run.failure_type)) && (
                <p>
                  Failure context
                  {run.failure_phase
                    ? ` · ${run.failure_phase === 'initial_investigation' ? 'Initial investigation' : 'Evidence recheck'}`
                    : ''}
                  {canSeeFailureType && run.failure_type ? ` · ${run.failure_type}` : ''}
                </p>
              )}
              {run.terminal_reason && !run.ok && (
                <p>Stopped: {terminalReasonLabel(run.terminal_reason)}</p>
              )}
              {run.provider_attempts?.length ? (
                <>
                  <h3>Provider attempts</h3>
                  <div className="table-scroll">
                    <table className="data-table" aria-label="Provider attempts">
                      <thead>
                        <tr>
                          <th scope="col">Provider</th>
                          <th scope="col">Outcome</th>
                          <th scope="col" className="num">
                            Tool calls
                          </th>
                          <th scope="col">Failure detail</th>
                        </tr>
                      </thead>
                      <tbody>
                        {run.provider_attempts.map((attempt, index) => (
                          <tr key={`${attempt.provider}-${index}`}>
                            <th scope="row">
                              {attempt.provider === 'claude-agent-sdk'
                                ? 'Claude Agent SDK'
                                : attempt.provider === 'messages-api'
                                  ? 'Messages API'
                                  : attempt.provider}
                            </th>
                            <td>
                              {attempt.result_returned
                                ? 'Findings returned'
                                : attempt.failure_summary
                                  ? 'Failed before findings'
                                  : 'No conclusion'}
                            </td>
                            <td className="num">{attempt.tool_calls}</td>
                            <td>
                              {attempt.failure_summary &&
                              attempt.failure_summary !== run.failure_summary
                                ? attempt.failure_summary
                                : attempt.terminal_reason
                                  ? terminalReasonLabel(attempt.terminal_reason)
                                  : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : null}
              {run.provider_retries?.length ? (
                <section aria-label="Provider retries">
                  <h3>Provider retries</h3>
                  <ul>
                    {run.provider_retries.map((retry, index) => (
                      <li key={`${retry.turn}-${retry.retry}-${index}`}>
                        {retry.provider ? `${retry.provider}: ` : ''}Turn {retry.turn}: retried
                        after {retry.wait_seconds} second{retry.wait_seconds === 1 ? '' : 's'} for a{' '}
                        {PROVIDER_RETRY_LABELS[retry.reason] ?? 'transient provider failure'}.
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {run.summary && (
                <>
                  <h3>Summary</h3>
                  <p>{run.summary}</p>
                </>
              )}
              {run.hypotheses.length > 0 && (
                <>
                  <h3>Findings</h3>
                  <ul>
                    {run.hypotheses.map((h, i) => (
                      <li key={i}>
                        <b>{hypothesisStatusLabel(h.verdict, h.cause)}</b>. {h.reasoning}
                        {h.cited_ids?.length ? (
                          <p>
                            Evidence:{' '}
                            {h.cited_ids.map((id, index) => (
                              <span key={`${id}-${index}`}>
                                <code>{id}</code>
                                {index < (h.cited_ids?.length ?? 0) - 1 ? ', ' : ''}
                              </span>
                            ))}
                          </p>
                        ) : (
                          <p>No evidence citations were recorded.</p>
                        )}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {run.missing_evidence.length > 0 && (
                <>
                  <h3>Source data gaps</h3>
                  <ul>
                    {run.missing_evidence.map((m) => (
                      <li key={m}>{m}</li>
                    ))}
                  </ul>
                </>
              )}
              <h3>Agent steps ({run.tool_trace.length})</h3>
              {run.tool_trace.length ? (
                <div className="case-agent-steps-wrap">
                  <table className="case-agent-steps ag-run-trace" aria-label="Agent steps">
                    <thead>
                      <tr>
                        <th scope="col">Step</th>
                        <th scope="col">Agent check</th>
                        <th scope="col">Lookup scope</th>
                        <th scope="col">Outcome</th>
                      </tr>
                    </thead>
                    <tbody>
                      {run.tool_trace.map((c, i) => (
                        <tr key={`${c.tool ?? 'tool'}-${i}`}>
                          <td className="ag-run-step-number">{i + 1}</td>
                          <th scope="row">
                            {c.tool ? agentCheckLabel(c.tool) : 'Agent check unavailable'}
                          </th>
                          <td>{c.input_summary ?? 'Lookup inputs not recorded'}</td>
                          <td>
                            <Badge
                              variant={
                                c.status === 'completed'
                                  ? c.truncated
                                    ? 'warning'
                                    : 'success'
                                  : c.status === 'failed'
                                    ? 'error'
                                    : 'warning'
                              }
                            >
                              {c.status === 'completed'
                                ? c.truncated
                                  ? 'Partial result'
                                  : 'Completed'
                                : c.status === 'failed'
                                  ? 'Failed'
                                  : 'Status unavailable'}
                            </Badge>
                            <div>
                              {c.status === 'failed'
                                ? 'Lookup failed; no evidence was used.'
                                : c.status === 'completed'
                                  ? c.truncated
                                    ? `${recordCount(c.records_returned)} returned; result may be incomplete.`
                                    : `${recordCount(c.records_returned)} · Complete response`
                                  : 'Result unavailable'}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>No evidence lookups were recorded for this run.</p>
              )}
              {Object.keys(run.prompt_versions).length > 0 && (
                <>
                  <h3>Prompt versions in force</h3>
                  <div className="table-scroll">
                    <table className="data-table" aria-label="Prompt versions in force">
                      <thead>
                        <tr>
                          <th scope="col">Prompt</th>
                          <th scope="col">Version</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(run.prompt_versions)
                          .sort(([left], [right]) => left.localeCompare(right))
                          .map(([name, version]) => (
                            <tr key={name}>
                              <th scope="row">{genericAuditTerms(humanizeKey(name))}</th>
                              <td>v{version}</td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </>
          )}
        </Drawer>
      )}
    </div>
  );
}
