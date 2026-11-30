'use client';

import { actorLabel } from '@/lib/activityUtil';
import { datasetLabel, humanizeCodesInText, humanizeKey, sourceLabel } from '@/lib/humanize';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api, caseMoney, currencyBreakdown } from '@/lib/api';
import { downloadCsv } from '@/lib/csv';
import { formatBusinessDate, formatDateTime, formatNumber } from '@/lib/preferences';
import type { BatchStatus, CurrencyAmount } from '@/lib/api';
import { useLive } from '@/lib/sync';
import { changes, readSeen, rowMark, snapshot, writeSeen } from '@/lib/commandCenterSeen';
import type { Counter, Seen } from '@/lib/commandCenterSeen';
import { AgentsCard, MyDay } from '@/components/commandCenter/Home';
import type { AgentsSummary, Focus } from '@/components/commandCenter/Home';
import { CaseLink, useCanOpen, useMe } from '@/components/MeProvider';
import { useToast } from '@/components/Feedback';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  FilterField,
  Modal,
  Skeleton,
} from '@/components/ui';
import type { Column } from '@/components/ui';

interface Failed {
  error: string;
}

interface QueueCase {
  id: string;
  case_number: string;
  case_type: string;
  store_id: string;
  currency: string | null;
  amount_needs_review: boolean;
  business_date: string;
  status: string;
  priority: string;
  exposure: string;
  close_blocking_errors?: number;
  sla_state: 'breached' | 'at_risk' | 'ok' | 'none';
  sla_due_at?: string | null;
  amount?: string;
  investigation_status?: string | null;
  assigned_to: string | null;
}

interface WorkCounts {
  needs_decision: number;
  agent_prepared: number;
  agent_waiting_evidence: number;
  sla_breached: number;
  at_risk: number;
  unassigned: number;
  snoozed: number;
  open_total: number;
  stores_affected: number;
  open_exposure: string | null;
  currency: string | null;
  amounts_by_currency: CurrencyAmount[];
  straight_through_rate: number | null;
  by_day: { date: string; count: number }[];
}

interface Hotspot {
  name: string;
  open: number;
  past_sla: number;
}

interface Work {
  counts: WorkCounts;
  queue: QueueCase[];
  hotspots: { stores: Hotspot[]; types: Hotspot[] };
}

interface StoreDays {
  business_date: string;
  expected_stores: number;
  late_total: number;
  late_stores: { store_id: string; state: string }[];
  stuck_total: number;
  stuck_truncated: boolean;
  stuck: {
    store_id: string;
    business_date: string;
    status: string;
    days_open: number;
    holding_back: string[];
  }[];
  missing_transactions: {
    store_days: number;
    numbers: number;
    top: { store_id: string; missing: number }[];
    top_truncated: boolean;
  };
}

interface AuditErrors {
  open_total: number;
  open_types: number;
  window_days: number;
  top: { code: string; label: string; open_count: number; open_by_currency: CurrencyAmount[] }[];
}

interface FailedBatch {
  id: string;
  dataset: string;
  destination: string;
  error: string | null;
  created_at: string;
  retries: number;
}

interface Close {
  business_date: string;
  expected_stores: number;
  opened: number;
  closed: number;
  ready: number;
  blocked: number;
  unchecked: number;
  blocked_reasons: { reason: string; store_days: number }[];
  blocked_examples: { store_id: string; reasons: string[] }[];
  export: Record<string, number>;
}

interface Balancing {
  business_date: string;
  by_currency: {
    currency: string;
    store_days: number;
    stale_store_days: number;
    out_of_balance: number;
    short: string;
    over: string;
  }[];
  top: {
    store_id: string;
    status: string;
    currency: string;
    variance_amount: string;
  }[];
  top_truncated: boolean;
}

/** The batch status, with the latest run (successful or not) that a rerun would repeat. */
type BatchFreshness = BatchStatus & {
  last_run?: { business_date: string; status: string } | null;
};

interface Eligible {
  count: number;
  cases: { case_id: string; case_number: string; amount: string; currency: string | null }[];
}

/** A change waiting for the person to confirm it. */
interface Pending {
  title: string;
  body: React.ReactNode;
  confirm: string;
  run: () => Promise<void>;
}

interface Exports {
  failed_batches: FailedBatch[];
  failed: number;
  pending: number;
  awaiting_ack: number;
}

interface Health {
  status: string;
  attention_total: number;
  attention: { name: string; status: string; detail: string }[];
}

interface Feeds {
  stale_after_hours: number;
  feeds: {
    source_system: string;
    state: string;
    last_accepted_at: string | null;
    received_24h: number;
    quarantined_total: number;
  }[];
  quarantine_reasons: { source_system: string; reason: string; records: number }[];
}

interface VoucherTotal {
  currency: string | null;
  vouchers: number;
  amount: string;
}

interface Cash {
  window_days: number;
  declarations: number;
  out_of_balance: number;
  short: string;
  over: string;
  vouchers_outstanding: VoucherTotal[];
  vouchers_expired: VoucherTotal[];
}

interface Activity {
  events: {
    seq: number;
    created_at: string;
    actor: string;
    event_type: string;
    description: string | null;
    case_id: string | null;
  }[];
}

interface Kpis {
  window_days: number;
  transactions: number;
  exceptions: number;
  flagged_transactions: number;
  exception_rate: number | null;
  accuracy: number | null;
  close_target_days: number;
  due_store_days: number;
  closed_on_time: number;
  timeliness: number | null;
}

interface Overview {
  generated_at: string;
  freshness: BatchFreshness | Failed | null;
  work: Work | Failed | null;
  store_days: StoreDays | Failed | null;
  audit_errors: AuditErrors | Failed | null;
  exports: Exports | Failed | null;
  health: Health | Failed | null;
  close: Close | Failed | null;
  balancing: Balancing | Failed | null;
  feeds: Feeds | Failed | null;
  cash: Cash | Failed | null;
  activity: Activity | Failed | null;
  kpis?: Kpis | Failed | null;
  agents?: AgentsSummary | Failed | null;
}

type Tone = 'ok' | 'warning' | 'error' | 'quiet';

const failed = (s: unknown): s is Failed => !!s && typeof s === 'object' && 'error' in s;
/** The section's data when it loaded, otherwise null. */
const ok = <T,>(s: T | Failed | null | undefined): T | null => (s && !failed(s) ? s : null);

const REFRESH_MS = 30_000;

const TONE_COLOR: Record<Tone, string> = {
  ok: 'var(--success)',
  warning: 'var(--warning)',
  error: 'var(--error)',
  quiet: 'var(--fg-tertiary)',
};

/** Read by screen readers only, so a colored mark is never the sole signal. */
const HIDDEN: React.CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
};

const HAIRLINE = '1px solid var(--border-light)';

const num = (v: string | number) => formatNumber(Number(v));

/** How late a case is, or how long until it is due, in words a reviewer reads at a glance. */
function slaText(r: QueueCase, now = Date.now()): string {
  if (!r.sla_due_at) return r.sla_state === 'breached' ? 'Past SLA' : 'No SLA';
  const hours = (new Date(r.sla_due_at).getTime() - now) / 3_600_000;
  const span = (h: number) =>
    h >= 48 ? `${Math.floor(h / 24)} days` : h >= 1 ? `${Math.floor(h)} h` : 'under 1 h';
  return hours < 0 ? `${span(-hours)} late` : `Due in ${span(hours)}`;
}

/** What the case is waiting on, from its status and the agent's investigation. */
function nextStep(r: QueueCase): { text: string; tone?: 'act' | 'wait' } {
  const agent = r.investigation_status ?? '';
  if (r.status === 'Pending Validation') return { text: 'Validate the fix', tone: 'act' };
  if (r.status === 'Resolving') return { text: 'Being resolved', tone: 'wait' };
  if (r.status === 'In Review' || agent === 'Ready for Decision')
    return {
      text: agent === 'Ready for Decision' ? 'Decide: agent prepared it' : 'Decide',
      tone: 'act',
    };
  if (agent === 'Awaiting Evidence') return { text: 'Waiting for source data', tone: 'wait' };
  if (agent === 'Awaiting Dependency') return { text: 'Waiting on another fix', tone: 'wait' };
  if (agent === 'In Progress') return { text: 'Agent investigating', tone: 'wait' };
  if (agent === 'Pending') return { text: 'Queued for the agent', tone: 'wait' };
  if (agent === 'Needs Review') return { text: 'Review needed', tone: 'act' };
  return { text: r.status };
}
const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
/** "Nov 2" for a business date (YYYY-MM-DD), read as a calendar date, not a UTC instant. */
const day = (iso: string) => formatBusinessDate(iso, { month: 'short', day: 'numeric' });
/** Time today, or date and time for anything older. */
const when = (iso: string | null) => {
  if (!iso) return 'never';
  const sameDay =
    formatDateTime(iso, { year: 'numeric', month: '2-digit', day: '2-digit' }) ===
    formatDateTime(new Date(), { year: 'numeric', month: '2-digit', day: '2-digit' });
  return sameDay
    ? formatDateTime(iso, { hour: 'numeric', minute: '2-digit' })
    : formatDateTime(iso, {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      });
};
const voucherText = (rows: VoucherTotal[]) =>
  rows.length
    ? rows
        .map((r) => `${caseMoney(r.amount, r.currency)} in ${plural(r.vouchers, 'voucher')}`)
        .join(', ')
    : 'None';

/* ---------- Small building blocks ---------- */

function Dot({ tone }: { tone: Tone }) {
  return (
    <span
      aria-hidden
      style={{
        width: 8,
        height: 8,
        borderRadius: 'var(--radius-pill)',
        background: TONE_COLOR[tone],
        flex: 'none',
      }}
    />
  );
}

/** A link to another screen, shown only to roles that can open it. */
function ScreenLink({ href, children }: { href: string; children: React.ReactNode }) {
  const canOpen = useCanOpen();
  if (!canOpen(href)) return null;
  return (
    <Link
      href={href}
      style={{
        fontSize: 'var(--text-sm)',
        fontWeight: 'var(--weight-medium)',
        color: 'var(--primary-text)',
      }}
    >
      {children}
    </Link>
  );
}

/** A card whose title row carries a link to the screen that owns the data. */
function Panel({
  title,
  href,
  linkLabel,
  flush,
  children,
}: {
  title: string;
  href?: string;
  linkLabel?: string;
  flush?: boolean;
  children: React.ReactNode;
}) {
  return (
    <Card
      flush={flush}
      title={
        <span
          className="cluster"
          style={{ justifyContent: 'space-between', alignItems: 'baseline', width: '100%' }}
        >
          <span>{title}</span>
          {href && linkLabel && <ScreenLink href={href}>{linkLabel}</ScreenLink>}
        </span>
      }
    >
      {children}
    </Card>
  );
}

/** One label and value on a hairline-separated row. */
function Row({
  label,
  value,
  tone,
}: {
  label: React.ReactNode;
  value: React.ReactNode;
  tone?: Tone;
}) {
  const alert = tone === 'warning' || tone === 'error';
  return (
    <div
      className="cluster"
      style={{
        justifyContent: 'space-between',
        alignItems: 'baseline',
        padding: 'var(--space-sm) 0',
        borderTop: HAIRLINE,
        fontSize: 'var(--text-sm)',
      }}
    >
      <span style={{ color: 'var(--fg-secondary)' }}>{label}</span>
      <span
        style={{
          fontWeight: 'var(--weight-semibold)',
          fontVariantNumeric: 'tabular-nums',
          color: alert ? TONE_COLOR[tone] : 'var(--fg)',
        }}
      >
        {value}
        {alert && <span style={HIDDEN}> (needs attention)</span>}
      </span>
    </div>
  );
}

/** A headline count. It takes a status color only when the number means something is late. */
function Tile({
  label,
  value,
  note,
  tone,
  change,
  onClick,
}: {
  label: string;
  value: number;
  note?: string;
  tone: 'error' | 'warning' | 'quiet';
  /** How much the count moved since the last visit, and when that was. */
  change?: { by: number; since: string };
  onClick?: () => void;
}) {
  const hot = value > 0 && tone !== 'quiet';
  const body = (
    <>
      <small>{label}</small>
      <b>
        {num(value)}
        {hot && <span style={HIDDEN}> (needs attention)</span>}
      </b>
      {change && change.by !== 0 && (
        <em
          style={{
            color:
              change.by < 0
                ? 'var(--success)'
                : tone === 'quiet'
                  ? 'var(--fg-secondary)'
                  : TONE_COLOR[tone],
          }}
        >
          {change.by > 0 ? `${num(change.by)} more` : `${num(-change.by)} fewer`} since{' '}
          {change.since}
        </em>
      )}
      {note && <em>{note}</em>}
    </>
  );
  const cls = `ac-tile${hot ? (tone === 'error' ? ' bad' : ' warn') : ''}`;
  return onClick ? (
    <button type="button" className={cls} onClick={onClick}>
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  );
}

/* ---------- Operations status board ---------- */

interface StatusLine {
  key: string;
  title: string;
  href: string;
  tone: Tone;
  state: string;
  details?: React.ReactNode[];
}

function statusLines(data: Overview, retry?: (b: FailedBatch) => void): StatusLine[] {
  const lines: StatusLine[] = [];
  const couldNotLoad = (key: string, title: string, href: string, s: Failed): StatusLine => ({
    key,
    title,
    href,
    tone: 'warning',
    state: 'Not loaded',
    details: [s.error],
  });

  if (data.store_days) {
    const s = ok(data.store_days);
    if (!s)
      lines.push(couldNotLoad('days', 'Store days', '/store-days', data.store_days as Failed));
    else
      lines.push({
        key: 'days',
        title: 'Store days',
        href: '/store-days',
        tone: s.late_total || s.stuck_total ? 'warning' : 'ok',
        state: s.late_total
          ? `${num(s.late_total)} of ${num(s.expected_stores)} late for ${day(s.business_date)}`
          : `All ${num(s.expected_stores)} in for ${day(s.business_date)}`,
        details: [
          ...(s.stuck_total
            ? [
                `${s.stuck_total}${s.stuck_truncated ? '+' : ''} open for 3 days or more:`,
                ...s.stuck.map(
                  (d) =>
                    `${d.store_id}, ${day(d.business_date)}: open ${d.days_open} days. ${d.holding_back[0] ?? ''}`
                ),
              ]
            : []),
        ],
      });
  }

  if (data.audit_errors) {
    const s = ok(data.audit_errors);
    if (!s)
      lines.push(
        couldNotLoad('errors', 'Audit errors', '/audit-errors', data.audit_errors as Failed)
      );
    else
      lines.push({
        key: 'errors',
        title: 'Audit errors',
        href: '/audit-errors',
        tone: s.open_total ? 'quiet' : 'ok',
        state: s.open_total
          ? `${num(s.open_total)} open in ${plural(s.open_types, 'type')}`
          : 'None open',
        details: s.top.slice(0, 3).map((e) => `${e.label}: ${num(e.open_count)}`),
      });
  }

  if (data.exports) {
    const s = ok(data.exports);
    if (!s) lines.push(couldNotLoad('exports', 'Exports', '/exports', data.exports as Failed));
    else {
      const waiting = [
        s.pending && `${num(s.pending)} pending`,
        s.awaiting_ack && `${num(s.awaiting_ack)} awaiting acknowledgment`,
      ].filter(Boolean) as string[];
      lines.push({
        key: 'exports',
        title: 'Exports',
        href: '/exports',
        tone: s.failed ? 'error' : 'ok',
        state: s.failed ? `${plural(s.failed, 'batch', 'batches')} failed` : 'Delivering',
        details: [
          ...(s.failed_batches ?? []).map((b) => (
            <span
              key={b.id}
              className="cluster"
              style={{
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 'var(--space-sm)',
              }}
            >
              <span>
                {b.destination}, {datasetLabel(b.dataset)}: {b.error ?? 'delivery failed'}
                {b.retries ? ` (retried ${b.retries}x)` : ''}
              </span>
              {retry && (
                <Button size="sm" onClick={() => retry(b)}>
                  Retry
                </Button>
              )}
            </span>
          )),
          ...(waiting.length ? [waiting.join(', ')] : []),
        ],
      });
    }
  }

  if (data.health) {
    const s = ok(data.health);
    if (!s)
      lines.push(
        couldNotLoad('health', 'System health', '/diagnostics/health', data.health as Failed)
      );
    else
      lines.push({
        key: 'health',
        title: 'System health',
        href: '/diagnostics/health',
        tone: s.status === 'critical' ? 'error' : s.status === 'warning' ? 'warning' : 'ok',
        state: s.attention_total
          ? `${plural(s.attention_total, 'check needs', 'checks need')} attention`
          : 'All checks pass',
        details: s.attention.map((h) => `${h.name}: ${h.detail}`),
      });
  }

  if (data.feeds) {
    const s = ok(data.feeds);
    if (!s)
      lines.push(
        couldNotLoad('feeds', 'Data feeds', '/diagnostics/health?tab=feeds', data.feeds as Failed)
      );
    else {
      const behind = s.feeds.filter((f) => f.state !== 'Current');
      lines.push({
        key: 'feeds',
        title: 'Data feeds',
        href: '/diagnostics/health?tab=feeds',
        tone: behind.length ? 'warning' : 'ok',
        state: behind.length
          ? `${behind.length} of ${s.feeds.length} behind`
          : `${s.feeds.length} current`,
        details: [
          ...behind.map(
            (f) =>
              `${sourceLabel(f.source_system)}: ${f.state.toLowerCase()}, last accepted ${when(f.last_accepted_at)}${
                f.quarantined_total ? `, ${num(f.quarantined_total)} held` : ''
              }`
          ),
          ...s.quarantine_reasons.map(
            (r) => `${sourceLabel(r.source_system)} held ${num(r.records)} this week: ${r.reason}`
          ),
        ],
      });
    }
  }
  return lines;
}

type FeedFilter = 'all' | 'alerts' | 'activity';
type FeedEvent = Activity['events'][number];

const ALERT_DETAILS = 3;

/** Events grouped under Today, Yesterday or their date, newest first as they arrive. */
function eventDays(events: FeedEvent[]): [string, FeedEvent[]][] {
  const key = (d: Date | string) =>
    formatDateTime(d, { year: 'numeric', month: '2-digit', day: '2-digit' });
  const today = key(new Date());
  const yesterday = key(new Date(Date.now() - 86_400_000));
  const groups = new Map<string, FeedEvent[]>();
  for (const e of events) {
    const k = key(e.created_at);
    const label =
      k === today
        ? 'Today'
        : k === yesterday
          ? 'Yesterday'
          : formatDateTime(e.created_at, { weekday: 'short', month: 'short', day: 'numeric' });
    groups.set(label, [...(groups.get(label) ?? []), e]);
  }
  return [...groups];
}

/** One open alert: what is wrong in a line, its first few details, the rest on request. */
function FeedAlert({ line }: { line: StatusLine }) {
  const [open, setOpen] = useState(false);
  const details = line.details ?? [];
  const shown = open ? details : details.slice(0, ALERT_DETAILS);
  const hidden = details.length - shown.length;
  return (
    <article className={`cc-feed-alert ${line.tone}`}>
      <div className="cc-feed-alert-head">
        <Dot tone={line.tone} />
        <b>{line.title}</b>
        <span className="cc-feed-alert-state" style={{ color: TONE_COLOR[line.tone] }}>
          {line.state}
        </span>
        <ScreenLink href={line.href}>Open</ScreenLink>
      </div>
      {shown.length > 0 && (
        <ul className="cc-feed-details">
          {shown.map((d, j) => (
            <li key={j}>{d}</li>
          ))}
        </ul>
      )}
      {(hidden > 0 || open) && details.length > ALERT_DETAILS && (
        <button type="button" className="link-button cc-feed-more" onClick={() => setOpen(!open)}>
          {open ? 'Show fewer' : `Show ${num(hidden)} more`}
        </button>
      )}
    </article>
  );
}

/**
 * The live feed: open alerts pinned on top, then audit events as they happen. Events that arrive
 * while the page is open are marked New. It fills the height beside the work queue and scrolls
 * inside, so the two columns end level.
 */
function LiveFeed({
  data,
  lines,
  updatedAt,
  refreshing,
}: {
  data: Activity | Failed | null;
  lines: StatusLine[];
  updatedAt: Date | null;
  refreshing: boolean;
}) {
  const [filter, setFilter] = useState<FeedFilter>('all');
  const events = data && !failed(data) ? data.events : [];
  const known = useRef<Set<number> | null>(null);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  useEffect(() => {
    if (!data || failed(data)) return;
    const ids = data.events.map((e) => e.seq);
    if (known.current === null) {
      known.current = new Set(ids);
      return;
    }
    const seen = known.current;
    const added = ids.filter((id) => !seen.has(id));
    if (!added.length) return;
    added.forEach((id) => seen.add(id));
    setFresh((prev) => new Set([...prev, ...added]));
  }, [data]);

  const alerts = lines.filter(
    (l) => l.tone === 'warning' || l.tone === 'error' || (l.details?.length ?? 0) > 0
  );
  const normal = lines.filter((l) => !alerts.includes(l));
  const showAlerts = filter !== 'activity';
  const showEvents = filter !== 'alerts';
  const tabs: { key: FeedFilter; label: string }[] = [
    { key: 'all', label: 'All' },
    { key: 'alerts', label: alerts.length ? `Alerts (${alerts.length})` : 'Alerts' },
    { key: 'activity', label: 'Activity' },
  ];

  return (
    <section className="card cc-feed" aria-label="Live feed">
      <h2 className="card-title">
        <span
          className="cluster"
          style={{ justifyContent: 'space-between', alignItems: 'center', width: '100%' }}
        >
          <span className="cc-feed-live">
            <span className={`cc-pulse${refreshing ? ' busy' : ''}`} aria-hidden />
            Live feed
          </span>
          {updatedAt && (
            <span className="cc-feed-updated">
              Updated{' '}
              {formatDateTime(updatedAt, { hour: 'numeric', minute: '2-digit', second: '2-digit' })}
            </span>
          )}
        </span>
      </h2>
      <div className="cc-feed-tabs" role="group" aria-label="Feed filter">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            aria-pressed={filter === t.key}
            className={filter === t.key ? 'on' : ''}
            onClick={() => setFilter(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="cc-feed-body">
        {showAlerts && alerts.length > 0 && (
          <div className="cc-feed-group">
            {filter === 'all' && <h3 className="cc-feed-heading">Open alerts</h3>}
            {alerts.map((l) => (
              <FeedAlert key={l.key} line={l} />
            ))}
          </div>
        )}
        {showAlerts && normal.length > 0 && (
          <p className="cc-feed-normal">
            <span>Running normally:</span>
            {normal.map((l) => (
              <span key={l.key}>
                <Dot tone={l.tone} /> <b>{l.title}</b> {l.state}
              </span>
            ))}
          </p>
        )}
        {showAlerts && filter === 'alerts' && alerts.length === 0 && (
          <p className="cc-feed-empty">No open alerts. Every system is running normally.</p>
        )}
        {showEvents && data && failed(data) && <p className="cc-feed-empty">{data.error}</p>}
        {showEvents && data && !failed(data) && events.length === 0 && (
          <p className="cc-feed-empty">No activity recorded yet.</p>
        )}
        {showEvents &&
          eventDays(events).map(([label, dayEvents]) => (
            <div key={label} className="cc-feed-group">
              <h3 className="cc-feed-heading">{label}</h3>
              <ol className="cc-feed-events">
                {dayEvents.map((e) => (
                  <li key={e.seq} className="cc-feed-event">
                    <time dateTime={e.created_at}>
                      {formatDateTime(e.created_at, { hour: 'numeric', minute: '2-digit' })}
                    </time>
                    <p>
                      <b>{actorLabel(e.actor)}</b>{' '}
                      {e.description
                        ? humanizeCodesInText(e.description)
                        : humanizeKey(e.event_type)}
                      {fresh.has(e.seq) && <span className="cc-feed-new">New</span>}
                    </p>
                  </li>
                ))}
              </ol>
            </div>
          ))}
      </div>
      <div className="cc-feed-foot">
        <ScreenLink href="/audit">Open the Audit Trail</ScreenLink>
      </div>
    </section>
  );
}

/* ---------- Close readiness ---------- */

const EXPORT_ORDER = ['Final', 'Exported', 'In progress', 'Not exported'];
const EXPORT_LABEL: Record<string, string> = {
  Final: 'Acknowledged',
  Exported: 'Sent, awaiting acknowledgment',
  'In progress': 'Sending',
  'Not exported': 'Not exported yet',
};

/**
 * How far the business date is from closed. One bar shows the whole date at once: closed in navy,
 * ready in green, blocked in amber, and stores that have not opened a day left empty.
 */
function CloseStrip({ data }: { data: Close | Failed }) {
  if (failed(data)) {
    return (
      <Panel title="Close" href="/store-days" linkLabel="Open Store Days">
        <p className="page-sub">{data.error}</p>
      </Panel>
    );
  }
  const notOpened = Math.max(0, data.expected_stores - data.opened);
  const others = Math.max(0, data.opened - data.closed - data.ready - data.blocked);
  const total = Math.max(data.closed + data.ready + data.blocked + others + notOpened, 1);
  const parts = [
    { key: 'closed', label: 'Closed', n: data.closed, color: 'var(--primary)' },
    { key: 'ready', label: 'Operationally ready', n: data.ready, color: 'var(--success)' },
    { key: 'blocked', label: 'Blocked', n: data.blocked, color: 'var(--warning)' },
    { key: 'other', label: 'Not checked', n: others, color: 'var(--fg-tertiary)' },
    { key: 'none', label: 'No store day yet', n: notOpened, color: 'var(--border)' },
  ].filter((p) => p.n > 0);
  const done = data.closed === total;
  const exportRows = EXPORT_ORDER.filter((k) => data.export[k]);
  return (
    <Panel
      title={`Close for ${day(data.business_date)}`}
      href="/store-days"
      linkLabel="Open Store Days"
    >
      <div className="stack" style={{ display: 'flex', flexDirection: 'column' }}>
        <p style={{ margin: 0, fontSize: 'var(--text-base)' }}>
          <b>
            {num(data.closed)} of {num(total)}
          </b>{' '}
          store days closed.
          {done
            ? ' The business date is fully closed.'
            : ` ${num(data.ready)} operationally ready, ${num(data.blocked)} held at the source boundary${
                notOpened ? `, ${num(notOpened)} with no store day yet` : ''
              }.`}
        </p>
        <div
          role="img"
          aria-label={parts.map((p) => `${p.label}: ${p.n}`).join(', ')}
          style={{
            display: 'flex',
            height: 10,
            borderRadius: 'var(--radius-pill)',
            overflow: 'hidden',
            background: 'var(--bg-tertiary)',
            gap: 2,
          }}
        >
          {parts.map((p) => (
            <div
              key={p.key}
              title={`${p.label}: ${p.n}`}
              style={{ flex: p.n, background: p.color }}
            />
          ))}
        </div>
        <ul
          className="cluster"
          style={{
            listStyle: 'none',
            margin: 0,
            padding: 0,
            gap: 'var(--space-lg)',
            rowGap: 'var(--space-xs)',
            fontSize: 'var(--text-sm)',
            color: 'var(--fg-secondary)',
          }}
        >
          {parts.map((p) => (
            <li
              key={p.key}
              className="cluster"
              style={{ gap: 'var(--space-xs)', alignItems: 'center' }}
            >
              <span
                aria-hidden
                style={{ width: 10, height: 10, borderRadius: 2, background: p.color }}
              />
              {p.label} <b style={{ color: 'var(--fg)' }}>{num(p.n)}</b>
            </li>
          ))}
        </ul>
        {(data.blocked > 0 || exportRows.length > 0) && (
          <div style={grid(260)}>
            {data.blocked > 0 && (
              <div>
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                  What is blocking
                </div>
                {data.blocked_reasons.map((r) => (
                  <Row key={r.reason} label={r.reason} value={plural(r.store_days, 'store day')} />
                ))}
                {data.blocked_examples.length > 0 && (
                  <ul
                    className="summary-list"
                    aria-label="Example store days blocked from closing"
                    style={{ margin: 'var(--space-sm) 0 0', fontSize: 'var(--text-xs)' }}
                  >
                    {data.blocked_examples.slice(0, 3).map((example) => (
                      <li key={example.store_id}>
                        <Link
                          href={`/store-days/${encodeURIComponent(example.store_id)}/${encodeURIComponent(data.business_date)}`}
                        >
                          Review {example.store_id}
                        </Link>
                        <span className="page-sub"> · {example.reasons.join('; ')}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {exportRows.length > 0 && (
              <div>
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                  Export of closed days
                </div>
                {exportRows.map((k) => (
                  <Row key={k} label={EXPORT_LABEL[k] ?? k} value={num(data.export[k])} />
                ))}
              </div>
            )}
          </div>
        )}
        {data.unchecked > 0 && (
          <p className="page-sub" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
            {num(data.unchecked)} more open store days were not checked here. See Store Days for all
            of them.
          </p>
        )}
      </div>
    </Panel>
  );
}

function BalancingStrip({ data }: { data: Balancing | Failed }) {
  if (failed(data)) {
    return (
      <Panel title="Store-day Over/Short" href="/store-days" linkLabel="Open Store Days">
        <p className="page-sub">{data.error}</p>
      </Panel>
    );
  }
  const storeDays = data.by_currency.reduce((total, row) => total + row.store_days, 0);
  const staleDays = data.by_currency.reduce((total, row) => total + row.stale_store_days, 0);
  const outOfBalance = data.by_currency.reduce((total, row) => total + row.out_of_balance, 0);
  const topCurrencies = Array.from(new Set(data.top.map((row) => row.currency)));
  return (
    <Panel
      title={`Over/Short for ${day(data.business_date)}`}
      href="/store-days"
      linkLabel="Open Store Days"
    >
      {data.by_currency.length === 0 ? (
        <p className="page-sub">
          No current Over/Short totals are available for this business date.
        </p>
      ) : (
        <div className="stack">
          {data.by_currency.map((row) => (
            <div
              className="cluster"
              key={row.currency}
              style={{ justifyContent: 'space-between', fontSize: 'var(--text-sm)' }}
            >
              <b>{row.currency}</b>
              <span>
                Short {caseMoney(row.short, row.currency)} · Over{' '}
                {caseMoney(row.over, row.currency)}
              </span>
            </div>
          ))}
          <p className="page-sub" style={{ margin: 0 }}>
            {num(outOfBalance)} of {num(storeDays)} current store-day totals have a difference.
            {staleDays > 0 && ` ${num(staleDays)} more have stale totals and need recalculation.`}
          </p>
          {data.top.length > 0 && (
            <div>
              <Button
                size="sm"
                variant="secondary"
                onClick={() =>
                  downloadCsv(
                    `over-short-largest-differences-${data.business_date}.csv`,
                    ['Business date', 'Store', 'Status', 'Currency', 'Difference', 'Amount'],
                    data.top.map((row) => {
                      const variance = Number(row.variance_amount);
                      return [
                        data.business_date,
                        row.store_id,
                        row.status,
                        row.currency,
                        variance > 0 ? 'Short' : 'Over',
                        Math.abs(variance).toFixed(2),
                      ];
                    })
                  )
                }
              >
                Download listed differences
              </Button>
              {topCurrencies.map((currency) => (
                <div key={currency}>
                  <p className="page-sub" style={{ margin: 'var(--space-sm) 0 var(--space-xs)' }}>
                    Largest {currency} differences
                  </p>
                  {data.top
                    .filter((row) => row.currency === currency)
                    .map((row) => {
                      const variance = Number(row.variance_amount);
                      const amount = Math.abs(variance).toFixed(2);
                      const href = [
                        '/store-days',
                        encodeURIComponent(row.store_id),
                        encodeURIComponent(data.business_date),
                      ].join('/');
                      const registerHref =
                        `/summaries?tab=cashier&store_id=${encodeURIComponent(row.store_id)}` +
                        `&business_date=${encodeURIComponent(data.business_date)}` +
                        '&group_by=register&source=store-day';
                      return (
                        <Row
                          key={`${currency}:${row.store_id}`}
                          label={
                            <span
                              className="cluster"
                              style={{ gap: 'var(--space-xs)', alignItems: 'baseline' }}
                            >
                              <span>
                                <Link href={`${href}?tab=analysis`}>{row.store_id}</Link>{' '}
                                <small className="page-sub">{row.status}</small>
                              </span>
                              <Link className="page-sub" href={registerHref}>
                                Registers
                              </Link>
                            </span>
                          }
                          value={`${variance > 0 ? 'Short' : 'Over'} ${caseMoney(amount, row.currency)}`}
                          tone="warning"
                        />
                      );
                    })}
                </div>
              ))}
              {data.top_truncated && (
                <p className="page-sub" style={{ margin: 'var(--space-xs) 0 0' }}>
                  More differences are available in Store Days.
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

function MissingTransactionsStrip({ data }: { data: StoreDays | Failed }) {
  if (failed(data)) {
    return (
      <Panel title="Missing transaction numbers" href="/store-days" linkLabel="Open Store Days">
        <p className="page-sub">{data.error}</p>
      </Panel>
    );
  }
  const summary = data.missing_transactions;
  return (
    <Panel
      title={`Missing transaction numbers for ${day(data.business_date)}`}
      href="/store-days"
      linkLabel="Open Store Days"
    >
      {summary.numbers === 0 ? (
        <p className="page-sub">No unresolved transaction number gaps were found.</p>
      ) : (
        <div className="stack-sm">
          <p className="page-sub" style={{ margin: 0 }}>
            {num(summary.numbers)} unresolved transaction number{summary.numbers === 1 ? '' : 's'}
            {' across '}
            {num(summary.store_days)} store day{summary.store_days === 1 ? '' : 's'}.
          </p>
          {summary.top.map((row) => (
            <Row
              key={row.store_id}
              label={
                <Link
                  href={`/store-days/${encodeURIComponent(row.store_id)}/${encodeURIComponent(data.business_date)}?tab=missing`}
                >
                  Review {row.store_id}
                </Link>
              }
              value={plural(row.missing, 'missing number')}
              tone="warning"
            />
          ))}
          {summary.top_truncated && (
            <p className="page-sub" style={{ margin: 0 }}>
              More affected stores are listed in Store Days.
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}

/* ---------- Trends ---------- */

/** Cases raised per business day, on one scale. The busiest day is drawn in full navy. */
function Trend({ days }: { days: { date: string; count: number }[] }) {
  if (!days.length) return <p className="page-sub">No cases raised in this period.</p>;
  const max = Math.max(...days.map((d) => d.count), 1);
  const total = days.reduce((sum, d) => sum + d.count, 0);
  return (
    <div className="stack-sm" style={{ display: 'flex', flexDirection: 'column' }}>
      <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--fg-secondary)' }}>
        <b style={{ color: 'var(--fg)' }}>{num(total)}</b> raised, about{' '}
        {(total / days.length).toFixed(1)} a day
      </p>
      <div
        role="img"
        aria-label={`Cases raised per business day from ${day(days[0].date)} to ${day(days[days.length - 1].date)}; ${total} in total`}
        style={{
          display: 'flex',
          alignItems: 'flex-end',
          gap: 3,
          height: 96,
          borderBottom: '1px solid var(--border)',
        }}
      >
        {days.map((d) => (
          <div
            key={d.date}
            title={`${day(d.date)}: ${d.count}`}
            style={{
              flex: 1,
              height: `${Math.max(4, (d.count / max) * 100)}%`,
              background:
                d.count === max
                  ? 'var(--primary)'
                  : 'color-mix(in oklab, var(--primary) 45%, var(--bg-secondary))',
              borderRadius: '2px 2px 0 0',
            }}
          />
        ))}
      </div>
      <div
        className="cluster"
        style={{
          justifyContent: 'space-between',
          fontSize: 'var(--text-xs)',
          color: 'var(--fg-tertiary)',
        }}
      >
        <span>{day(days[0].date)}</span>
        <span>{day(days[days.length - 1].date)}</span>
      </div>
    </div>
  );
}

/** A ranked list with a bar per row, so the leader is obvious at a glance. */
function Ranked({ rows }: { rows: Hotspot[] }) {
  if (!rows.length) return <p className="page-sub">No open cases.</p>;
  const max = Math.max(...rows.map((r) => r.open), 1);
  return (
    <ol style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {rows.map((r, i) => (
        <li
          key={r.name}
          style={{ padding: 'var(--space-sm) 0', borderTop: i ? HAIRLINE : undefined }}
        >
          <div
            className="cluster"
            style={{
              justifyContent: 'space-between',
              alignItems: 'baseline',
              fontSize: 'var(--text-sm)',
            }}
          >
            <span>{r.name}</span>
            <span style={{ fontVariantNumeric: 'tabular-nums' }}>
              {r.past_sla > 0 && (
                <span
                  style={{
                    color: 'var(--error)',
                    fontSize: 'var(--text-xs)',
                    marginRight: 'var(--space-sm)',
                  }}
                >
                  {r.past_sla} past SLA
                </span>
              )}
              <b>{num(r.open)}</b>
            </span>
          </div>
          <div
            aria-hidden
            style={{
              marginTop: 'var(--space-xs)',
              height: 4,
              width: `${Math.max(4, (r.open / max) * 100)}%`,
              background: 'var(--primary)',
              borderRadius: 'var(--radius-pill)',
            }}
          />
        </li>
      ))}
    </ol>
  );
}

const grid = (min: number): React.CSSProperties => ({
  display: 'grid',
  gap: 'var(--space-md)',
  gridTemplateColumns: `repeat(auto-fit, minmax(min(100%, ${min}px), 1fr))`,
  alignItems: 'start',
});

/** Ongoing monitoring: how accurate, how exception-prone and how timely the audit has been lately. */
function KpiStrip({ data }: { data: Kpis | Failed }) {
  if (failed(data)) return null;
  const pct = (v: number | null) => (v === null ? '—' : `${v}%`);
  const cards = [
    {
      title: 'Transaction accuracy',
      value: pct(data.accuracy),
      note: `${formatNumber(data.flagged_transactions)} of ${formatNumber(data.transactions)} transactions flagged`,
    },
    {
      title: 'Exception rate',
      value: data.exception_rate === null ? '—' : `${data.exception_rate} per 1,000`,
      note: 'Exceptions raised per 1,000 transactions',
    },
    {
      title: 'Timeliness',
      value: pct(data.timeliness),
      note: `${data.closed_on_time} of ${data.due_store_days} store days closed within ${data.close_target_days} days`,
    },
  ];
  return (
    <Group title={`Ongoing monitoring, last ${data.window_days} days`}>
      <div style={grid(240)}>
        {cards.map((k) => (
          <Panel key={k.title} title={k.title}>
            <b style={{ fontSize: 'var(--text-xl)', color: 'var(--fg)' }}>{k.value}</b>
            <p className="page-sub">{k.note}</p>
          </Panel>
        ))}
      </div>
    </Group>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section
      aria-label={title}
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-sm)' }}
    >
      <h2
        style={{
          margin: 0,
          fontSize: 'var(--text-lg)',
          fontWeight: 'var(--weight-semibold)',
          color: 'var(--fg)',
        }}
      >
        {title}
      </h2>
      {children}
    </section>
  );
}

/* ---------- Page ---------- */

export function CommandCenter() {
  const router = useRouter();
  const canOpen = useCanOpen();
  const [data, setData] = useState<Overview | null>(null);
  const [businessDate, setBusinessDate] = useState('');
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [eligible, setEligible] = useState<Eligible | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [assigning, setAssigning] = useState<string | null>(null);
  const { me } = useMe();
  const toast = useToast();

  // Since your last visit: the picture this browser kept when you last left the page.
  const userKey = me?.user ?? null;
  const [baseline, setBaseline] = useState<Seen | null>(null);
  const [fromLastVisit, setFromLastVisit] = useState(false);
  const started = useRef(false);
  const latest = useRef<Seen | null>(null);
  const overviewRequestId = useRef(0);
  const current = useMemo(
    () =>
      data
        ? snapshot(
            {
              counts: ok(data.work)?.counts,
              queue: ok(data.work)?.queue ?? [],
              failedExports: ok(data.exports)?.failed_batches,
              feeds: ok(data.feeds)?.feeds,
              close: ok(data.close),
            },
            updatedAt ?? new Date()
          )
        : null,
    [data, updatedAt]
  );
  useEffect(() => {
    if (!current || !userKey) return;
    latest.current = current;
    if (started.current) return;
    started.current = true;
    const stored = readSeen(userKey);
    setBaseline(stored ?? current);
    setFromLastVisit(!!stored);
    if (!stored) writeSeen(userKey, current);
  }, [current, userKey]);
  useEffect(() => {
    if (!userKey) return;
    const save = () => {
      if (latest.current) writeSeen(userKey, latest.current);
    };
    const onHide = () => {
      if (document.hidden) save();
    };
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', save);
    return () => {
      save();
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('pagehide', save);
    };
  }, [userKey]);
  const markSeen = () => {
    if (!current || !userKey) return;
    setBaseline(current);
    setFromLastVisit(false);
    writeSeen(userKey, current);
  };
  const changed = baseline && current ? changes(baseline, current) : [];
  const since = baseline ? when(baseline.at) : '';
  const moved = (k: Counter) => {
    const a = baseline?.counts[k];
    const b = current?.counts[k];
    return a === undefined || b === undefined ? undefined : { by: b - a, since };
  };

  // What this person may do from here. The server checks every action again.
  const role = me?.role ?? '';
  const prioritizeStoreAudit = role === 'analyst';
  const may = {
    assign: ['finance', 'it', 'analyst', 'admin'].includes(role) && canOpen('/actions'),
    approve: ['finance', 'admin'].includes(role) && canOpen('/actions'),
    retry: ['it', 'admin'].includes(role) && canOpen('/exports'),
    rerun: ['it', 'admin'].includes(role) && canOpen('/imports'),
  };

  const load = useCallback(
    async (requestedDate?: string) => {
      const requestId = ++overviewRequestId.current;
      setRefreshing(true);
      try {
        const queryDate = new URLSearchParams(window.location.search).get('business_date') || '';
        const selectedDate =
          requestedDate !== undefined ? requestedDate : businessDate || queryDate;
        const { data: overview } = await api.get<Overview>('/api/command-center', {
          params: selectedDate ? { business_date: selectedDate } : undefined,
        });
        if (requestId !== overviewRequestId.current) return;
        setData(overview);
        setUpdatedAt(new Date());
        setError('');
      } catch {
        if (requestId === overviewRequestId.current) {
          setError('The Command Center could not be loaded. Check your connection and retry.');
        }
      } finally {
        if (requestId === overviewRequestId.current) setRefreshing(false);
      }
    },
    [businessDate]
  );
  useLive(load, REFRESH_MS);

  const chooseBusinessDate = (value: string) => {
    setBusinessDate(value);
    setData(null);
    setUpdatedAt(null);
    setError('');
    const url = new URL(window.location.href);
    if (value) url.searchParams.set('business_date', value);
    else url.searchParams.delete('business_date');
    window.history.replaceState(null, '', url);
    void load(value);
  };
  useEffect(() => {
    const date = new URLSearchParams(window.location.search).get('business_date');
    if (date) setBusinessDate(date);
  }, []);

  // One-click approvals are a Finance feature; anyone else never asks for them.
  const loadEligible = useCallback(async () => {
    try {
      setEligible((await api.get<Eligible>('/api/agent/eligible')).data);
    } catch {
      setEligible(null);
    }
  }, []);
  useEffect(() => {
    if (may.approve && data) void loadEligible();
  }, [may.approve, data, loadEligible]);

  const reason = (e: unknown) =>
    (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  const failText = (e: unknown, fallback: string) => {
    const d = reason(e);
    return typeof d === 'string' ? d : fallback;
  };

  const assignToMe = async (r: QueueCase) => {
    setAssigning(r.id);
    try {
      const res = await api.post<{ ok: number; skipped: { reason: string }[] }>(
        '/api/action-center/bulk',
        { action: 'assign', ids: [r.id], params: { assignee: 'me' } }
      );
      if (res.data.ok) {
        toast(`${r.case_number} is assigned to you.`, 'success');
        await load();
      } else
        toast(
          `${r.case_number} was not assigned: ${res.data.skipped[0]?.reason ?? 'skipped'}.`,
          'error'
        );
    } catch (e) {
      toast(failText(e, `${r.case_number} could not be assigned.`), 'error');
    } finally {
      setAssigning(null);
    }
  };

  const confirmApprove = (list: Eligible) =>
    setPending({
      title: `Approve ${plural(list.cases.length, 'case')}`,
      confirm: `Approve ${plural(list.cases.length, 'case')}`,
      body: (
        <div className="stack-sm" style={{ display: 'flex', flexDirection: 'column' }}>
          <p style={{ margin: 0 }}>
            The investigator agent prepared these and found complete evidence. Each is a timing
            difference that moves no money. The policy is checked again for every case, and any that
            no longer qualify are skipped.
          </p>
          <ul style={{ margin: 0, paddingLeft: 'var(--space-lg)', fontSize: 'var(--text-sm)' }}>
            {list.cases.map((x) => (
              <li key={x.case_id}>
                {x.case_number}, exception {caseMoney(x.amount, x.currency)}
              </li>
            ))}
          </ul>
        </div>
      ),
      run: async () => {
        const res = await api.post<{
          ok: number;
          skipped_count: number;
          skipped: { reason: string }[];
        }>('/api/action-center/bulk', { action: 'approve', ids: list.cases.map((x) => x.case_id) });
        const { ok: approved, skipped_count } = res.data;
        toast(
          skipped_count
            ? `Approved ${approved}. ${skipped_count} skipped: ${res.data.skipped[0]?.reason ?? 'see the Action Center'}.`
            : `Approved ${plural(approved, 'case')}.`,
          approved ? 'success' : 'error'
        );
        void loadEligible();
      },
    });

  const confirmRetry = (b: FailedBatch) =>
    setPending({
      title: `Retry delivery to ${b.destination}`,
      confirm: 'Retry delivery',
      body: (
        <p style={{ margin: 0 }}>
          This sends the {datasetLabel(b.dataset).toLowerCase()} batch to {b.destination} again. The
          last attempt failed with: {b.error ?? 'no error recorded'}.
        </p>
      ),
      run: async () => {
        const res = await api.post<{ status?: string }>(`/api/exports/batches/${b.id}/retry`);
        const status = res.data?.status;
        toast(
          status === 'Failed'
            ? `Delivery to ${b.destination} failed again.`
            : `Delivered to ${b.destination}.`,
          status === 'Failed' ? 'error' : 'success'
        );
      },
    });

  const confirmRerun = (businessDate: string) =>
    setPending({
      title: `Rerun the batch for ${day(businessDate)}`,
      confirm: 'Rerun batch',
      body: (
        <p style={{ margin: 0 }}>
          This loads {businessDate} again, re-runs matching and audit, and raises cases for anything
          new. Existing decisions are kept. It can take a few minutes.
        </p>
      ),
      run: async () => {
        const res = await api.post<{ status?: string }>('/api/batch/run', {
          business_date: businessDate,
          rerun: true,
        });
        toast(
          res.data?.status === 'Failed'
            ? `The batch for ${day(businessDate)} failed again. See Imports for the error.`
            : `The batch for ${day(businessDate)} finished.`,
          res.data?.status === 'Failed' ? 'error' : 'success'
        );
      },
    });

  const runPending = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      await pending.run();
      setPending(null);
      await load();
    } catch (e) {
      toast(
        failText(e, `${pending.title} did not work. Try again or open the related screen.`),
        'error'
      );
    } finally {
      setBusy(false);
    }
  };

  const work = ok(data?.work);
  const c = work?.counts;
  const storeDays = ok(data?.store_days);
  const cash = ok(data?.cash);
  const hasDashboardPanel = Boolean(
    data &&
    [
      data.freshness,
      data.work,
      data.store_days,
      data.audit_errors,
      data.exports,
      data.health,
      data.close,
      data.balancing,
      data.feeds,
      data.cash,
      data.activity,
      data.kpis,
      data.agents,
    ].some((section) => section != null)
  );
  const sd = storeDays;
  const errs = ok(data?.audit_errors);
  const exp = ok(data?.exports);
  const health = ok(data?.health);
  const feedsOk = ok(data?.feeds);
  const bal = ok(data?.balancing);
  const close = ok(data?.close);
  const agentsOk = ok(data?.agents);
  const outOfBalance = bal?.by_currency?.reduce((t, r) => t + r.out_of_balance, 0) ?? 0;
  const feedsBehind = feedsOk?.feeds?.filter((f) => f.state !== 'Current').length ?? 0;
  const F: Record<string, Focus> = {
    breached: {
      key: 'breached',
      label: 'Past SLA',
      value: c?.sla_breached ?? 0,
      href: '/actions',
      hot: 'error',
    },
    decide: {
      key: 'decide',
      label: 'Waiting for a decision',
      value: c?.needs_decision ?? 0,
      note: c?.agent_prepared ? `${num(c.agent_prepared)} prepared by agents` : undefined,
      href: '/actions',
      hot: 'warning',
    },
    approve: {
      key: 'approve',
      label: 'Ready to approve',
      value: eligible?.count ?? 0,
      note: 'Agent-prepared, no money moves',
      href: '/actions',
      hot: 'warning',
    },
    unassigned: {
      key: 'unassigned',
      label: 'Unassigned',
      value: c?.unassigned ?? 0,
      href: '/actions',
      hot: 'warning',
    },
    late: {
      key: 'late',
      label: 'Late stores',
      value: sd?.late_total ?? 0,
      note: sd ? `of ${num(sd.expected_stores)} expected` : undefined,
      href: '/store-days',
      hot: 'warning',
    },
    gaps: {
      key: 'gaps',
      label: 'Missing transaction numbers',
      value: sd?.missing_transactions?.numbers ?? 0,
      href: '/store-days',
      hot: 'warning',
    },
    diff: {
      key: 'diff',
      label: 'Store days out of balance',
      value: outOfBalance,
      href: '/store-days',
      hot: 'warning',
    },
    blocked: {
      key: 'blocked',
      label: 'Blocked from closing',
      value: close?.blocked ?? 0,
      href: '/store-days',
      hot: 'warning',
    },
    errors: {
      key: 'errors',
      label: 'Open audit errors',
      value: errs?.open_total ?? 0,
      href: '/audit-errors',
    },
    failedExports: {
      key: 'fx',
      label: 'Failed exports',
      value: exp?.failed ?? 0,
      href: '/exports',
      hot: 'error',
    },
    feeds: {
      key: 'feeds',
      label: 'Feeds behind',
      value: feedsBehind,
      href: '/diagnostics/health?tab=feeds',
      hot: 'warning',
    },
    health: {
      key: 'health',
      label: 'Health checks failing',
      value: health?.attention_total ?? 0,
      href: '/diagnostics/health',
      hot: 'warning',
    },
    agentFails: {
      key: 'af',
      label: 'Agent runs failed',
      value: agentsOk?.failed ?? 0,
      note: agentsOk ? `of ${num(agentsOk.runs)} this week` : undefined,
      href: '/agents',
      hot: 'warning',
    },
  };
  const FOCUS_BY_ROLE: Record<string, (keyof typeof F)[]> = {
    finance: ['approve', 'failedExports', 'diff', 'errors'],
    it: ['failedExports', 'health', 'feeds', 'agentFails'],
    analyst: ['late', 'gaps', 'diff', 'errors'],
    admin: ['health', 'agentFails', 'failedExports', 'feeds'],
  };
  const focus = (FOCUS_BY_ROLE[role] ?? ['errors']).map((k) => F[k]);
  const toActions = canOpen('/actions') ? () => router.push('/actions') : undefined;
  const openCase = canOpen('/cases') ? (r: QueueCase) => router.push(`/cases/${r.id}`) : undefined;

  const columns: Column<QueueCase>[] = [
    {
      key: 'case',
      header: 'Case',
      primary: true,
      stopRowClick: true,
      render: (r) => (
        <span className="cc-q-case">
          <span className="cc-q-title">
            <CaseLink id={r.id}>{r.case_type}</CaseLink>
            {rowMark(baseline, r.id, r.sla_state) && (
              <span className="cc-q-mark" title={`Changed since ${since}`}>
                {rowMark(baseline, r.id, r.sla_state) === 'new' ? 'New' : 'Just breached'}
              </span>
            )}
          </span>
          <small>
            <span>{r.case_number}</span>
            {' · '}
            {canOpen('/store-days') ? (
              <Link
                href={`/store-days/${encodeURIComponent(r.store_id)}/${r.business_date}`}
                onClick={(event) => event.stopPropagation()}
              >
                {r.store_id}, {day(r.business_date)}
              </Link>
            ) : (
              `${r.store_id}, ${day(r.business_date)}`
            )}
          </small>
        </span>
      ),
    },
    {
      key: 'sla',
      header: 'SLA',
      nowrap: true,
      render: (r) => (
        <span className="cc-q-case">
          <span className={`cc-q-sla ${r.sla_state}`}>{slaText(r)}</span>
          {!!r.close_blocking_errors && (
            <small className="cc-q-blocker">
              {plural(r.close_blocking_errors, 'close blocker')}
            </small>
          )}
        </span>
      ),
    },
    {
      key: 'next',
      header: 'Next step',
      stopRowClick: true,
      render: (r) => {
        const step = nextStep(r);
        return (
          <span className="cc-q-case">
            <span className={`cc-q-next ${step.tone ?? ''}`}>{step.text}</span>
            <small>
              {r.assigned_to ? (
                <span>{r.assigned_to}</span>
              ) : may.assign ? (
                <button
                  type="button"
                  className="link-button"
                  onClick={() => void assignToMe(r)}
                  disabled={assigning === r.id}
                  aria-label={`Assign ${r.case_number} to me`}
                >
                  {assigning === r.id ? 'Assigning' : 'Assign to me'}
                </button>
              ) : (
                'Unassigned'
              )}
            </small>
          </span>
        );
      },
    },
    {
      key: 'exposure',
      header: 'At stake',
      numeric: true,
      nowrap: true,
      render: (r) => {
        if (r.amount_needs_review) return 'Under review';
        const value = Number(r.exposure) ? r.exposure : Number(r.amount) ? r.amount : null;
        return value ? (
          caseMoney(value, r.currency)
        ) : (
          <span style={{ color: 'var(--fg-tertiary)' }}>—</span>
        );
      },
    },
  ];

  const exposure =
    c &&
    (c.open_exposure !== null && c.currency
      ? caseMoney(c.open_exposure, c.currency)
      : currencyBreakdown(c.amounts_by_currency, 'exposure'));
  const lines = data ? statusLines(data, may.retry ? confirmRetry : undefined) : [];
  const fresh = ok(data?.freshness);
  const rerunDate = fresh?.last_failed ? fresh.last_run?.business_date : undefined;
  const shownBusinessDate =
    businessDate ||
    ok(data?.close)?.business_date ||
    ok(data?.balancing)?.business_date ||
    ok(data?.store_days)?.business_date ||
    '';

  return (
    <div className="stack stack-lg command-center">
      {/* The same header as every other page; the situation in one sentence is the subtitle. */}
      {((rerunDate && may.rerun) || (baseline && changed.length > 0)) && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-sm)' }}>
          {rerunDate && may.rerun && (
            <div className="cluster" style={{ gap: 'var(--space-sm)' }}>
              <Button onClick={() => confirmRerun(rerunDate)}>Rerun {day(rerunDate)}</Button>
            </div>
          )}
          {baseline && changed.length > 0 && (
            <div
              className="cluster"
              aria-live="polite"
              style={{ alignItems: 'baseline', gap: 'var(--space-sm)', fontSize: 'var(--text-sm)' }}
            >
              {
                <>
                  <span style={{ color: 'var(--fg-secondary)' }}>Since {since}:</span>
                  <span>
                    {changed.map((ch, i) => (
                      <span key={ch.key}>
                        {i > 0 && ', '}
                        <span
                          style={{
                            fontWeight: 'var(--weight-medium)',
                            color:
                              ch.tone === 'worse'
                                ? 'var(--error)'
                                : ch.tone === 'better'
                                  ? 'var(--success)'
                                  : 'var(--fg)',
                          }}
                        >
                          {ch.text}
                        </span>
                      </span>
                    ))}
                    .
                  </span>
                  <Button variant="ghost" size="sm" onClick={markSeen}>
                    Mark as seen
                  </Button>
                </>
              }
            </div>
          )}
        </div>
      )}

      {data ? (
        <MyDay
          focus={focus}
          businessDate={businessDate || shownBusinessDate}
          onBusinessDateChange={chooseBusinessDate}
        />
      ) : (
        <div className="cc-date-filter">
          <FilterField label="Business date">
            <input
              type="date"
              aria-label="Business date"
              value={businessDate}
              onChange={(event) => chooseBusinessDate(event.target.value)}
            />
          </FilterField>
        </div>
      )}

      {error && (
        <Alert tone="error" action={<Button onClick={() => load()}>Retry</Button>}>
          {error}
        </Alert>
      )}
      {!data && !error && <Skeleton />}
      {data && failed(data.work) && (
        <Alert tone="error">Case counts could not be loaded. {data.work.error}</Alert>
      )}
      {data && !hasDashboardPanel && (
        <Card>
          <div className="empty-state">
            <b>No audit panels are available for this date</b>
            <p>Choose another business date or open Store Days to review loaded audit data.</p>
            {canOpen('/store-days') && (
              <Link className="btn-secondary btn-sm" href="/store-days">
                Open Store Days
              </Link>
            )}
          </div>
        </Card>
      )}

      {prioritizeStoreAudit && data?.store_days && (
        <MissingTransactionsStrip data={data.store_days} />
      )}
      {prioritizeStoreAudit && data?.balancing && <BalancingStrip data={data.balancing} />}
      {prioritizeStoreAudit && data?.close && <CloseStrip data={data.close} />}

      {c && (
        <div className="cc-cases-row">
          <div className="ac-tiles" aria-label="Case priorities">
            <Tile
              label="Past SLA"
              value={c.sla_breached}
              tone="error"
              change={moved('sla_breached')}
              onClick={toActions}
            />
            <Tile
              label="Needs decision"
              value={c.needs_decision}
              tone="warning"
              change={moved('needs_decision')}
              note={c.agent_prepared ? `${num(c.agent_prepared)} prepared by agents` : undefined}
              onClick={toActions}
            />
            <Tile
              label="Due within 8 hours"
              value={c.at_risk}
              tone="warning"
              change={moved('at_risk')}
              onClick={toActions}
            />
            <Tile
              label="Unassigned"
              value={c.unassigned}
              tone="quiet"
              change={moved('unassigned')}
              note={c.snoozed ? `${num(c.snoozed)} snoozed` : undefined}
              onClick={toActions}
            />
          </div>
          <dl className="cc-case-facts">
            {[
              ['Open', `${num(c.open_total)} in ${plural(c.stores_affected, 'store')}`],
              ['Exposure', exposure],
              ['Waiting for source data', num(c.agent_waiting_evidence)],
              ...(c.straight_through_rate !== null
                ? [['Closed without manual work', `${c.straight_through_rate}%`]]
                : []),
            ].map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {may.approve && eligible && eligible.count > 0 && (
        <Alert
          tone="info"
          action={
            <Button variant="primary" size="sm" onClick={() => confirmApprove(eligible)}>
              Review and approve {num(eligible.cases.length)}
            </Button>
          }
        >
          {plural(eligible.count, 'case is', 'cases are')} ready for one-click approval: prepared by
          the agent, evidence complete, no money moves.
          {eligible.count > eligible.cases.length
            ? ` The first ${eligible.cases.length} are shown; approve the rest in the Action Center.`
            : ''}
        </Alert>
      )}

      {data && (work || lines.length > 0 || data.activity) && (
        <div className="cc-workspace">
          {work && (
            <div className="stack cc-work-queue">
              <Panel title="Work first" href="/actions" linkLabel="Open the Action Center" flush>
                <DataTable
                  className="cc-queue-table"
                  rows={work.queue}
                  rowKey={(r) => r.id}
                  columns={columns}
                  onRowClick={openCase}
                  emptyTitle="Nothing waiting"
                  emptyHint="Every open case is on track or snoozed."
                />
              </Panel>
            </div>
          )}
          <div className="cc-feed-slot">
            <LiveFeed
              data={data.activity ?? null}
              lines={lines}
              updatedAt={updatedAt}
              refreshing={refreshing}
            />
          </div>
        </div>
      )}

      {((!prioritizeStoreAudit && data?.close) || agentsOk) && (
        <div className="cc-below">
          {!prioritizeStoreAudit && data?.close && <CloseStrip data={data.close} />}
          {agentsOk && (
            <AgentsCard
              data={agentsOk}
              preparedForYou={c?.agent_prepared}
              waitingEvidence={c?.agent_waiting_evidence}
            />
          )}
        </div>
      )}

      {data?.kpis && <KpiStrip data={data.kpis} />}

      {work && c && (
        <Group title="Where work is piling up">
          <div style={grid(300)}>
            <Panel title="Cases raised, last 14 business days">
              <Trend days={c.by_day} />
            </Panel>
            <Panel title="Most open cases by store">
              <Ranked rows={work.hotspots.stores} />
            </Panel>
            <Panel title="Most open cases by type">
              <Ranked rows={work.hotspots.types} />
            </Panel>
          </div>
        </Group>
      )}

      {data && (data.cash || storeDays) && (
        <Group title="Stores and cash">
          <div style={grid(300)}>
            {storeDays && (
              <Panel
                title={`Late stores for ${day(storeDays.business_date)}`}
                href="/store-days"
                linkLabel="Open Store Days"
              >
                {storeDays.late_stores.length === 0 ? (
                  <p className="page-sub">Every store has sent its data.</p>
                ) : (
                  <>
                    {storeDays.late_stores.map((s) => (
                      <Row key={s.store_id} label={s.store_id} value={s.state} tone="warning" />
                    ))}
                    {storeDays.late_total > storeDays.late_stores.length && (
                      <p className="page-sub" style={{ margin: 'var(--space-sm) 0 0' }}>
                        {num(storeDays.late_total - storeDays.late_stores.length)} more in Store
                        Days
                      </p>
                    )}
                  </>
                )}
              </Panel>
            )}
            {data.cash && (
              <Panel
                title={`Cash, last ${cash?.window_days ?? 7} days`}
                href="/cash-office"
                linkLabel="Open Cash Office"
              >
                {cash ? (
                  <>
                    <Row label="Declarations" value={num(cash.declarations)} />
                    <Row
                      label="Out of balance"
                      value={num(cash.out_of_balance)}
                      tone={cash.out_of_balance ? 'warning' : undefined}
                    />
                    <Row
                      label="Short"
                      value={num(cash.short)}
                      tone={Number(cash.short) > 0 ? 'error' : undefined}
                    />
                    <Row label="Over" value={num(cash.over)} />
                  </>
                ) : (
                  <p className="page-sub">{(data.cash as Failed).error}</p>
                )}
              </Panel>
            )}
            {cash && (
              <Panel title="Vouchers" href="/cash-office" linkLabel="Open Cash Office">
                <Row label="Outstanding" value={voucherText(cash.vouchers_outstanding)} />
                <Row
                  label="Expired, unclaimed"
                  value={voucherText(cash.vouchers_expired)}
                  tone={cash.vouchers_expired.length ? 'warning' : undefined}
                />
              </Panel>
            )}
          </div>
        </Group>
      )}
      {pending && (
        <Modal
          title={pending.title}
          onClose={() => !busy && setPending(null)}
          footer={
            <>
              <Button onClick={() => setPending(null)} disabled={busy}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => void runPending()} disabled={busy}>
                {busy ? 'Working' : pending.confirm}
              </Button>
            </>
          }
        >
          {pending.body}
        </Modal>
      )}
    </div>
  );
}
