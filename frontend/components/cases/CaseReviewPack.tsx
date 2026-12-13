'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { codeLabel, plural } from '@/lib/humanize';
import { Badge, Button } from '@/components/ui';

export interface Pack {
  rule_checks: { rule_id: string; rule_name: string | null; amount: string; severity: string }[];
  findings: { conclusion: string; confidence: string }[];
  recommendation: { disposition: string; confidence: string } | null;
  evidence: { completeness: number; open_conflicts: { requirement: string; cause: string }[] };
  learned_rules: { rule_id: string; version: number; effect: string; text: string }[];
  approval: { mode: string; reasons: string[] } | null;
  handled_automatically: boolean;
}

const EFFECT: Record<string, string> = {
  agrees: 'Agrees with the agent',
  proposed_action: 'Changed the proposed action',
  handoff: 'Sent to a person',
  superseded: 'Not used',
  no_effect: 'No effect',
};

type CasePackState =
  | { status: 'loading'; pack: null; retry: () => void }
  | { status: 'unavailable'; pack: null; retry: () => void }
  | { status: 'ready'; pack: Pack | null; retry: () => void };

export function useCasePackState(caseId: string, refreshKey?: unknown): CasePackState {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    caseId: string;
    refreshKey?: unknown;
    attempt: number;
    status: 'loading' | 'unavailable' | 'ready';
    pack: Pack | null;
  }>({ caseId: '', attempt: -1, status: 'loading', pack: null });

  useEffect(() => {
    let live = true;
    setResult({ caseId, refreshKey, attempt, status: 'loading', pack: null });
    api
      .get(`/api/agent/case-pack/${caseId}`)
      .then((r) => {
        if (!live) return;
        setResult({ caseId, refreshKey, attempt, status: 'ready', pack: r.data });
      })
      .catch(() => {
        if (!live) return;
        setResult({ caseId, refreshKey, attempt, status: 'unavailable', pack: null });
      });
    return () => {
      live = false;
    };
  }, [attempt, caseId, refreshKey]);
  const retry = () => setAttempt((current) => current + 1);
  const isCurrent =
    result.caseId === caseId &&
    Object.is(result.refreshKey, refreshKey) &&
    result.attempt === attempt;
  const status = isCurrent ? result.status : 'loading';
  const pack = status === 'ready' ? result.pack : null;
  if (status === 'loading') return { status, pack: null, retry };
  if (status === 'unavailable') return { status, pack: null, retry };
  return { status, pack, retry };
}

export function useCasePack(caseId: string, refreshKey?: unknown) {
  return useCasePackState(caseId, refreshKey).pack;
}

export function CaseReviewPack({ caseId }: { caseId: string }) {
  const { pack, status, retry } = useCasePackState(caseId);
  if (status === 'loading') {
    return (
      <section className="review-pack" aria-label="Review pack" role="status">
        Loading agent review summary…
      </section>
    );
  }
  if (status === 'unavailable') {
    return (
      <section className="review-pack" aria-label="Review pack" role="alert">
        <span>Agent review summary unavailable.</span>{' '}
        <Button size="sm" variant="secondary" onClick={retry}>
          Retry
        </Button>
      </section>
    );
  }
  if (!pack || !pack.recommendation) return null;
  const { approval } = pack;
  const approvalLabel = !approval
    ? 'Policy result unavailable'
    : pack.handled_automatically
      ? 'Handled automatically'
      : approval.mode === 'auto'
        ? 'Eligible for automatic handling'
        : 'Finance approval required';
  const approvalDetail = !approval
    ? 'No decision authority recorded'
    : pack.handled_automatically
      ? 'Policy applied'
      : approval.mode === 'auto'
        ? 'Policy allows automatic handling'
        : 'A Finance user must decide';
  return (
    <section className="review-pack" aria-label="Review pack">
      <div className="ac-tiles">
        <div className="ac-tile">
          <small>Rule checks</small>
          <b>{pack.rule_checks.length}</b>
          <em>{pack.rule_checks.map((c) => c.rule_name || codeLabel(c.rule_id)).join(', ')}</em>
        </div>
        {(pack.evidence.completeness < 100 || pack.evidence.open_conflicts.length > 0) && (
          <div className="ac-tile warn">
            <small>Evidence</small>
            <b>{pack.evidence.completeness}%</b>
            <em>
              {pack.evidence.open_conflicts.length
                ? plural(pack.evidence.open_conflicts.length, 'conflict')
                : 'Incomplete'}
            </em>
          </div>
        )}
        <div className="ac-tile">
          <small>Learned rules</small>
          <b>{pack.learned_rules.length}</b>
          <em>applied</em>
        </div>
        <div
          className={`ac-tile${approval?.mode === 'auto' && approval ? '' : ' warn'}`}
          aria-label="Decision authority"
        >
          <small>Decision authority</small>
          <b>{approvalLabel}</b>
          <em>{approvalDetail}</em>
        </div>
      </div>
      {pack.learned_rules.length > 0 && (
        <ul className="review-pack-rules">
          {pack.learned_rules.map((r) => (
            <li key={`${r.rule_id}-${r.version}`}>
              <Badge size="sm">{EFFECT[r.effect] ?? r.effect}</Badge> {r.text}
            </li>
          ))}
        </ul>
      )}
      {approval && approval.mode !== 'auto' && approval.reasons.length > 0 && (
        <p className="review-pack-why">
          Finance approval is required because: {approval.reasons.join('; ')}.
        </p>
      )}
    </section>
  );
}
