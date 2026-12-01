'use client';

import { createContext, useContext, useMemo } from 'react';
import type { ReactNode } from 'react';
import { caseMoney } from '@/lib/api';
import type {
  Case,
  Decision,
  Finding,
  NimbusException,
  Recommendation,
  TimelineItem,
  Validation,
  Workflow,
} from '@/lib/api';
import { codeLabel, humanizeKey } from '@/lib/humanize';
import { caseTimelineEventDescription, isVisibleCaseTimelineEvent } from '@/lib/caseTimeline';
import { formatDateTime } from '@/lib/preferences';
import { useCasePack } from './CaseReviewPack';

/** The five phases of a case, in order. Each one is a place the case can wait. */
const PHASES = ['Detected', 'Investigated', 'Decision', 'Action', 'Validation'] as const;

const PHASE_OF_EVENT: [RegExp, number][] = [
  [/^CASE_(CREATED|UPDATED)/, 0],
  [/^(SPECIALIST|AGENT|EVIDENCE|INVESTIGATION|JUDGMENT)/, 1],
  [/^(HUMAN_DECISION|POLICY_EVALUATED|APPROVAL_POLICY)/, 2],
  [/^(WORKFLOW|ACTION)/, 3],
  [/^(VALIDATION|CASE_CLOSED|CASE_EVIDENCE|CASE_REOPENED)/, 4],
];

type Who = 'agent' | 'person' | 'system';
const AGENT_ACTOR = /(agent|specialist|investigation|evidence-validation|approval-policy)/i;
const SYSTEM_ACTOR = /(engine|orchestrator|system|reconciliation|batch|ingest)/i;
export const whoIs = (actor: string): Who =>
  AGENT_ACTOR.test(actor) ? 'agent' : SYSTEM_ACTOR.test(actor) ? 'system' : 'person';
const shortTime = (iso: string) =>
  formatDateTime(iso, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const WHO_LABEL: Record<Who, string> = { agent: 'Agent', person: 'Person', system: 'System' };

interface Props {
  c: Case;
  exceptions: NimbusException[];
  findings: Finding[];
  recommendations: Recommendation[];
  decisions: Decision[];
  workflows: Workflow[];
  validations: Validation[];
  timeline: TimelineItem[];
  timelineHasMore?: boolean;
}

/** Where the case is waiting now, from what has actually happened rather than the status label alone. */
function currentPhase(p: Props): number {
  const { c, workflows } = p;
  if (c.status === 'Closed') return PHASES.length; // everything is done
  if (c.status === 'Pending Validation') return 4;
  if (c.status === 'Resolving' || workflows.some((w) => w.state === 'Pending')) return 3;
  if (c.investigation_status === 'Ready for Decision') return 2;
  return 1;
}

interface Phase {
  result: string[];
}

interface Steps {
  current: number;
  closed: boolean;
  timelineHasMore: boolean;
  events: TimelineItem[][];
  phases: Phase[];
}

interface ActivityGroup {
  events: TimelineItem[];
}

function compactRepeatedSystemUpdates(events: TimelineItem[]): ActivityGroup[] {
  const groups: ActivityGroup[] = [];
  for (const event of events) {
    const previous = groups.at(-1)?.events.at(-1);
    const repeatedSystemUpdate =
      event.event_type === 'CASE_UPDATED' &&
      whoIs(event.actor) === 'system' &&
      !!event.description.trim() &&
      previous?.event_type === event.event_type &&
      previous.actor === event.actor &&
      previous.description === event.description;
    if (repeatedSystemUpdate) groups.at(-1)!.events.push(event);
    else groups.push({ events: [event] });
  }
  return groups;
}

const StepsContext = createContext<Steps | null>(null);
const useSteps = () => {
  const steps = useContext(StepsContext);
  if (!steps) throw new Error('Step components must be used inside CaseSteps');
  return steps;
};

/** Computes where the case is and shares it with the progress strip and every step section. */
export function CaseSteps(props: Props & { children: ReactNode }) {
  const {
    c,
    exceptions,
    findings,
    recommendations,
    decisions,
    workflows,
    validations,
    timeline,
    timelineHasMore = false,
  } = props;
  const current = currentPhase(props);
  const pack = useCasePack(c.id, `${c.status}-${decisions.length}`);
  const money = (v: string | number) => caseMoney(v, c.currency);

  // Group the real events, oldest first, into phases. An event this screen does not know stays with the phase before it.
  const events = useMemo(() => {
    const byPhase: TimelineItem[][] = PHASES.map(() => []);
    let last = 0;
    for (const e of [...timeline].filter(isVisibleCaseTimelineEvent).reverse()) {
      const hit = PHASE_OF_EVENT.find(([re]) => re.test(e.event_type));
      last = hit ? hit[1] : last;
      byPhase[last].push(e);
    }
    return byPhase;
  }, [timeline]);

  const rec = recommendations[0];
  const rules = exceptions.map((e) => e.detection_rule_name || codeLabel(e.exception_type));
  const reasons = pack?.approval?.mode === 'auto' ? [] : (pack?.approval?.reasons ?? []);

  const phases: Phase[] = [
    {
      result: [
        `${exceptions.length} audit rule check${exceptions.length === 1 ? '' : 's'} failed: ${rules.join(', ') || 'none recorded'}.`,
        `Exception amount ${money(c.total_exception_amount)}.`,
      ],
    },
    {
      result: [
        findings.length
          ? `${findings.length} finding${findings.length === 1 ? '' : 's'}, listed below.`
          : 'No findings recorded.',
        ...(rec
          ? [
              `Recommends ${humanizeKey(rec.disposition_type)} (${humanizeKey(rec.action_class)}), ${rec.confidence} confidence.`,
            ]
          : []),
        ...(pack?.learned_rules.length
          ? pack.learned_rules.map((r) => `Learned rule applied: ${r.text}`)
          : []),
        `Evidence completeness ${c.evidence_completeness}%.`,
      ],
    },
    {
      result: decisions.length
        ? decisions.map((d) => `${d.decision} by ${d.actor}.`)
        : [
            'Waiting for a person to decide.',
            ...(reasons.length ? [`Why a person is needed: ${reasons.join('; ')}.`] : []),
          ],
    },
    {
      result: workflows.length
        ? workflows.map((w) => `${humanizeKey(w.workflow_type)}: ${w.state}. ${w.current_step}`)
        : ['No action started.'],
    },
    {
      result: validations.length
        ? validations.map(
            (v) => `${v.status}${v.verification_result ? `: ${v.verification_result}` : ''}`
          )
        : [c.status === 'Closed' ? 'Closed.' : 'Waiting for fresh data to confirm the correction.'],
    },
  ];

  const closed = c.status === 'Closed';
  return (
    <StepsContext.Provider value={{ current, closed, timelineHasMore, events, phases }}>
      {props.children}
    </StepsContext.Provider>
  );
}

/** A reached step keeps its checks and activity visible; future steps show only their status. */
export function StepSection({
  phase,
  hasContent,
  whenCurrent,
  children,
}: {
  phase: number;
  hasContent: boolean;
  whenCurrent?: ReactNode;
  children: ReactNode;
}) {
  const { current, closed, timelineHasMore, events, phases } = useSteps();
  const isCurrent = phase === Math.min(current, PHASES.length - 1);
  const reached = phase <= current || hasContent || events[phase].length > 0;
  const expanded = reached;
  const list = events[phase];
  const activityGroups = compactRepeatedSystemUpdates(list);
  const state = !reached ? 'future' : phase < current ? 'done' : 'current';
  return (
    <section
      id={`case-step-${phase}`}
      className={`case-step ${state}${expanded ? ' expanded' : ''}`}
      aria-labelledby={`case-step-${phase}-h`}
    >
      <div className="case-step-head">
        <i aria-hidden>{state === 'done' ? '✓' : phase + 1}</i>
        <h2 id={`case-step-${phase}-h`}>{PHASES[phase]}</h2>
        {reached && !expanded && (
          <span className="case-step-result">{phases[phase].result[0]}</span>
        )}
        {reached && (
          <span className="case-step-meta">
            {isCurrent && !closed ? (
              <b>You are here</b>
            ) : (
              <>
                {[...new Set(list.map((e) => whoIs(e.actor)))].map((w) => WHO_LABEL[w]).join(' + ')}
                {list.length > 0 && ` · ${shortTime(list[list.length - 1].created_at)}`}
              </>
            )}
          </span>
        )}
      </div>
      {reached && (
        <div className="case-step-body">
          {isCurrent && whenCurrent}
          {children}
          {activityGroups.length > 0 && (
            <ol className="case-progress-events" aria-label={`${PHASES[phase]} activity`}>
              {activityGroups.map(({ events: grouped }) => {
                const first = grouped[0];
                const last = grouped[grouped.length - 1];
                return (
                  <li key={first.id}>
                    <time>
                      {formatDateTime(first.created_at)}
                      {grouped.length > 1 && ` – ${formatDateTime(last.created_at)}`}
                    </time>
                    <span>
                      <em title={first.actor}>{WHO_LABEL[whoIs(first.actor)]}</em>{' '}
                      {caseTimelineEventDescription(first)}
                      {grouped.length > 1 && (
                        <small className="case-progress-repeat-summary">
                          {grouped.length} identical updates
                          {timelineHasMore
                            ? ' in loaded history · older activity is available in Activity & notes'
                            : ' · all entries remain in Activity & notes'}
                        </small>
                      )}
                    </span>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      )}
    </section>
  );
}
