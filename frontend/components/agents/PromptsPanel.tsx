'use client';

import { Fragment, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { api } from '@/lib/api';
import { ago } from '@/lib/activityUtil';
import { SkeletonRows } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import { Alert, Badge, Button } from '@/components/ui';
import type { AgentMode } from '@/components/AgentMode';
import {
  BRIEFINGS,
  VARIANT,
  briefingPieces,
  runtimeLabel,
  type Briefing,
  type Piece,
  type Slot,
} from './briefings';
import { diffWords } from './textDiff';
import type { PromptDetail, PromptProposal, PromptSummary } from './types';

const MIN_REASON = 10;
const TOKEN = /(\{[a-z_]+\})/g;
const isToken = (part: string) => /^\{[a-z_]+\}$/.test(part);
const shortLabel = (label: string) => {
  const rest = label.includes(': ') ? label.slice(label.indexOf(': ') + 2) : label;
  return rest.charAt(0).toUpperCase() + rest.slice(1);
};

/** Text with per-run values shown as labelled gaps, and other pieces placed where they go. */
function Rendered({ text, slots }: { text: string; slots?: Record<string, ReactNode> }) {
  return (
    <div className="pb-text">
      {text
        .trimEnd()
        .split(TOKEN)
        .map((part, index) => {
          if (!isToken(part)) return <Fragment key={index}>{part}</Fragment>;
          const name = part.slice(1, -1);
          if (slots?.[name]) return <Fragment key={index}>{slots[name]}</Fragment>;
          return (
            <span key={index} className="pb-gap" title={`Filled in on each run: ${part}`}>
              {runtimeLabel(name)}
            </span>
          );
        })}
    </div>
  );
}

function Diff({ before, after, label }: { before: string; after: string; label: string }) {
  const parts = useMemo(() => diffWords(before.trimEnd(), after.trimEnd()), [before, after]);
  return (
    <div className="pb-text pb-diff" aria-label={label}>
      {parts.map((part, index) =>
        part.kind === 'same' ? (
          <Fragment key={index}>{part.text}</Fragment>
        ) : part.kind === 'added' ? (
          <ins key={index}>{part.text}</ins>
        ) : (
          <del key={index}>{part.text}</del>
        )
      )}
    </div>
  );
}

/** What each agent is told, shown the way the agent receives it. Anyone with agent access can read it.
 * A change is proposed on the piece itself, with a reason, and a different administrator approves it. */
export function PromptsPanel({ isAdmin, mode }: { isAdmin: boolean; mode: AgentMode }) {
  const { me } = useMe();
  const myName = me?.user ?? '';
  const [list, setList] = useState<PromptSummary[] | null>(null);
  const [pending, setPending] = useState<PromptProposal[]>([]);
  const [recent, setRecent] = useState<PromptProposal[]>([]);
  const [loadError, setLoadError] = useState(false);
  const [briefingId, setBriefingId] = useState(BRIEFINGS[0].id);
  const [variantFor, setVariantFor] = useState<Record<string, string>>({});
  const [focus, setFocus] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<{ at: string; message: string } | null>(null);
  // Drafting a change to one piece
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [reason, setReason] = useState('');
  // Deciding on a proposal
  const [decisionNote, setDecisionNote] = useState('');
  const [rejecting, setRejecting] = useState<string | null>(null);
  // Version history of one piece, in the side panel
  const [historyFor, setHistoryFor] = useState<string | null>(null);
  const [history, setHistory] = useState<PromptDetail | null>(null);
  const [historyError, setHistoryError] = useState(false);
  const [historyRetry, setHistoryRetry] = useState(0);
  const [viewing, setViewing] = useState<number | null>(null);
  const [restoreFor, setRestoreFor] = useState<number | null>(null);
  const [restoreReason, setRestoreReason] = useState('');

  const load = useCallback(async () => {
    try {
      const data = (await api.get('/api/agent/prompts')).data;
      setList(data.prompts);
      setPending(data.pending ?? []);
      setRecent(data.recent ?? []);
      setLoadError(false);
    } catch {
      setLoadError(true);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!historyFor) return;
    let live = true;
    setHistory(null);
    setHistoryError(false);
    api
      .get(`/api/agent/prompts/${encodeURIComponent(historyFor)}`)
      .then((r) => live && setHistory(r.data))
      .catch(() => live && setHistoryError(true));
    return () => {
      live = false;
    };
  }, [historyFor, historyRetry]);

  useEffect(() => {
    if (!focus) return;
    document.getElementById(`piece-${focus}`)?.scrollIntoView?.({ block: 'center' });
  }, [focus, briefingId, variantFor]);

  const byName = useMemo(() => new Map((list ?? []).map((p) => [p.name, p])), [list]);
  const pendingByName = useMemo(() => new Map(pending.map((p) => [p.name, p])), [pending]);
  const variantsOf = useCallback(
    (b: Briefing) =>
      b.variants
        ? (list ?? []).filter((p) => p.name.startsWith(b.variants!.prefix)).map((p) => p.name)
        : [],
    [list]
  );
  /** Which agents read each piece, so a reviewer can see who a change reaches. */
  const readers = useMemo(() => {
    const out = new Map<string, string[]>();
    for (const b of BRIEFINGS)
      for (const name of briefingPieces(b, variantsOf(b))) {
        // A specialist's or role's own piece is read only by that variant.
        if (b.variants && name.startsWith(b.variants.prefix)) continue;
        out.set(name, [...(out.get(name) ?? []), b.title]);
      }
    return out;
  }, [variantsOf]);
  const unplaced = useMemo(() => {
    const placed = new Set(BRIEFINGS.flatMap((b) => briefingPieces(b, variantsOf(b))));
    return (list ?? []).filter((p) => !placed.has(p.name));
  }, [list, variantsOf]);

  const briefing = BRIEFINGS.find((b) => b.id === briefingId) ?? BRIEFINGS[0];
  const variants = variantsOf(briefing);
  const variant = briefing.variants ? (variantFor[briefing.id] ?? variants[0] ?? null) : null;

  const unsaved = !!editing && (draft !== byName.get(editing)?.text || !!reason.trim());
  const guard = () => !unsaved || window.confirm('Discard your draft change?');
  const closeDraft = () => {
    setEditing(null);
    setDraft('');
    setReason('');
  };

  const goTo = (name: string) => {
    if (!guard()) return;
    closeDraft();
    for (const b of BRIEFINGS) {
      const vs = variantsOf(b);
      const match = b.variants && name.startsWith(b.variants.prefix);
      if (match || briefingPieces(b, vs).includes(name)) {
        setBriefingId(b.id);
        if (match) setVariantFor((current) => ({ ...current, [b.id]: name }));
        break;
      }
    }
    setFocus(name);
  };

  const post = async (at: string, path: string, body?: object) => {
    setBusy(true);
    setProblem(null);
    try {
      await api.post(`/api/agent/prompts/${path}`, body);
      await load();
      if (historyFor) setHistoryRetry((n) => n + 1);
      return true;
    } catch (e: any) {
      setProblem({ at, message: e?.response?.data?.detail ?? 'Could not save this change.' });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const decide = (p: PromptProposal) => {
    const name = p.name;
    if (!isAdmin) return <p className="hint">An administrator other than the proposer decides.</p>;
    if (p.proposed_by === myName)
      return (
        <div className="pb-actions">
          <span className="hint">A different administrator must approve your change.</span>
          <Button
            size="sm"
            disabled={busy}
            onClick={() => post(name, `proposals/${p.id}/withdraw`)}
          >
            Withdraw
          </Button>
        </div>
      );
    const isRejecting = rejecting === p.id;
    return (
      <div className="pb-actions">
        <input
          type="text"
          aria-label={isRejecting ? 'Why reject' : 'Approval note'}
          placeholder={
            isRejecting ? `Why reject? (at least ${MIN_REASON} characters)` : 'Note (optional)'
          }
          maxLength={500}
          value={decisionNote}
          onChange={(e) => setDecisionNote(e.target.value)}
        />
        {isRejecting ? (
          <>
            <Button size="sm" onClick={() => setRejecting(null)}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="danger"
              disabled={busy || decisionNote.trim().length < MIN_REASON}
              onClick={async () => {
                if (await post(name, `proposals/${p.id}/reject`, { note: decisionNote })) {
                  setRejecting(null);
                  setDecisionNote('');
                }
              }}
            >
              Reject change
            </Button>
          </>
        ) : (
          <>
            <Button size="sm" disabled={busy} onClick={() => setRejecting(p.id)}>
              Reject
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={busy}
              onClick={async () => {
                if (await post(name, `proposals/${p.id}/approve`, { note: decisionNote }))
                  setDecisionNote('');
              }}
            >
              Approve and activate
            </Button>
          </>
        )}
      </div>
    );
  };

  const renderSlot = (slot: Slot, keyPrefix: string): ReactNode =>
    slot.map((item, index) =>
      'runtime' in item ? (
        <div key={`${keyPrefix}-${index}`} className="pb-runtime">
          {item.runtime}
          <small>Added on each run</small>
        </div>
      ) : (
        renderPiece(item, `${keyPrefix}-${index}`)
      )
    );

  function renderPiece(piece: Piece, key: string): ReactNode {
    const name = piece.prompt === VARIANT ? variant : piece.prompt;
    const summary = name ? byName.get(name) : undefined;
    if (!name || !summary) return null;
    const proposal = pendingByName.get(name);
    const isEditing = editing === name;
    const slots = Object.fromEntries(
      Object.entries(piece.slots ?? {}).map(([key, slot]) => [
        key,
        <div key={key} className="pb-insert">
          {renderSlot(slot, `${name}-${key}`)}
        </div>,
      ])
    );
    const others = (readers.get(name) ?? []).filter((t) => t !== briefing.title);
    const missing = summary.required.filter((f) => !draft.includes(`{${f}}`));
    const draftChanged = isEditing && draft !== summary.text;
    const reasonOk = reason.trim().length >= MIN_REASON;
    const childrenBelow = Object.keys(slots).length > 0 && (isEditing || !!proposal);
    const text = summary.preview ?? summary.text;
    const lines = text.trimEnd().split('\n').length;
    const long = lines > 6 && Object.keys(slots).length === 0;
    // Shared pieces are long and the same for several agents; collapse them so what is specific stands out.
    const collapsed = long && others.length > 0 && !expanded.includes(name) && focus !== name;

    return (
      <section
        key={key}
        id={`piece-${name}`}
        className={`pb-piece${focus === name ? ' is-focus' : ''}${proposal ? ' is-pending' : ''}`}
        aria-label={summary.label}
      >
        <header className="pb-piece-head">
          <div className="pb-piece-title">
            <b>{shortLabel(summary.label)}</b>
            <span>
              v{summary.active_version ?? 1}
              {summary.modified ? ' · changed from default' : ''}
            </span>
            {proposal && <Badge variant="warning">Change waiting for approval</Badge>}
          </div>
          <div className="pb-piece-tools">
            <button
              type="button"
              className="link-button"
              aria-pressed={historyFor === name}
              aria-label={`History of ${summary.label}`}
              onClick={() => {
                setViewing(null);
                setRestoreFor(null);
                setHistoryFor(historyFor === name ? null : name);
              }}
            >
              History
            </button>
            {isAdmin && !proposal && !isEditing && (
              <button
                type="button"
                className="link-button"
                aria-label={`Propose a change to ${summary.label}`}
                onClick={() => {
                  if (!guard()) return;
                  setEditing(name);
                  setDraft(summary.text);
                  setReason('');
                  setProblem(null);
                }}
              >
                Propose change
              </button>
            )}
          </div>
        </header>
        {piece.when && <p className="pb-when">{piece.when}</p>}
        {others.length > 0 && <p className="pb-reach">Also read by {others.join(', ')}.</p>}

        {isEditing ? (
          <div className="pb-draft">
            <textarea
              aria-label={`${summary.label} text`}
              aria-invalid={missing.length > 0}
              aria-describedby={missing.length ? `missing-${name}` : undefined}
              spellCheck={false}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              rows={Math.min(
                20,
                Math.max(
                  4,
                  draft.split('\n').reduce((n, line) => n + Math.ceil((line.length || 1) / 80), 1)
                )
              )}
            />
            {summary.placeholders.length > 0 && (
              <p className="hint">
                Values it can use:{' '}
                {summary.placeholders.map((x) => (
                  <code key={x}>
                    {`{${x}}`}
                    {summary.required.includes(x) ? ' required' : ''}
                  </code>
                ))}
              </p>
            )}
            {missing.length > 0 && (
              <p id={`missing-${name}`} className="pb-error" role="alert">
                Keep required placeholders in the prompt: {missing.map((f) => `{${f}}`).join(', ')}.
              </p>
            )}
            {draftChanged && (
              <Diff before={summary.text} after={draft} label="Changes from the active version" />
            )}
            <input
              type="text"
              aria-label="Reason for the change"
              placeholder="Reason for the change: what problem does it fix?"
              maxLength={500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <div className="pb-actions">
              <span className="hint">
                {others.length
                  ? `Reaches ${[briefing.title, ...others].join(', ')} once approved.`
                  : 'Takes effect once another administrator approves it.'}
              </span>
              {summary.text !== summary.default && (
                <Button size="sm" onClick={() => setDraft(summary.default)}>
                  Start from default
                </Button>
              )}
              <Button size="sm" onClick={closeDraft}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={busy || !draftChanged || !reasonOk || missing.length > 0}
                title={
                  !draftChanged
                    ? 'Change the wording first'
                    : !reasonOk
                      ? `Give a reason of at least ${MIN_REASON} characters`
                      : undefined
                }
                onClick={async () => {
                  if (
                    await post(name, `${encodeURIComponent(name)}/proposals`, {
                      text: draft,
                      reason,
                    })
                  )
                    closeDraft();
                }}
              >
                Submit for approval
              </Button>
            </div>
          </div>
        ) : proposal ? (
          <div
            className="pb-review"
            aria-label={`Proposed change to ${summary.label}`}
            role="region"
          >
            <p className="pb-review-meta">
              {proposal.kind === 'restore' ? `Restore v${proposal.restore_version}` : 'New wording'}{' '}
              proposed by {proposal.proposed_by} {ago(proposal.proposed_at)}. Reason:{' '}
              {proposal.reason}
            </p>
            <Diff
              before={summary.text}
              after={proposal.text}
              label={`Changes proposed to ${summary.label}`}
            />
            {decide(proposal)}
          </div>
        ) : collapsed ? (
          <>
            <div className="pb-text pb-clamp">{text.split('\n').slice(0, 3).join('\n')}</div>
            <button
              type="button"
              className="link-button pb-more"
              aria-expanded={false}
              onClick={() => setExpanded((current) => [...current, name])}
            >
              Show all {lines} lines
            </button>
          </>
        ) : (
          <>
            <Rendered text={text} slots={slots} />
            {long && others.length > 0 && (
              <button
                type="button"
                className="link-button pb-more"
                aria-expanded
                onClick={() => setExpanded((current) => current.filter((n) => n !== name))}
              >
                Show less
              </button>
            )}
          </>
        )}
        {problem?.at === name && <Alert tone="error">{problem.message}</Alert>}
        {childrenBelow && Object.values(slots)}
      </section>
    );
  }

  if (loadError)
    return (
      <Alert
        tone="error"
        action={
          <Button size="sm" onClick={load}>
            Retry
          </Button>
        }
      >
        Could not load the agent prompts.
      </Alert>
    );
  if (!list) return <SkeletonRows rows={6} label="Loading prompts" />;

  const pieceCount = (b: Briefing) => briefingPieces(b, variantsOf(b));

  return (
    <div className="pb">
      <p className="hint" role="note">
        {mode.state === 'unknown'
          ? 'Agent mode is unavailable. Verify whether model-assisted investigations are active before relying on prompt changes.'
          : mode.state === 'llm'
            ? 'This prompt guides model-assisted investigations. Configured audit and reconciliation rules still run independently.'
            : 'Current case investigations use deterministic evidence checks. Prompt versions apply only to model-assisted responses; they do not change audit or reconciliation rules.'}{' '}
        Each change needs a reason and approval from a second administrator.
      </p>

      <div className="pb-agents" role="group" aria-label="Agent">
        {BRIEFINGS.map((b) => {
          const names = pieceCount(b);
          const waiting = names.filter((n) => pendingByName.has(n)).length;
          const changed = names.filter((n) => byName.get(n)?.modified).length;
          return (
            <button
              key={b.id}
              type="button"
              aria-pressed={b.id === briefing.id}
              onClick={() => {
                if (b.id === briefing.id || !guard()) return;
                closeDraft();
                setFocus(null);
                setBriefingId(b.id);
              }}
            >
              <b>{b.title}</b>
              <span>
                {b.variants
                  ? `${variantsOf(b).length} ${b.variants.label.toLowerCase()}s`
                  : `${names.length} pieces`}
                {changed ? ` · ${changed} changed` : ''}
              </span>
              {waiting > 0 && <em>{waiting} waiting</em>}
            </button>
          );
        })}
      </div>

      <div className="pb-layout">
        <article className="pb-doc" aria-label={`${briefing.title} briefing`}>
          <header className="pb-doc-head">
            <div>
              <h2>{briefing.title}</h2>
              <p>{briefing.about}</p>
            </div>
            {briefing.variants && variants.length > 0 && (
              <label className="pb-variant">
                <span>{briefing.variants.label}</span>
                <select
                  value={variant ?? ''}
                  onChange={(e) => {
                    if (!guard()) return;
                    closeDraft();
                    setVariantFor((current) => ({ ...current, [briefing.id]: e.target.value }));
                  }}
                >
                  {variants.map((v) => (
                    <option key={v} value={v}>
                      {shortLabel(byName.get(v)?.label ?? v)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </header>
          <h3 className="pb-part">
            System instructions <span>Set once for every run</span>
          </h3>
          {renderSlot(briefing.system, 'system')}
          <h3 className="pb-part">
            Message <span>Sent with each run</span>
          </h3>
          {renderSlot(briefing.message, 'message')}
          {unplaced.length > 0 && briefing.id === BRIEFINGS[0].id && (
            <>
              <h3 className="pb-part">Other prompts</h3>
              {unplaced.map((p) => renderPiece({ prompt: p.name }, p.name))}
            </>
          )}
        </article>

        <aside className="pb-rail" aria-label="Change control">
          {historyFor && (
            <section className="pb-rail-card" aria-label="Version history">
              <div className="pb-rail-head">
                <h3>{shortLabel(byName.get(historyFor)?.label ?? historyFor)}</h3>
                <button type="button" className="link-button" onClick={() => setHistoryFor(null)}>
                  Close
                </button>
              </div>
              {historyError ? (
                <Alert
                  tone="error"
                  action={
                    <Button size="sm" onClick={() => setHistoryRetry((n) => n + 1)}>
                      Retry
                    </Button>
                  }
                >
                  Could not load this prompt.
                </Alert>
              ) : !history ? (
                <SkeletonRows rows={3} label="Loading prompt" />
              ) : (
                <ol className="pb-versions">
                  {history.history.map((h) => (
                    <li key={h.version}>
                      <div className="pb-version-line">
                        <b>v{h.version}</b>
                        {h.active && <Badge variant="success">Active</Badge>}
                        <span>
                          {h.created_by}, {ago(h.created_at)}
                        </span>
                      </div>
                      {h.note && <p>{h.note}</p>}
                      <div className="pb-version-tools">
                        <button
                          type="button"
                          className="link-button"
                          aria-expanded={viewing === h.version}
                          onClick={() => setViewing(viewing === h.version ? null : h.version)}
                        >
                          {viewing === h.version ? 'Hide' : 'View'} v{h.version}
                        </button>
                        {isAdmin && !h.active && !pendingByName.has(history.name) && (
                          <button
                            type="button"
                            className="link-button"
                            onClick={() => {
                              setRestoreFor(h.version);
                              setRestoreReason('');
                            }}
                          >
                            Propose restoring v{h.version}
                          </button>
                        )}
                      </div>
                      {viewing === h.version && (
                        <div
                          className="pb-text pb-text-small"
                          aria-label={`Text of version ${h.version}`}
                        >
                          {h.text.trimEnd()}
                        </div>
                      )}
                      {restoreFor === h.version && (
                        <div className="pb-restore">
                          <input
                            type="text"
                            aria-label={`Reason to restore v${h.version}`}
                            placeholder={`Why restore v${h.version}?`}
                            maxLength={500}
                            value={restoreReason}
                            onChange={(e) => setRestoreReason(e.target.value)}
                          />
                          <div className="pb-actions">
                            <Button size="sm" onClick={() => setRestoreFor(null)}>
                              Cancel
                            </Button>
                            <Button
                              size="sm"
                              variant="primary"
                              disabled={busy || restoreReason.trim().length < MIN_REASON}
                              onClick={async () => {
                                if (
                                  await post(
                                    history.name,
                                    `${encodeURIComponent(history.name)}/proposals/restore`,
                                    { version: h.version, reason: restoreReason }
                                  )
                                ) {
                                  setRestoreFor(null);
                                  goTo(history.name);
                                }
                              }}
                            >
                              Submit for approval
                            </Button>
                          </div>
                          {problem?.at === history.name && (
                            <Alert tone="error">{problem.message}</Alert>
                          )}
                        </div>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </section>
          )}

          <section className="pb-rail-card" aria-label="Prompt changes waiting for approval">
            <h3>Waiting for approval</h3>
            {pending.length === 0 ? (
              <p className="hint">No changes are waiting.</p>
            ) : (
              <ul className="pb-queue">
                {pending.map((p) => (
                  <li key={p.id}>
                    <button
                      type="button"
                      aria-label={`Review the change to ${p.label}`}
                      onClick={() => goTo(p.name)}
                    >
                      <b>{shortLabel(p.label)}</b>
                      <span>
                        {p.kind === 'restore' ? `Restore v${p.restore_version}` : 'New wording'} ·{' '}
                        {p.proposed_by} {ago(p.proposed_at)}
                      </span>
                      <span>{p.reason}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="pb-rail-card" aria-label="Recent decisions">
            <h3>Recent decisions</h3>
            {recent.length === 0 ? (
              <p className="hint">No prompt changes have been decided yet.</p>
            ) : (
              <ul className="pb-decisions">
                {recent.map((p) => (
                  <li key={p.id}>
                    <Badge
                      size="sm"
                      variant={
                        p.status === 'Approved'
                          ? 'success'
                          : p.status === 'Rejected'
                            ? 'error'
                            : 'secondary'
                      }
                    >
                      {p.status}
                    </Badge>
                    <button type="button" className="link-button" onClick={() => goTo(p.name)}>
                      {shortLabel(p.label)}
                    </button>
                    <span>
                      {p.status === 'Withdrawn'
                        ? `by ${p.proposed_by}`
                        : `${p.status.toLowerCase()} by ${p.decided_by}`}
                      {p.decided_at ? ` ${ago(p.decided_at)}` : ''}
                      {p.decision_note ? `: ${p.decision_note}` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
