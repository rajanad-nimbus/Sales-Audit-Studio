'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { actorLabel, ago } from '@/lib/activityUtil';
import { formatDateTime, formatNumber } from '@/lib/preferences';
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
const tokens = (b: Bucket) => formatNumber(b.input_tokens + b.output_tokens);
const recordCount = (count?: number) =>
  count == null ? 'Count unavailable' : `${formatNumber(count)} record${count === 1 ? '' : 's'}`;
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
const terminalReasonLabel = (reason: string) =>
  reason
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/_/g, ' ')
    .replace(/^\w/, (letter) => letter.toUpperCase());

/** What the agents did: runs, execution status, cost, tools used, why runs failed, and every recent run with its trace. */
export function ObservabilityPanel() {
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
      </Card>
      <div className="ag-grid">
        <DataTable
          columns={bucketCols<Bucket & { agent: string }>('Agent', (r) => agentLabel(r.agent))}
          rows={data?.by_agent ?? null}
          rowKey={(r) => r.agent}
          emptyTitle="No runs yet"
        />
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
              header: 'Evidence tool',
              primary: true,
              render: (r) => r.tool.replace(/_/g, ' '),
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
              ? `Run on case ${selectedRun.case_number}`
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
                {agentLabel(run.agent)} · {run.model ?? 'unknown model'} ·{' '}
                <time dateTime={run.at}>{formatDateTime(run.at)}</time> ·{' '}
                {run.turns == null ? 'Turns not recorded' : `${run.turns} turns`} ·{' '}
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
                                  : 'No structured finding'}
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
                  <h3>Rate limit retries</h3>
                  <ul>
                    {run.provider_retries.map((retry, index) => (
                      <li key={`${retry.turn}-${retry.retry}-${index}`}>
                        {retry.provider ? `${retry.provider}: ` : ''}Turn {retry.turn}: retried once
                        after {retry.wait_seconds} second
                        {retry.wait_seconds === 1 ? '' : 's'}.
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
                        <b>{h.cause}</b> — {h.verdict}. {h.reasoning}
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
                  <h3>Evidence it could not find</h3>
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
                        <th scope="col">Evidence check</th>
                        <th scope="col">Lookup scope</th>
                        <th scope="col">Outcome</th>
                      </tr>
                    </thead>
                    <tbody>
                      {run.tool_trace.map((c, i) => (
                        <tr key={`${c.tool ?? 'tool'}-${i}`}>
                          <td className="ag-run-step-number">{i + 1}</td>
                          <th scope="row">{(c.tool ?? 'tool').replace(/_/g, ' ')}</th>
                          <td>{c.input_summary ?? 'Lookup inputs not recorded'}</td>
                          <td>
                            <Badge
                              variant={
                                c.status === 'completed'
                                  ? 'success'
                                  : c.status === 'failed'
                                    ? 'error'
                                    : 'warning'
                              }
                            >
                              {c.status === 'completed'
                                ? 'Completed'
                                : c.status === 'failed'
                                  ? 'Failed'
                                  : 'Status unavailable'}
                            </Badge>
                            <div>
                              {c.status === 'failed'
                                ? 'Lookup failed; no evidence was used.'
                                : c.status === 'completed'
                                  ? `${recordCount(c.records_returned)} · ${c.truncated ? 'Partial result' : 'Complete response'}`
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
                  <p className="hint">
                    {Object.entries(run.prompt_versions)
                      .map(([n, v]) => `${n} v${v}`)
                      .join(' · ')}
                  </p>
                </>
              )}
            </>
          )}
        </Drawer>
      )}
    </div>
  );
}
