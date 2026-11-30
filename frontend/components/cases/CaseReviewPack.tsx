'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { codeLabel, plural } from '@/lib/humanize';
import { Badge } from '@/components/ui';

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

export function useCasePack(caseId: string, refreshKey?: unknown) {
  const [pack, setPack] = useState<Pack | null>(null);

  useEffect(() => {
    let live = true;
    api
      .get(`/api/agent/case-pack/${caseId}`)
      .then((r) => live && setPack(r.data))
      .catch(() => live && setPack(null));
    return () => {
      live = false;
    };
  }, [caseId, refreshKey]);
  return pack;
}

export function CaseReviewPack({ caseId }: { caseId: string }) {
  const pack = useCasePack(caseId);
  if (!pack || !pack.recommendation) return null;
  const { approval } = pack;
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
        <div className={`ac-tile${approval?.mode === 'auto' ? '' : ' warn'}`}>
          <small>Approval</small>
          <b>
            {pack.handled_automatically
              ? 'Automatic'
              : approval?.mode === 'auto'
                ? 'Can run automatically'
                : 'Your approval'}
          </b>
          <em />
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
        <p className="review-pack-why">Needs you because: {approval.reasons.join('; ')}.</p>
      )}
    </section>
  );
}
