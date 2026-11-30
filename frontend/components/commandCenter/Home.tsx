'use client';

import Link from 'next/link';
import { useCanOpen, useMe } from '@/components/MeProvider';
import { actorLabel } from '@/lib/activityUtil';
import { formatNumber } from '@/lib/preferences';
import { FilterField } from '@/components/ui';

const num = (n: number) => formatNumber(n);

export interface Focus {
  key: string;
  label: string;
  value: number | string;
  note?: string;
  href: string;
  /** Needs attention when above zero. */
  hot?: 'error' | 'warning';
}

export interface AgentsSummary {
  window_days: number;
  runs: number;
  failed: number;
  success_rate: number | null;
  by_agent: { agent: string; runs: number; failed: number }[];
  recent: {
    id: string;
    agent: string;
    ok: boolean;
    at: string;
    case_id: string | null;
    case_number: string | null;
  }[];
}

const hour = () => new Date().getHours();
const greeting = () =>
  hour() < 12 ? 'Good morning' : hour() < 18 ? 'Good afternoon' : 'Good evening';

/** What each role is here to do, in one line. Shown under the greeting. */
const ROLE_PURPOSE: Record<string, string> = {
  admin: 'Everything across the audit, the systems behind it and the agents.',
  finance: 'Decide what is waiting, approve what agents prepared, and watch exports.',
  it: 'Keep data flowing in and out: feeds, batches, exports and system health.',
  analyst: 'Find what is wrong in the stores: late data, gaps, differences and errors.',
};

/** The greeting and the handful of numbers this role should look at first. */
export function MyDay({
  focus,
  businessDate,
  onBusinessDateChange,
}: {
  focus: Focus[];
  businessDate?: string;
  onBusinessDateChange?: (value: string) => void;
}) {
  const { me } = useMe();
  const canOpen = useCanOpen();
  const first = (me?.name ?? me?.user ?? '').split(/[ @]/)[0];
  const shown = focus.filter((f) => canOpen(f.href.split('?')[0]));
  return (
    <section className="cc-day" aria-label="Your day">
      <div className="cc-day-intro">
        <span className="cc-day-role">{me?.role_label ?? me?.role}</span>
        <h2>
          {greeting()}
          {first ? `, ${first}` : ''}
        </h2>
        <p>{ROLE_PURPOSE[me?.role ?? ''] ?? 'What needs you right now.'}</p>
        {onBusinessDateChange && (
          <FilterField label="Business date">
            <input
              type="date"
              aria-label="Business date"
              value={businessDate ?? ''}
              onChange={(event) => onBusinessDateChange(event.target.value)}
            />
          </FilterField>
        )}
      </div>
      <div className="cc-day-focus">
        {shown.map((f) => {
          const hot = !!f.hot && Number(f.value) > 0;
          return (
            <Link key={f.key} href={f.href} className={`cc-focus${hot ? ` ${f.hot}` : ''}`}>
              <small>{f.label}</small>
              <b>
                {typeof f.value === 'number' ? num(f.value) : f.value}
                {hot && <span className="sr-only"> (needs attention)</span>}
              </b>
              {f.note && <em>{f.note}</em>}
            </Link>
          );
        })}
      </div>
    </section>
  );
}

/** How the agents are doing, with the latest runs. Opens the Agents screen. */
export function AgentsCard({
  data,
  preparedForYou,
  waitingEvidence,
}: {
  data: AgentsSummary;
  preparedForYou?: number;
  waitingEvidence?: number;
}) {
  const canOpen = useCanOpen();
  const rate = data.success_rate === null ? '—' : `${Math.round(data.success_rate * 100)}%`;
  const max = Math.max(...data.by_agent.map((a) => a.runs), 1);
  return (
    <section className="card cc-agents" aria-label="Agents">
      <h2 className="card-title">
        <span className="cluster" style={{ justifyContent: 'space-between', width: '100%' }}>
          <span>Agents, last {data.window_days} days</span>
          {canOpen('/agents') && (
            <Link href="/agents" className="cc-link">
              Open Agents
            </Link>
          )}
        </span>
      </h2>
      <div className="cc-agents-stats">
        <div>
          <b>{num(data.runs)}</b>
          <small>runs</small>
        </div>
        <div>
          <b>{rate}</b>
          <small>succeeded</small>
        </div>
        <div className={data.failed ? 'bad' : ''}>
          <b>{num(data.failed)}</b>
          <small>failed</small>
        </div>
        {preparedForYou !== undefined && (
          <div>
            <b>{num(preparedForYou)}</b>
            <small>prepared for review</small>
          </div>
        )}
        {!!waitingEvidence && (
          <div>
            <b>{num(waitingEvidence)}</b>
            <small>waiting for source data</small>
          </div>
        )}
      </div>
      {data.by_agent.length === 0 ? (
        <p className="page-sub">No agent has run in this period.</p>
      ) : (
        <ul className="cc-agent-rows">
          {data.by_agent.map((a) => (
            <li key={a.agent}>
              <span title={a.agent} className="cc-agent-name">
                {actorLabel(a.agent)}
              </span>
              <span className="cc-agent-bar" aria-hidden>
                <i style={{ width: `${Math.max(6, (a.runs / max) * 100)}%` }} />
              </span>
              <b>{num(a.runs)}</b>
              {a.failed > 0 && <em>{num(a.failed)} failed</em>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
