'use client';
import { codeLabel } from '@/lib/humanize';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, money } from '@/lib/api';
import { Alert, Badge, Button, Field } from '@/components/ui';
import { apiError } from '@/lib/storeDays';
import { useMe } from '@/components/MeProvider';
import { useToast } from '@/components/Feedback';
import { formatDateTime } from '@/lib/preferences';

interface Item {
  id: string;
  event_time: string;
  event_type: string;
  sub_type: string | null;
  transaction_number: string;
  amount: string | null;
  currency: string;
  audit_code: string | null;
  audit_rule_id: string | null;
  audit_rule_name: string | null;
  reason_code: string | null;
  cashier_id: string | null;
  details: {
    vendor_number?: string;
    vendor_invoice_number?: string;
    proof_of_delivery_number?: string;
    payment_reference_number?: string;
    user_references?: { field: number; value: string }[];
  };
}
interface Context {
  event_id: string;
  store_id: string;
  register_id: string | null;
  business_date: string;
  earlier_not_shown: boolean;
  later_not_shown: boolean;
  events: Item[];
}
interface PaidOutCorrection {
  id: string;
  proposed_values: {
    before: Record<string, string | null>;
    after: Record<string, string | null>;
  };
  rationale: string;
  status: string;
  proposed_by: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
}
const PAID_OUT_FIELDS = [
  ['vendor_number', 'Vendor number', 10],
  ['vendor_invoice_number', 'Vendor invoice number', 30],
  ['proof_of_delivery_number', 'Proof of delivery number', 30],
  ['payment_reference_number', 'Payment reference number', 16],
] as const;
const REASON_CODE_FIELD = ['reason_code', 'Reason code', 30] as const;
const CORRECTION_FIELD_LABELS = Object.fromEntries([
  REASON_CODE_FIELD,
  ...PAID_OUT_FIELDS,
]) as Record<string, string>;

/**
 * The events either side of this one on the same register and day. A void or a cash pull reads
 * differently next to what came before it. Loads when the row opens, a few events at a time.
 */
export function EventContext({ id, typeLabel }: { id: string; typeLabel: (t: string) => string }) {
  const { me } = useMe();
  const toast = useToast();
  const canPropose = ['finance', 'it', 'admin'].includes(me?.role ?? '');
  const canReview = ['finance', 'admin'].includes(me?.role ?? '');
  const [context, setContext] = useState<Context | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [canRetryLoad, setCanRetryLoad] = useState(false);
  const [corrections, setCorrections] = useState<PaidOutCorrection[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [original, setOriginal] = useState<Record<string, string>>({});
  const [rationale, setRationale] = useState('');
  const [rejectionReasons, setRejectionReasons] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [showProposalForm, setShowProposalForm] = useState(false);

  const currentEvent = useMemo(
    () => context?.events.find((event) => event.id === id) ?? null,
    [context, id]
  );
  const hasPendingCorrection = corrections.some((correction) => correction.status === 'Proposed');
  const showCorrectionForm = corrections.length === 0 || showProposalForm;

  const loadCorrections = useCallback(async () => {
    if (!context || !['paid_in', 'paid_out'].includes(currentEvent?.event_type ?? '')) {
      setCorrections([]);
      return;
    }
    try {
      const { data } = await api.get<{ items: PaidOutCorrection[] }>(
        `/api/register-events/${id}/detail-corrections`
      );
      setCorrections(data.items);
    } catch (e) {
      setCanRetryLoad(true);
      setError(apiError(e, 'Could not load register-event corrections.'));
    }
  }, [context, currentEvent?.event_type, id]);

  const loadContext = useCallback(
    async (isCurrent: () => boolean = () => true) => {
      setError(null);
      setCanRetryLoad(false);
      setContext(null);
      setCorrections([]);
      try {
        const { data } = await api.get<Context>(`/api/register-events/${id}/context`);
        if (isCurrent()) setContext(data);
      } catch (e) {
        if (isCurrent()) {
          setCanRetryLoad(true);
          setError(apiError(e, 'Could not load the surrounding events.'));
        }
      }
    },
    [id]
  );

  useEffect(() => {
    let current = true;
    void loadContext(() => current);
    return () => {
      current = false;
    };
  }, [loadContext]);

  useEffect(() => {
    void loadCorrections();
  }, [loadCorrections]);

  useEffect(() => {
    if (!currentEvent || !['paid_in', 'paid_out'].includes(currentEvent.event_type)) return;
    const next = Object.fromEntries([
      [REASON_CODE_FIELD[0], currentEvent.reason_code ?? ''],
      ...(currentEvent.event_type === 'paid_out'
        ? PAID_OUT_FIELDS.map(([field]) => [field, currentEvent.details?.[field] ?? ''])
        : []),
    ]);
    setOriginal(next);
    setDraft(next);
  }, [currentEvent]);

  const proposeCorrection = async () => {
    if (!currentEvent || !rationale.trim()) return;
    const proposed_values = Object.fromEntries(
      [
        REASON_CODE_FIELD,
        ...(currentEvent.event_type === 'paid_out' ? PAID_OUT_FIELDS : []),
      ].flatMap(([field]) => {
        const value = draft[field] ?? '';
        if (value === original[field]) return [];
        return [[field, value || null]];
      })
    );
    if (!Object.keys(proposed_values).length) return;
    setBusy(true);
    try {
      await api.post(`/api/register-events/${id}/detail-corrections`, {
        proposed_values,
        rationale: rationale.trim(),
      });
      toast('Register-event correction sent for Finance review.', 'success');
      setRationale('');
      await loadCorrections();
    } catch (e) {
      setCanRetryLoad(false);
      setError(apiError(e, 'Could not propose register-event changes.'));
    } finally {
      setBusy(false);
    }
  };

  const reviewCorrection = async (
    adjustmentId: string,
    action: 'approve' | 'reject',
    reason = ''
  ) => {
    setBusy(true);
    try {
      if (action === 'approve') {
        await api.post(`/api/register-events/detail-corrections/${adjustmentId}/approve`);
      } else {
        if (!reason.trim()) return;
        await api.post(`/api/register-events/detail-corrections/${adjustmentId}/reject`, {
          reason: reason.trim(),
        });
      }
      toast(
        action === 'approve' ? 'Register-event correction approved.' : 'Correction rejected.',
        'success'
      );
      await loadCorrections();
      const { data } = await api.get<Context>(`/api/register-events/${id}/context`);
      setContext(data);
    } catch (e) {
      setCanRetryLoad(false);
      setError(apiError(e, 'Could not review this correction.'));
    } finally {
      setBusy(false);
    }
  };

  if (error)
    return (
      <Alert
        tone="error"
        action={
          canRetryLoad ? (
            <Button size="sm" onClick={() => void loadContext()}>
              Retry
            </Button>
          ) : undefined
        }
        onDismiss={canRetryLoad ? undefined : () => setError(null)}
      >
        {error}
      </Alert>
    );
  if (!context) return <p className="hint">Loading…</p>;

  return (
    <div className="stack stack-sm">
      <p>
        <b>
          {context.store_id} · {context.register_id ?? 'no register'} · {context.business_date}
        </b>
      </p>
      {context.earlier_not_shown && (
        <p className="hint">Earlier events on this register are not shown.</p>
      )}
      <ol className="case-timeline">
        {context.events.map((e) => (
          <li key={e.id} aria-current={e.id === context.event_id ? 'true' : undefined}>
            <time>{e.event_time.slice(11, 16)}</time>
            <div>
              <b>
                {e.id === context.event_id ? '▶ ' : ''}
                {typeLabel(e.event_type)}
                {e.sub_type ? ` · ${e.sub_type}` : ''}
              </b>
              <p>
                {e.transaction_number === '0'
                  ? 'No POS transaction number'
                  : `POS transaction number ${e.transaction_number}`}
                {e.amount ? ` · ${money(e.amount, e.currency)}` : ''}
                {e.cashier_id ? ` · ${e.cashier_id}` : ''}{' '}
                {e.reason_code ? `· Reason ${e.reason_code} ` : ''}
                {e.audit_code && (
                  <Badge variant="error" size="sm" title={e.audit_code}>
                    {codeLabel(e.audit_code)}
                  </Badge>
                )}
                {e.audit_rule_name &&
                  e.audit_rule_name.toUpperCase() !== e.audit_code?.toUpperCase() && (
                    <span
                      className="ml-2 text-muted-foreground"
                      title={e.audit_rule_id ? `Rule ID: ${e.audit_rule_id}` : undefined}
                    >
                      {e.audit_code ? 'Rule:' : 'Originally flagged by:'}{' '}
                      {/^[A-Z0-9]+(?:_[A-Z0-9]+)+$/.test(e.audit_rule_name)
                        ? codeLabel(e.audit_rule_name)
                        : e.audit_rule_name}
                    </span>
                  )}
              </p>
              {Object.entries({
                'Vendor number': e.details?.vendor_number,
                'Vendor invoice': e.details?.vendor_invoice_number,
                'Proof of delivery': e.details?.proof_of_delivery_number,
                'Payment reference': e.details?.payment_reference_number,
              }).some(([, value]) => value) || e.details?.user_references?.length ? (
                <p className="hint">
                  {[
                    ['Vendor number', e.details?.vendor_number],
                    ['Vendor invoice', e.details?.vendor_invoice_number],
                    ['Proof of delivery', e.details?.proof_of_delivery_number],
                    ['Payment reference', e.details?.payment_reference_number],
                    ...(e.details?.user_references ?? []).map((r) => [
                      `Reference ${r.field}`,
                      r.value,
                    ]),
                  ]
                    .filter(([, value]) => value)
                    .map(([label, value]) => `${label}: ${value}`)
                    .join(' · ')}
                </p>
              ) : null}
            </div>
          </li>
        ))}
      </ol>
      {currentEvent && ['paid_in', 'paid_out'].includes(currentEvent.event_type) && (
        <section className="stack stack-sm" aria-label="Register-event corrections">
          <h3>
            {currentEvent.event_type === 'paid_in'
              ? 'Paid-in reason'
              : 'Paid-out reason and details'}
          </h3>
          <p className="hint">
            Check the register journal before proposing a change.
          </p>
          {!canPropose && (
            <p className="hint">
              Finance or IT Admin must propose a source-event correction. The event stays unchanged
              until a different Finance reviewer approves it.
            </p>
          )}
          {canPropose && !hasPendingCorrection && corrections.length > 0 && !showProposalForm && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setShowProposalForm(true)}
            >
              Propose another correction
            </Button>
          )}
          {canPropose && showCorrectionForm && !hasPendingCorrection && (
            <div className="stack stack-sm">
              <Field label="Reason code">
                <input
                  value={draft.reason_code ?? ''}
                  maxLength={REASON_CODE_FIELD[2]}
                  autoComplete="off"
                  onChange={(event) =>
                    setDraft((values) => ({ ...values, reason_code: event.target.value }))
                  }
                />
              </Field>
              {currentEvent.event_type === 'paid_out' && (
                <div className="stack stack-sm" aria-label="Reference details (optional)">
                  {PAID_OUT_FIELDS.map(([field, label, maxLength]) => (
                    <Field key={field} label={label}>
                      <input
                        value={draft[field] ?? ''}
                        maxLength={maxLength}
                        autoComplete="off"
                        onChange={(event) =>
                          setDraft((values) => ({ ...values, [field]: event.target.value }))
                        }
                      />
                    </Field>
                  ))}
                </div>
              )}
              <Field label="Reason for correction">
                <textarea
                  value={rationale}
                  maxLength={2000}
                  rows={3}
                  onChange={(event) => setRationale(event.target.value)}
                />
              </Field>
              <Button
                variant="secondary"
                disabled={
                  busy ||
                  !rationale.trim() ||
                  (draft.reason_code !== original.reason_code && !draft.reason_code?.trim()) ||
                  !Object.keys(draft).some((key) => draft[key] !== original[key])
                }
                onClick={() => void proposeCorrection()}
              >
                {busy ? 'Submitting…' : 'Propose correction'}
              </Button>
              {corrections.length > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setShowProposalForm(false);
                    setDraft(original);
                    setRationale('');
                  }}
                >
                  Cancel
                </Button>
              )}
            </div>
          )}
          {corrections.map((correction) => (
            <article className="card stack stack-sm" key={correction.id}>
              <div className="row row-between">
                <b>{correction.status}</b>
                <span className="hint">
                  Proposed by {correction.proposed_by}
                  {correction.reviewed_by && (
                    <>
                      {' · '}Reviewed by {correction.reviewed_by}
                      {correction.reviewed_at &&
                        ` · ${formatDateTime(correction.reviewed_at, { dateStyle: 'medium' })}`}
                    </>
                  )}
                </span>
              </div>
              <dl className="kv">
                {Object.entries(correction.proposed_values.after).map(([field, value]) => (
                  <div key={field}>
                    <dt>{CORRECTION_FIELD_LABELS[field] ?? field}</dt>
                    <dd>
                      {correction.proposed_values.before[field] || '—'} → {value || '—'}
                    </dd>
                  </div>
                ))}
              </dl>
              <p>{correction.rationale}</p>
              {canReview &&
                correction.status === 'Proposed' &&
                correction.proposed_by === me?.user && (
                  <p className="hint" role="status">
                    A different Finance user must approve this correction.
                  </p>
                )}
              {canReview &&
                correction.status === 'Proposed' &&
                correction.proposed_by !== me?.user && (
                  <div className="stack stack-sm">
                    <Field label="Rejection reason">
                      <input
                        value={rejectionReasons[correction.id] ?? ''}
                        maxLength={2000}
                        onChange={(event) =>
                          setRejectionReasons((values) => ({
                            ...values,
                            [correction.id]: event.target.value,
                          }))
                        }
                      />
                    </Field>
                    <div className="row">
                      <Button
                        disabled={busy}
                        onClick={() => void reviewCorrection(correction.id, 'approve')}
                      >
                        Approve
                      </Button>
                      <Button
                        variant="secondary"
                        disabled={busy || !rejectionReasons[correction.id]?.trim()}
                        onClick={() =>
                          void reviewCorrection(
                            correction.id,
                            'reject',
                            rejectionReasons[correction.id] ?? ''
                          )
                        }
                      >
                        Reject
                      </Button>
                    </div>
                  </div>
                )}
            </article>
          ))}
        </section>
      )}
      {context.later_not_shown && (
        <p className="hint">Later events on this register are not shown.</p>
      )}
    </div>
  );
}
