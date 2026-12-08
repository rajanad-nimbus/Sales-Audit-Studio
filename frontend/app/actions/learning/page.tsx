'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { apiError } from '@/lib/storeDays';
import { codeLabel } from '@/lib/humanize';
import { Alert, Badge, Button } from '@/components/ui';

interface Rule {
  id: string;
  exception_type: string;
  state: string;
  origin: string;
  version: number;
  text: string;
  supports: number;
  contradicts: number;
}
interface Policy {
  id: string;
  exception_type: string;
  mode: string;
  pending_request: boolean;
  requested_by: string | null;
  max_amount: string | null;
  daily_cap: number | null;
  approved_by: string | null;
}
interface Offer {
  exception_type: string;
  scope: Record<string, unknown>;
  approvals: number;
  largest_amount: string;
}
interface AutoUse {
  policy_id: string;
  case_id: string;
  used_at: string;
  undone_at?: string | null;
  undone_by?: string | null;
  [k: string]: unknown;
}

const STATES = ['Candidate', 'Active', 'Review', 'Retired'];

export default function LearningPage() {
  const [state, setState] = useState('Candidate');
  const [rules, setRules] = useState<Rule[]>([]);
  const [totals, setTotals] = useState<Record<string, number>>({});
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [offers, setOffers] = useState<Offer[]>([]);
  const [bypass, setBypass] = useState(false);
  const [auto, setAuto] = useState<AutoUse[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState({ exception_type: '', max_amount: '10', daily_cap: '20' });

  const load = useCallback(async () => {
    try {
      const [r, p, a] = await Promise.all([
        api.get('/api/agent/judgment-rules', { params: { state } }),
        api.get('/api/agent/approval-policies'),
        api.get('/api/agent/approval-policies/auto-handled'),
      ]);
      setRules(r.data.rules);
      setTotals(r.data.totals);
      setPolicies(p.data.policies);
      setOffers(p.data.offers ?? []);
      setBypass(Boolean(p.data.bypass_enabled));
      setAuto(a.data.uses ?? []);
      setError(null);
    } catch (e) {
      setError(apiError(e, 'Could not load learned rules'));
    }
  }, [state]);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(key: string, url: string, body?: object) {
    setBusy(key);
    try {
      await api.post(url, body ?? {});
      await load();
    } catch (e) {
      setError(apiError(e, 'Action failed'));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="ac">
      <div className="ac-main">
        <div className="cc-top">
          <div>
            <h1>Learned rules</h1>
            <span className="cc-live">
              Guidance agents learned from Sales Auditor decisions ·{' '}
              <Link href="/actions">Action Center</Link>
            </span>
          </div>
          <div className="cc-controls">
            <Button
              size="sm"
              onClick={() => void act('distill', '/api/agent/judgment-rules/distill/run')}
              disabled={busy === 'distill'}
            >
              Find new candidates
            </Button>
          </div>
        </div>
        {error && (
          <Alert tone="error" onDismiss={() => setError(null)}>
            {error}
          </Alert>
        )}

        <div className="ac-tiles">
          {STATES.map((s) => (
            <button
              key={s}
              className={`ac-tile${s === 'Review' && totals[s] ? ' warn' : ''}`}
              onClick={() => setState(s)}
              aria-pressed={state === s}
            >
              <small>{codeLabel(s)}</small>
              <b>{totals[s] ?? 0}</b>
              <em>{s === state ? 'showing' : ''}</em>
            </button>
          ))}
        </div>

        <div className="table-container">
          <table className="data-table">
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Guidance</th>
                <th>Evidence</th>
                <th>Source</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rules.length === 0 && (
                <tr>
                  <td colSpan={5}>No {state.toLowerCase()} rules.</td>
                </tr>
              )}
              {rules.map((r) => (
                <tr key={r.id}>
                  <td>{codeLabel(r.exception_type)}</td>
                  <td>{r.text}</td>
                  <td>
                    {r.supports} support · {r.contradicts} contradict
                  </td>
                  <td>
                    <Badge>{r.origin}</Badge> v{r.version}
                  </td>
                  <td>
                    {['Candidate', 'Review'].includes(r.state) && (
                      <Button
                        size="sm"
                        disabled={busy === r.id}
                        onClick={() => void act(r.id, `/api/agent/judgment-rules/${r.id}/promote`)}
                      >
                        Promote
                      </Button>
                    )}{' '}
                    {r.state !== 'Retired' && (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy === r.id}
                        onClick={() => {
                          const text = window.prompt('Edit the guidance', r.text);
                          if (text?.trim() && text.trim() !== r.text)
                            void act(r.id, `/api/agent/judgment-rules/${r.id}/versions`, {
                              text: text.trim(),
                              change_note: 'Edited from Learned rules',
                            });
                        }}
                      >
                        Edit
                      </Button>
                    )}{' '}
                    {r.state !== 'Retired' && (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy === r.id}
                        onClick={() => void act(r.id, `/api/agent/judgment-rules/${r.id}/retire`)}
                      >
                        Retire
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h2>Approval policy</h2>
        <span className="cc-live">
          {bypass ? 'Bypass is on.' : 'Bypass is off: every case waits for a Sales Auditor.'}
        </span>
        {offers.map((o) => (
          <Alert
            key={`${o.exception_type}-${JSON.stringify(o.scope)}`}
            tone="info"
            action={
              <Button
                size="sm"
                disabled={busy === o.exception_type}
                onClick={() =>
                  void act(o.exception_type, '/api/agent/approval-policies', {
                    exception_type: o.exception_type,
                    scope: o.scope,
                    mode: 'auto',
                    max_amount: Math.ceil(Number(o.largest_amount)),
                    daily_cap: 20,
                  })
                }
              >
                Request automatic handling
              </Button>
            }
          >
            Auditors approved {o.approvals} recent {codeLabel(o.exception_type)} cases unchanged,
            the largest {o.largest_amount}. Consider letting the agent handle these automatically.
          </Alert>
        ))}
        <form
          className="cc-controls"
          onSubmit={(e) => {
            e.preventDefault();
            void act('new-policy', '/api/agent/approval-policies', {
              exception_type: form.exception_type.trim(),
              scope: {},
              mode: 'auto',
              max_amount: Number(form.max_amount),
              daily_cap: Number(form.daily_cap),
            });
          }}
        >
          <input
            aria-label="Scenario code"
            placeholder="Scenario code, e.g. TENDER_MISMATCH"
            value={form.exception_type}
            onChange={(e) => setForm({ ...form, exception_type: e.target.value })}
          />
          <input
            aria-label="Largest amount per case"
            type="number"
            min="0"
            value={form.max_amount}
            onChange={(e) => setForm({ ...form, max_amount: e.target.value })}
          />
          <input
            aria-label="Cases per day"
            type="number"
            min="1"
            value={form.daily_cap}
            onChange={(e) => setForm({ ...form, daily_cap: e.target.value })}
          />
          <Button
            size="sm"
            type="submit"
            disabled={busy === 'new-policy' || !form.exception_type.trim()}
          >
            Request automatic handling
          </Button>
        </form>
        <div className="table-container">
          <table className="data-table">
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Mode</th>
                <th>Limit</th>
                <th>Daily cap</th>
                <th>Approved by</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {policies.length === 0 && (
                <tr>
                  <td colSpan={6}>No policies. Every scenario needs approval.</td>
                </tr>
              )}
              {policies.map((p) => (
                <tr key={p.id}>
                  <td>{codeLabel(p.exception_type)}</td>
                  <td>
                    {p.mode === 'auto'
                      ? 'Automatic'
                      : p.pending_request
                        ? 'Automatic requested'
                        : 'Needs approval'}
                  </td>
                  <td>{p.max_amount ?? '—'}</td>
                  <td>{p.daily_cap ?? '—'}</td>
                  <td>
                    {p.pending_request
                      ? `Requested by ${p.requested_by}; waiting for a second approver`
                      : (p.approved_by ?? '—')}
                  </td>
                  <td>
                    {p.pending_request && (
                      <Button
                        size="sm"
                        disabled={busy === p.id}
                        onClick={() =>
                          void act(p.id, `/api/agent/approval-policies/${p.id}/approve`)
                        }
                      >
                        Approve
                      </Button>
                    )}{' '}
                    {(p.mode === 'auto' || p.pending_request) && (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy === p.id}
                        onClick={() =>
                          void act(p.id, `/api/agent/approval-policies/${p.id}/disable`, {
                            reason: 'Disabled from Learned rules',
                          })
                        }
                      >
                        Disable
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h2>Auto-handled</h2>
        <div className="table-container">
          <table className="data-table">
            <thead>
              <tr>
                <th>Case</th>
                <th>Handled</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {auto.length === 0 && (
                <tr>
                  <td colSpan={3}>Nothing handled automatically yet.</td>
                </tr>
              )}
              {auto.map((u) => (
                <tr key={`${u.case_id}-${u.used_at}`}>
                  <td>
                    <Link href={`/cases/${u.case_id}`}>{u.case_id}</Link>
                  </td>
                  <td>{u.used_at}</td>
                  <td>
                    {u.undone_at ? (
                      <span>Undone by {u.undone_by}</span>
                    ) : (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy === u.case_id}
                        onClick={() => {
                          const reason = window.prompt('Why are you undoing this?');
                          if (reason?.trim())
                            void act(u.case_id, `/api/agent/approval-policies/undo/${u.case_id}`, {
                              reason: reason.trim(),
                            });
                        }}
                      >
                        Undo
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
