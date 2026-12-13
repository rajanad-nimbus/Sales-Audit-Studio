'use client';

import { genericAuditTerms, humanizeKey, statusLabel, toPlainText } from '@/lib/humanize';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { SummaryIntro } from '@/components/summaries/SummaryIntro';
import Link from 'next/link';
import { api, AuditEvent } from '@/lib/api';
import { caseTimelineDescription } from '@/lib/caseTimeline';
import { hypothesisStatusLabel } from '@/lib/agentHypotheses';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import {
  Alert,
  Button,
  DataTable,
  EmptyState,
  FilterField,
  PageHeader,
  SavedViews,
  Segmented,
  StructuredValue,
  Toolbar,
  useNameDialog,
} from '@/components/ui';

interface Evt extends AuditEvent {
  after?: any;
}
import { useDataChanged } from '@/lib/sync';
import { CopyButton, SkeletonRows, useToast } from '@/components/Feedback';
import { AgentModeNotice, useAgentMode } from '@/components/AgentMode';
import { CaseLink, useCanOpen } from '@/components/MeProvider';

import {
  actorLabel,
  ago,
  dayLabel,
  FILTERS,
  groupLabel,
  groupOf,
  GROUPS,
  initials,
  isAlert,
  pretty,
  SYSTEM_ACTORS,
  tone,
} from '@/lib/activityUtil';

interface SavedActivityView {
  name: string;
  params: { agent?: string; q?: string; alerts_only?: boolean };
}

function toolInputSummary(args: unknown, summary?: unknown) {
  if (typeof summary === 'string' && summary.trim()) return summary;
  if (!args || typeof args !== 'object' || Array.isArray(args)) return 'Input details not recorded';
  const entries = Object.entries(args as Record<string, unknown>);
  if (!entries.length) return 'No filters supplied';
  return entries
    .map(([key, value]) => {
      const text = Array.isArray(value)
        ? value.join(', ')
        : value && typeof value === 'object'
          ? JSON.stringify(value)
          : String(value ?? '');
      return `${humanizeKey(key)}: ${text.slice(0, 120)}${text.length > 120 ? '…' : ''}`;
    })
    .join(' · ');
}

function investigationMetadata(after: Record<string, any>) {
  const metadata: string[] = [];
  if (after.model) metadata.push(`Model ${after.model}${after.via ? ` via ${after.via}` : ''}`);
  const tokens = [after.input_tokens, after.output_tokens]
    .filter((value) => typeof value === 'number')
    .reduce((sum, value) => sum + value, 0);
  if (tokens) metadata.push(`${formatNumber(tokens)} tokens`);
  if (typeof after.cost_usd === 'number') metadata.push(`$${after.cost_usd.toFixed(3)}`);
  return metadata;
}

const isEvidenceRecheck = (event: Evt) => event.event_type === 'AGENT_EVIDENCE_FALLBACK';
const isAgentRunEvent = (event: Evt) =>
  /^(AGENT_|SPECIALIST_|INVESTIGATION_)/.test(event.event_type);
const canExpandEvent = (event: Evt) => Boolean(event.after) || isAgentRunEvent(event);
const FAILURE_LABELS: Record<string, string> = {
  timeout: 'Timed out',
  provider_auth: 'Provider authorization failed',
  provider_rate_limit: 'Provider rate limited',
  provider_unavailable: 'Provider unavailable',
  turn_limit: 'Run limit reached',
  provider_request: 'Provider request rejected',
  provider_error: 'Provider error',
  runtime_error: 'Runtime error',
};
const eventActorName = (event: Evt) =>
  isEvidenceRecheck(event) ? 'Evidence recheck agent' : actorLabel(event.actor);
const eventLabel = (event: Evt) =>
  isEvidenceRecheck(event)
    ? 'Evidence recheck'
    : statusLabel(String(humanizeKey(event.event_type)));
const eventDescription = (event: Evt) => {
  if (isEvidenceRecheck(event)) return 'Read-only lookups after an incomplete earlier trace.';
  const description = caseTimelineDescription(event.action_description);
  return event.after?.failure_code
    ? `${description} · ${FAILURE_LABELS[String(event.after.failure_code)] ?? 'Run failed'}`
    : description;
};
const eventDetailSummary = (event: Evt) =>
  isEvidenceRecheck(event)
    ? event.after?.summary ||
      'The earlier trace lacked lookup inputs or record counts. This pass records fresh scoped results and adds no new finding.'
    : event.after?.failure_summary
      ? `Run failed: ${event.after.failure_summary}`
      : event.after?.result?.summary ||
        event.after?.summary ||
        (event.action_description?.toLowerCase().includes('failed')
          ? 'No findings were returned. Review the recorded evidence lookups below.'
          : event.event_type === 'AGENT_RUN' || event.event_type === 'SPECIALIST_RUN_COMPLETED'
            ? 'Run completed without a finding summary.'
            : 'No additional run detail was recorded.');

export function AgentActivityView({ embedded = false }: { embedded?: boolean } = {}) {
  const [latest, setLatest] = useState<Evt[]>([]);
  const [older, setOlder] = useState<Evt[]>([]);
  const olderRef = useRef<Evt[]>([]);
  const queryVersion = useRef(0);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [onlyAlerts, setOnlyAlerts] = useState(false);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const known = useRef<Set<string> | null>(null);
  const agentMode = useAgentMode();
  const canOpen = useCanOpen();
  const events = useMemo(() => {
    const seen = new Set<string>();
    const out: Evt[] = [];
    for (const e of [...latest, ...older])
      if (!seen.has(e.id)) {
        seen.add(e.id);
        out.push(e);
      }
    return out;
  }, [latest, older]);
  const [open, setOpen] = useState<string | null>(null);
  const toast = useToast();
  const [loaded, setLoaded] = useState(false);
  const [agent, setAgent] = useState('all');
  const [filtersReady, setFiltersReady] = useState(false);
  const [savedViews, setSavedViews] = useState<SavedActivityView[]>([]);
  const [savedViewsError, setSavedViewsError] = useState(false);
  const savedViewSaveQueue = useRef<Promise<unknown>>(Promise.resolve());
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const g = params.get('agent');
    if (FILTERS.some((filter) => filter.key === g)) setAgent(g!);
    setQ((params.get('q') ?? '').slice(0, 255));
    setOnlyAlerts(params.get('alerts_only') === '1');
    setFiltersReady(true);
  }, []);
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [live, setLive] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [, setNow] = useState(0);

  useEffect(() => {
    const timeout = setTimeout(() => setDebouncedQ(q.trim()), 250);
    return () => clearTimeout(timeout);
  }, [q]);

  useEffect(() => {
    if (!filtersReady) return;
    const params = new URLSearchParams(window.location.search);
    for (const key of ['agent', 'q', 'alerts_only']) params.delete(key);
    if (agent !== 'all') params.set('agent', agent);
    if (q.trim()) params.set('q', q.trim());
    if (onlyAlerts) params.set('alerts_only', '1');
    const query = params.toString();
    history.replaceState(null, '', query ? `?${query}` : window.location.pathname);
  }, [filtersReady, agent, q, onlyAlerts]);

  useEffect(() => {
    let localViews: SavedActivityView[] = [];
    try {
      localViews = JSON.parse(localStorage.getItem('nimbus_activity_views') || '[]');
    } catch {
      /* ignore */
    }
    api
      .get<{ views: SavedActivityView[] }>('/api/me/saved-views/activity')
      .then(async ({ data }) => {
        if (data.views.length === 0 && localViews.length > 0) {
          setSavedViews(localViews);
          await api.put('/api/me/saved-views/activity', { views: localViews });
        } else {
          setSavedViews(data.views);
        }
        setSavedViewsError(false);
      })
      .catch(() => {
        setSavedViews(localViews);
        setSavedViewsError(true);
      });
  }, []);

  const persistSavedViews = (next: SavedActivityView[]) => {
    setSavedViews(next);
    try {
      localStorage.setItem('nimbus_activity_views', JSON.stringify(next));
    } catch {
      /* ignore */
    }
    savedViewSaveQueue.current = savedViewSaveQueue.current
      .catch(() => undefined)
      .then(() => api.put('/api/me/saved-views/activity', { views: next }))
      .then(() => setSavedViewsError(false))
      .catch(() => setSavedViewsError(true));
  };

  const applySavedView = (view: SavedActivityView) => {
    setAgent(view.params.agent ?? 'all');
    setQ(view.params.q ?? '');
    setOnlyAlerts(view.params.alerts_only ?? false);
  };

  const { ask: askViewName, dialog: viewNameDialog } = useNameDialog();
  const saveCurrentView = async () => {
    const name = await askViewName(
      'Name this Agent Activity view',
      savedViews.map((view) => view.name)
    );
    if (!name) return;
    const params: SavedActivityView['params'] = { agent };
    if (q.trim()) params.q = q.trim();
    if (onlyAlerts) params.alerts_only = true;
    persistSavedViews([
      ...savedViews.filter((view) => view.name.toLocaleLowerCase() !== name.toLocaleLowerCase()),
      { name, params },
    ]);
  };

  const load = useCallback(async () => {
    if (!filtersReady || debouncedQ !== q.trim()) return;
    const version = queryVersion.current;
    try {
      const ev = await api.get('/api/audit/activity/page', {
        params: { agent, q: debouncedQ || undefined, alerts_only: onlyAlerts, limit: 200 },
      });
      if (version !== queryVersion.current) return;
      const items: Evt[] = ev.data.items.map((e: any) => ({
        ...e,
        action_description: e.description,
      }));
      setLatest(items);
      if (!olderRef.current.length) {
        setNextCursor(ev.data.next_before_seq);
        setHasMore(ev.data.has_more);
      }
      // Briefly highlight events that arrived since the last refresh (not on first load).
      const ids = new Set(items.map((e) => e.id));
      if (known.current) {
        const added = items.filter((e) => !known.current!.has(e.id)).map((e) => e.id);
        if (added.length) {
          setFresh(new Set(added));
          setTimeout(() => setFresh(new Set()), 4000);
        }
      }
      known.current = new Set([...(known.current ?? []), ...ids]);
      setError(null);
    } catch {
      if (version === queryVersion.current)
        setError('Could not load activity. Showing the last data received.');
    } finally {
      if (version === queryVersion.current) {
        setLoaded(true);
        setNow((n) => n + 1);
      }
    }
  }, [agent, debouncedQ, filtersReady, onlyAlerts, q]);
  const loadOlder = async () => {
    if (nextCursor === null) return;
    setLoadingMore(true);
    const version = queryVersion.current;
    try {
      const { data } = await api.get('/api/audit/activity/page', {
        params: {
          agent,
          q: debouncedQ || undefined,
          alerts_only: onlyAlerts,
          limit: 200,
          before_seq: nextCursor,
        },
      });
      if (version !== queryVersion.current) return;
      const page: Evt[] = data.items.map((e: any) => ({ ...e, action_description: e.description }));
      setOlder((existing) => {
        const appended = [...existing, ...page];
        olderRef.current = appended;
        return appended;
      });
      setNextCursor(data.next_before_seq);
      setHasMore(data.has_more);
    } catch {
      if (version === queryVersion.current) toast('Could not load older events.', 'error');
    } finally {
      setLoadingMore(false);
    }
  };
  // Keep "5m ago" labels honest between refreshes.
  useEffect(() => {
    const t = setInterval(() => setNow((n) => n + 1), 30000);
    return () => clearInterval(t);
  }, []);
  useDataChanged(() => {
    load();
  });
  useEffect(() => {
    if (!filtersReady || debouncedQ !== q.trim()) return;
    queryVersion.current += 1;
    setLoaded(false);
    setLatest([]);
    olderRef.current = [];
    known.current = null;
    setOlder([]);
    setNextCursor(null);
    setHasMore(false);
    setOpen(null);
    setFresh(new Set());
  }, [agent, debouncedQ, filtersReady, onlyAlerts, q]);
  useEffect(() => {
    if (!filtersReady || debouncedQ !== q.trim()) return;
    load();
    if (!live) return;
    const tick = () => {
      if (!document.hidden) load();
    };
    const t = setInterval(tick, 5000);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(t);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [debouncedQ, filtersReady, load, live, q]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: events.length };
    for (const e of events) {
      const k = groupOf(e.actor);
      c[k] = (c[k] ?? 0) + 1;
    }
    return c;
  }, [events]);

  const alertCount = useMemo(
    () =>
      events.filter((e) =>
        isAlert(e.event_type, { ...e.after, action_description: e.action_description })
      ).length,
    [events]
  );
  const today = useMemo(() => events.filter((e) => dayLabel(e.created_at) === 'Today'), [events]);
  const todayAuto = today.filter((e) => groupOf(e.actor) !== 'people').length;
  const filtered = agent !== 'all' || !!q.trim() || onlyAlerts;
  const shown = events;

  const groups = useMemo(() => {
    const out: { day: string; items: Evt[] }[] = [];
    for (const e of shown) {
      const day = dayLabel(e.created_at);
      if (out.at(-1)?.day === day) out.at(-1)!.items.push(e);
      else out.push({ day, items: [e] });
    }
    return out;
  }, [shown]);

  const last = events[0];
  const savedViewsMenu = (
    <SavedViews
      views={savedViews}
      onApply={(index) => applySavedView(savedViews[index])}
      onDelete={(index) => persistSavedViews(savedViews.filter((_, row) => row !== index))}
      onSave={saveCurrentView}
      syncError={savedViewsError}
    />
  );
  return (
    <div className="page-container">
      {viewNameDialog}
      {embedded ? (
        <SummaryIntro
          subtitle="Everything agents, connectors and people did, newest first. Read-only audit trail."
          actions={
            <>
              <span className="cc-live">
                <i className={`dot ${live ? 'on' : ''}`} />
                {live ? 'Live' : 'Paused'}
                {last ? ` · last event ${ago(last.created_at)}` : ''}
              </span>
              {canOpen('/settings/agents') && (
                <Link className="btn-secondary btn-sm" href="/settings/agents">
                  Agent settings
                </Link>
              )}
              <Button size="sm" onClick={() => setLive((v) => !v)}>
                {live ? 'Pause' : 'Resume'}
              </Button>
              <Button size="sm" onClick={load}>
                Refresh
              </Button>
            </>
          }
        />
      ) : (
        <PageHeader
          title="Agent Activity"
          subtitle="Everything agents, connectors and people did, newest first. Read-only audit trail."
          actions={
            <>
              <span className="cc-live">
                <i className={`dot ${live ? 'on' : ''}`} />
                {live ? 'Live' : 'Paused'}
                {last ? ` · last event ${ago(last.created_at)}` : ''}
              </span>
              {canOpen('/settings/agents') && (
                <Link className="btn-secondary btn-sm" href="/settings/agents">
                  Agent settings
                </Link>
              )}
              <Button size="sm" onClick={() => setLive((v) => !v)}>
                {live ? 'Pause' : 'Resume'}
              </Button>
              <Button size="sm" onClick={load}>
                Refresh
              </Button>
            </>
          }
        />
      )}
      {error && <Alert tone="error">{error}</Alert>}
      {exportError && (
        <Alert tone="error" onDismiss={() => setExportError(null)}>
          {exportError}
        </Alert>
      )}
      <AgentModeNotice mode={agentMode} />

      {loaded && (
        <div className="ac-tiles">
          <div className="ac-tile">
            <small>Events today</small>
            <b>{formatNumber(today.length)}</b>
            <em>
              {formatNumber(todayAuto)} automated · {formatNumber(today.length - todayAuto)} by
              people
            </em>
          </div>
          <button
            className={`ac-tile ${alertCount ? 'bad' : ''}`}
            onClick={() => setOnlyAlerts((v) => !v)}
            aria-pressed={onlyAlerts}
            disabled={alertCount === 0 && !onlyAlerts}
          >
            <small>Needs attention</small>
            <b>{formatNumber(alertCount)}</b>
            <em>
              {alertCount
                ? onlyAlerts
                  ? 'Showing only these. Click to show all'
                  : 'Failures and rejections. Click to filter'
                : 'No failures in the loaded window'}
            </em>
          </button>
          <div className="ac-tile">
            <small>Last event</small>
            <b style={{ fontSize: '1.15rem' }}>{last ? ago(last.created_at) : '—'}</b>
            <em>{last ? eventActorName(last) : 'Nothing recorded yet'}</em>
          </div>
        </div>
      )}

      <>
        <Toolbar
          count={`${formatNumber(events.length)} events loaded`}
          canClear={filtered}
          onClear={() => {
            setAgent('all');
            setQ('');
            setOnlyAlerts(false);
          }}
          aside={savedViewsMenu}
        >
          <FilterField label="Search">
            <input
              type="search"
              placeholder="Event, case or description"
              aria-label="Search activity"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </FilterField>
          <FilterField label="Who">
            <select aria-label="Who" value={agent} onChange={(e) => setAgent(e.target.value)}>
              {FILTERS.map((a) => (
                <option key={a.key} value={a.key}>
                  {a.label} ({formatNumber(counts[a.key] ?? 0)})
                </option>
              ))}
            </select>
          </FilterField>
          <label className="check-row filter-check">
            <input
              type="checkbox"
              checked={onlyAlerts}
              onChange={(e) => setOnlyAlerts(e.target.checked)}
            />
            Needs attention only{alertCount ? ` (${formatNumber(alertCount)})` : ''}
          </label>
        </Toolbar>

        {!loaded ? (
          <SkeletonRows rows={8} label="Loading activity" />
        ) : shown.length === 0 ? (
          <EmptyState title="No activity">
            <p>
              {events.length
                ? 'Nothing matches these filters in the loaded events.'
                : filtered
                  ? 'No audit events match these filters.'
                  : 'Activity appears once the daily batch or an agent runs.'}
            </p>
            {events.length > 0 && filtered && (
              <Button
                size="sm"

                onClick={() => {
                  setAgent('all');
                  setQ('');
                  setOnlyAlerts(false);
                }}
              >
                Clear filters
              </Button>
            )}
            {events.length > 0 && filtered && hasMore && (
              <Button
                size="sm"

                disabled={loadingMore}
                onClick={loadOlder}
                style={{ marginLeft: '.5rem' }}
              >
                Search older events
              </Button>
            )}
          </EmptyState>
        ) : (
          groups.map((g) => (
            <section key={g.day}>
              <h3 className="act-day">
                {g.day}
                <span className="cc-count">{g.items.length}</span>
              </h3>
              <DataTable
                columns={[
                  {
                    key: 'when',
                    header: 'When',
                    width: '7rem',
                    csvValue: (e) => e.created_at,
                    render: (e) => (
                      <span className="text-sm nowrap" title={formatDateTime(e.created_at)}>
                        {ago(e.created_at)}
                      </span>
                    ),
                  },
                  {
                    key: 'actor',
                    header: 'Actor',
                    width: '14rem',
                    csvValue: (e) =>
                      `${eventActorName(e)} · ${isEvidenceRecheck(e) ? 'Automated' : groupLabel(e.actor)}`,
                    render: (e) => (
                      <span className="act-actor">
                        <i
                          className={`act-av ${groupOf(e.actor) === 'people' ? 'person' : ''}`}
                          aria-hidden
                        >
                          {initials(eventActorName(e))}
                        </i>
                        <span>
                          <span className="font-medium">{eventActorName(e)}</span>
                          <small className="act-sub" style={{ display: 'block' }}>
                            {isEvidenceRecheck(e) ? 'Automated' : groupLabel(e.actor)}
                          </small>
                        </span>
                      </span>
                    ),
                  },
                  {
                    key: 'what',
                    header: 'What happened',
                    csvValue: (e) => `${eventLabel(e)} · ${eventDescription(e)}`,
                    render: (e) => (
                      <>
                        <span className={`badge badge-sm ${tone(e.event_type)}`}>
                          {eventLabel(e)}
                        </span>{' '}
                        <span className="act-desc">{eventDescription(e)}</span>
                      </>
                    ),
                  },
                  {
                    key: 'case',
                    header: 'Case',
                    width: '5rem',
                    stopRowClick: true,
                    csvValue: (e) => e.case_id ?? '',
                    render: (e) =>
                      e.case_id ? (
                        <CaseLink id={e.case_id}>Open</CaseLink>
                      ) : (
                        <span className="act-sub">-</span>
                      ),
                  },
                ]}
                rows={g.items}
                csvFileName={`agent-activity-${g.day.replace(/[^a-zA-Z0-9_-]/g, '-')}-visible.csv`}
                rowKey={(e) => String(e.id)}
                // Agent events can open even without a saved trace, so missing observability is explicit.
                onRowClick={(e) => canExpandEvent(e) && setOpen(open === e.id ? null : e.id)}
                rowClassName={(e) =>
                  `${canExpandEvent(e) ? 'ac-row' : 'ac-row-static'} ${open === e.id ? 'open' : ''} ${fresh.has(e.id) ? 'act-new' : ''}`
                }
                expandedKey={open === null ? null : String(open)}
                renderDetail={(e) => (
                  <div className="act-detail">
                    {e.after?.result || e.after?.tool_calls?.length || e.after?.failure_summary ? (
                      <>
                        <b>{eventDetailSummary(e)}</b>
                        {e.after.result?.hypotheses?.length > 0 && (
                          <ul>
                            {e.after.result.hypotheses.map((h: any, i: number) => (
                              <li key={i}>
                                <b>{hypothesisStatusLabel(h.verdict, h.cause)}</b>. {h.reasoning}
                                {Array.isArray(h.cited_ids) && h.cited_ids.length > 0 ? (
                                  <div className="act-citations">
                                    <span>Evidence IDs: </span>
                                    {h.cited_ids.map((id: unknown, index: number) => (
                                      <span key={`${String(id)}-${index}`}>
                                        {index > 0 ? ', ' : ''}
                                        <code>{String(id)}</code>
                                      </span>
                                    ))}
                                    {e.case_id && canOpen('/cases') && (
                                      <>
                                        {' · '}
                                        <Link href={`/cases/${e.case_id}#records`}>
                                          Review case evidence
                                        </Link>
                                      </>
                                    )}
                                  </div>
                                ) : (
                                  <div className="act-citations">No evidence IDs were cited.</div>
                                )}
                              </li>
                            ))}
                          </ul>
                        )}
                        {e.after.tool_calls?.length > 0 && (
                          <section className="act-tool-steps" aria-label="Agent tool steps">
                            <h4>Evidence lookups</h4>
                            <div className="table-scroll">
                              <table className="data-table">
                                <thead>
                                  <tr>
                                    <th>Tool</th>
                                    <th>Filters</th>
                                    <th>Outcome</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {e.after.tool_calls.map((call: any, index: number) => {
                                    const status = String(call.status ?? '')
                                      .trim()
                                      .toLowerCase();
                                    const failed = status === 'failed' || Boolean(call.error);
                                    const skipped = status === 'not_applicable';
                                    const completed = status === 'completed' && !failed;
                                    const statusText = failed
                                      ? 'Failed'
                                      : skipped
                                        ? 'Skipped'
                                        : completed
                                          ? 'Completed'
                                          : status && status !== 'unknown'
                                            ? humanizeKey(status)
                                            : 'Status not recorded';
                                    const recordsReturned = Number(call.records_returned);
                                    return (
                                      <tr key={`${call.tool ?? 'tool'}-${index}`}>
                                        <td>
                                          {genericAuditTerms(humanizeKey(call.tool ?? 'Tool'))}
                                        </td>
                                        <td>{toolInputSummary(call.args, call.input_summary)}</td>
                                        <td>
                                          <span
                                            className={`badge badge-sm ${failed ? 'badge-error' : skipped ? 'badge-secondary' : completed ? 'badge-success' : 'badge-warning'}`}
                                          >
                                            {statusText}
                                          </span>
                                          {call.records_returned != null &&
                                            ` · ${formatNumber(recordsReturned)} ${recordsReturned === 1 ? 'record' : 'records'}`}
                                          {call.records_returned == null &&
                                            !failed &&
                                            !skipped &&
                                            ' · Count not recorded'}
                                          {skipped && ' · Lookup not run'}
                                          {call.truncated && ' · Results truncated'}
                                          {failed && (
                                            <span className="act-sub"> · No result returned</span>
                                          )}
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                            {e.after.tool_calls.some((call: any) => {
                              const status = String(call.status ?? '')
                                .trim()
                                .toLowerCase();
                              const failed = status === 'failed' || Boolean(call.error);
                              const skipped = status === 'not_applicable';
                              const statusRecorded =
                                ['completed', 'failed', 'not_applicable'].includes(status) ||
                                failed;
                              return (
                                (!call.args && !call.input_summary) ||
                                !statusRecorded ||
                                (!failed && !skipped && call.records_returned == null)
                              );
                            }) && (
                              <p className="act-tool-warning" role="note">
                                This saved run is missing lookup inputs, status, or result counts,
                                so a reviewer cannot fully verify its checks.{' '}
                                {e.case_id && (
                                  <CaseLink id={e.case_id}>Open case to rerun</CaseLink>
                                )}
                              </p>
                            )}
                          </section>
                        )}
                        {e.after.failure_summary && !e.after.tool_calls?.length && (
                          <p className="act-tool-warning" role="note">
                            No evidence lookups completed before this failure.
                          </p>
                        )}
                        {!e.after.failure_summary &&
                          (e.event_type === 'AGENT_RUN' ||
                            e.event_type === 'SPECIALIST_RUN_COMPLETED') &&
                          !e.after.tool_calls?.length && (
                            <p className="act-tool-warning" role="note">
                              No evidence lookups were recorded for this run.
                            </p>
                          )}
                        {e.after.result?.rejected_citations?.length > 0 && (
                          <p className="act-tool-warning" role="note">
                            Rejected citations: {e.after.result.rejected_citations.join(', ')}.
                            These IDs were not returned by the recorded evidence lookups; related
                            claims remain inconclusive.
                          </p>
                        )}
                        {investigationMetadata(e.after).length > 0 && (
                          <small>{investigationMetadata(e.after).join(' · ')}</small>
                        )}
                      </>
                    ) : e.after ? (
                      <StructuredValue value={e.after} />
                    ) : isAgentRunEvent(e) ? (
                      <p className="act-tool-warning" role="note">
                        No run detail was retained for this event; evidence lookups and findings
                        cannot be verified from this activity record.
                      </p>
                    ) : (
                      <small>No further detail recorded.</small>
                    )}
                    <small className="act-foot">
                      Audit event #{(e as any).seq} ·{' '}
                      {formatDateTime(e.created_at, { dateStyle: 'medium', timeStyle: 'medium' })}
                      {e.after && (
                        <>
                          {' '}
                          · <CopyButton value={toPlainText(e.after)} label="Copy detail" />
                        </>
                      )}
                    </small>
                  </div>
                )}
              />
            </section>
          ))
        )}

        {loaded && hasMore && (
          <div className="act-more">
            <span className="hint">
              Showing {formatNumber(events.length)} events; older events are available.
            </span>
            <Button disabled={loadingMore} onClick={loadOlder}>
              {loadingMore ? 'Loading…' : 'Load older events'}
            </Button>
          </div>
        )}
      </>
    </div>
  );
}
