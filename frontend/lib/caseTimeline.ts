import type { TimelineItem } from '@/lib/api';
import { genericAuditTerms, humanizeCodesInText, humanizeKey } from '@/lib/humanize';

export function caseTimelineEventTitle(event: TimelineItem) {
  if (event.event_type === 'AGENT_EVIDENCE_FALLBACK') return 'Source data recheck';
  if (event.event_type === 'INVESTIGATION_COMPLETED') return 'Recommendation recorded';
  return genericAuditTerms(humanizeKey(event.event_type));
}

export function caseTimelineDescription(description: string) {
  const text = description.trim();
  if (/^Synthetic scenario loaded:/i.test(text)) return 'Scenario data loaded for review.';
  if (/^Read-only case-scoped evidence pass recorded missing lookup outcomes$/i.test(text))
    return 'Read-only evidence recheck.';
  if (/recommended request evidence/i.test(text))
    return 'Saved recommendation: matching source data is needed to confirm the cause.';
  if (
    /^Read-only evidence validation fallback ran because no agent tool steps were returned$/i.test(
      text
    )
  )
    return 'The specialist returned no tool steps. Read-only fallback checks ran; human review is required.';
  if (
    /^Read-only evidence validation fallback ran because the agent returned no structured finding$/i.test(
      text
    )
  )
    return 'No structured finding was returned. The read-only evidence fallback ran; human review is still required.';
  const recommendation = text.match(
    /^Investigation [\w-]+ produced (.+?) recommendation \(ontology-[^)]+\)$/i
  );
  if (recommendation) {
    if (/^request evidence$/i.test(recommendation[1]))
      return 'Saved recommendation: matching source data is needed to confirm the cause.';
    return `Recommendation disposition: ${recommendation[1]}.`;
  }
  return humanizeCodesInText(text);
}

export function isVisibleCaseTimelineEvent(event: TimelineItem) {
  return event.event_type !== 'DEMO_SCENARIO_CREATED';
}

export function caseTimelineEventDescription(event: TimelineItem) {
  if (event.action_detail?.kind === 'duplicate_exclusion') {
    const checks = event.action_detail.match_basis.length;
    return `The Store Day Agent confirmed an exact match across ${checks} fingerprint checks, excluded the copy from Store Day totals, and closed the case.`;
  }
  const activity = event.specialist_activity;
  if (
    activity?.kind === 'agent_run' &&
    /no result returned/i.test(activity.status) &&
    !activity.summary.trim()
  ) {
    return 'No structured finding was returned. The existing recommendation remains in effect.';
  }
  return caseTimelineDescription(event.description);
}
