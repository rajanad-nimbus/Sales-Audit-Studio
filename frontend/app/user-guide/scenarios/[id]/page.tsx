'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useGuide } from '@/components/guide/useGuide';
import { ScenarioBody } from '@/components/guide/ScenarioBody';
import { Breadcrumb, EmptyGuide, GuideSection, StepFigure } from '@/components/guide/Parts';
import { SCENARIO_NOTES } from '@/lib/help-scenario-notes';
import { shotForStep } from '@/lib/help-steps';
import { GUIDE_SCENARIOS } from '@/lib/help-scenarios';
import { GUIDE_HOME, scenarioHref, topicHref, GUIDE_TOPICS } from '@/lib/help-routes';

export default function ScenarioGuide() {
  const { id } = useParams<{ id: string }>();
  const guide = useGuide();
  const scenario = GUIDE_SCENARIOS.find((item) => item.id === id);
  const allowed = scenario ? scenario.paths.some(guide.canOpen) : false;

  if (!scenario || !allowed) {
    return (
      <div className="guide-stack">
        <Breadcrumb trail={[{ label: 'Topics', href: `${GUIDE_HOME}/topics` }]} />
        <EmptyGuide>
          {guide.loaded ? 'This scenario is not available for your role.' : 'Loading the guide…'}{' '}
          <Link href={`${GUIDE_HOME}/topics`}>Back to topics</Link>
        </EmptyGuide>
      </div>
    );
  }

  const home = GUIDE_TOPICS.find((t) => scenario.paths.includes(t.path) && guide.canOpen(t.path));
  const note = SCENARIO_NOTES[scenario.id];
  const same = guide.scenarios.filter((item) => item.theme === scenario.theme && item.id !== id);
  const screens = scenario.paths.filter(guide.canOpen);

  return (
    <article className="guide-stack">
      <Breadcrumb
        trail={[
          { label: 'Topics', href: `${GUIDE_HOME}/topics` },
          ...(home
            ? [{ label: guide.labelFor(home.path) ?? home.title, href: topicHref(home.path) }]
            : []),
          { label: scenario.title },
        ]}
      />
      <ScenarioBody scenario={scenario} />
      {screens.length > 0 && (
        <GuideSection title="Screens involved">
          <ul className="guide-chips">
            {screens.map((path) => (
              <li key={path}>
                <Link href={GUIDE_TOPICS.some((t) => t.path === path) ? topicHref(path) : path}>
                  {guide.labelFor(path) ?? path}
                </Link>
              </li>
            ))}
          </ul>
        </GuideSection>
      )}
      {same.length > 0 && (
        <GuideSection title={`More scenarios: ${scenario.theme}`}>
          <ul className="guide-list">
            {same.slice(0, 4).map((item) => (
              <li key={item.id}>
                <Link href={scenarioHref(item.id)}>{item.title}</Link>
              </li>
            ))}
          </ul>
        </GuideSection>
      )}
    </article>
  );
}
