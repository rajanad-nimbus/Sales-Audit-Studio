import { HELP_TOPICS, HELP_WORKFLOWS, type HelpTopic, type HelpWorkflow } from '@/lib/help';
import { GUIDE_SCENARIOS, type HelpScenario } from '@/lib/help-scenarios';
import type { Screen } from '@/components/MeProvider';

export const GUIDE_HOME = '/user-guide';

/** URL segment for a screen guide: `/store-days` → `store-days`, `/` → `workspace`. */
export const topicSlug = (path: string) =>
  path === '/' ? 'workspace' : path.replace(/^\//, '').replace(/\//g, '-');
export const topicHref = (path: string) => `${GUIDE_HOME}/topics/${topicSlug(path)}`;
export const workflowHref = (id: string) => `${GUIDE_HOME}/workflows/${id}`;
export const CASES_PATH = '/cases';
/** Scenarios that raise a case live on the Cases topic page; the rest keep their own page. */
export const scenarioHref = (id: string) => {
  const scenario = GUIDE_SCENARIOS.find((item) => item.id === id);
  return scenario?.case ? `${topicHref(CASES_PATH)}#scn-${id}` : `${GUIDE_HOME}/scenarios/${id}`;
};

/** Scenarios shown in full on a topic page. The Cases page holds every scenario that raises a case. */
export function scenariosForTopic(path: string): HelpScenario[] {
  return path === CASES_PATH
    ? GUIDE_SCENARIOS.filter((item) => item.case)
    : GUIDE_SCENARIOS.filter((item) => !item.case && item.paths.includes(path));
}

/** Case scenarios that touch another screen, linked from that screen's page. */
export function caseScenariosTouching(path: string): HelpScenario[] {
  return path === CASES_PATH
    ? []
    : GUIDE_SCENARIOS.filter((item) => item.case && item.paths.includes(path));
}

/**
 * One guide per screen. A few screens have more than one help entry; they are merged so each screen
 * has a single page: the first entry names it and the steps and notes are combined without repeats.
 */
export const GUIDE_TOPICS: HelpTopic[] = Object.values(
  HELP_TOPICS.filter((topic) => topic.path !== GUIDE_HOME).reduce<Record<string, HelpTopic>>(
    (byPath, topic) => {
      const existing = byPath[topic.path];
      byPath[topic.path] = existing
        ? {
            ...existing,
            steps: [...new Set([...existing.steps, ...topic.steps])],
            notes: [...new Set([...(existing.notes ?? []), ...(topic.notes ?? [])])],
          }
        : topic;
      return byPath;
    },
    {}
  )
);

export const topicForSlug = (slug: string) =>
  GUIDE_TOPICS.find((topic) => topicSlug(topic.path) === slug);
export const workflowForId = (id: string): HelpWorkflow | undefined =>
  HELP_WORKFLOWS.find((workflow) => workflow.id === id);

export const GUIDE_GROUP_ORDER = [
  'Workspace',
  'Store Day Audit',
  'Cash & Banking',
  'Investigate & Correct',
  'Agents',
  'Reports',
  'Data & Integrations',
  'Diagnostics',
  'Configuration',
  'Your Account',
];

export interface GuideGroup {
  title: string;
  topics: HelpTopic[];
}

/** Screen guides the signed-in user can open, grouped the way the main menu groups screens. */
export function groupTopics(screens: Screen[] | undefined): GuideGroup[] {
  const groups = new Map<string, HelpTopic[]>();
  for (const topic of GUIDE_TOPICS) {
    const screen = screens?.find((item) => item.path === topic.path && item.allowed);
    if (!screen) continue;
    groups.set(screen.group, [...(groups.get(screen.group) ?? []), topic]);
  }
  const rank = (title: string) => {
    const index = GUIDE_GROUP_ORDER.indexOf(title);
    return index === -1 ? GUIDE_GROUP_ORDER.length : index;
  };
  return [...groups.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([title, topics]) => ({ title, topics }));
}
