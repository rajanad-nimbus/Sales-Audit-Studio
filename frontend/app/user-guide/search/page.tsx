'use client';

import { Suspense } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useGuide } from '@/components/guide/useGuide';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { TOPIC_DETAILS } from '@/lib/help-detail';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_DEFINITION_GROUPS } from '@/lib/help-scenarios';
import { GUIDE_HOME, scenarioHref, topicHref, workflowHref } from '@/lib/help-routes';

function Results() {
  const q = (useSearchParams().get('q') ?? '').trim();
  const guide = useGuide();
  const needle = q.toLocaleLowerCase();
  const has = (text: string) => text.toLocaleLowerCase().includes(needle);

  const screens = guide.topics.filter((topic) => {
    const d = TOPIC_DETAILS[topic.path];
    return has(
      [
        topic.title,
        topic.summary,
        guide.labelFor(topic.path),
        ...topic.steps,
        ...(topic.notes ?? []),
        d?.purpose,
        d?.result,
        ...(d?.before ?? []),
        ...(d?.tips ?? []),
        ...(d?.troubleshooting ?? []).flatMap((t) => [t.problem, t.fix]),
      ].join(' ')
    );
  });
  const workflows = guide.workflows.filter((w) =>
    has(`${w.title} ${w.summary} ${w.steps.map((s) => `${s.title} ${s.detail}`).join(' ')}`)
  );
  const scenarios = guide.scenarios.filter((s) =>
    has(`${s.title} ${s.situation} ${s.outcome} ${s.case ?? ''} ${s.actions.join(' ')}`)
  );
  const terms = GUIDE_DEFINITION_GROUPS.flatMap((g) => g.terms).filter((t) =>
    has(`${t.term} ${t.meaning} ${t.example ?? ''}`)
  );
  const calcs = GUIDE_CALCULATIONS.filter((c) =>
    has(`${c.title} ${c.meaning} ${c.formula.join(' ')}`)
  );
  const total = screens.length + workflows.length + scenarios.length + terms.length + calcs.length;

  return (
    <div className="guide-stack">
      <Breadcrumb trail={[{ label: 'Search' }]} />
      <div className="guide-head">
        <h2>{q ? `Results for “${q}”` : 'Search the guide'}</h2>
        {q && (
          <p>
            {total} matches across topics, workflows, scenarios, calculations and glossary terms.
          </p>
        )}
      </div>
      {!q && <EmptyGuide>Type a task, screen, error or term in the search box above.</EmptyGuide>}
      {q && total === 0 && (
        <EmptyGuide>
          Nothing matched. Try a shorter phrase, or browse the{' '}
          <Link href={`${GUIDE_HOME}/topics`}>topics</Link>.
        </EmptyGuide>
      )}
      {screens.length > 0 && (
        <section className="guide-section" aria-label="Topics">
          <h3>Topics</h3>
          <ul className="guide-list">
            {screens.map((t) => (
              <li key={t.path}>
                <Link href={topicHref(t.path)}>{guide.labelFor(t.path) ?? t.title}</Link>
                <span>{t.summary}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {workflows.length > 0 && (
        <section className="guide-section" aria-label="Workflows">
          <h3>Workflows</h3>
          <ul className="guide-list">
            {workflows.map((w) => (
              <li key={w.id}>
                <Link href={workflowHref(w.id)}>{w.title}</Link>
                <span>{w.summary}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {scenarios.length > 0 && (
        <section className="guide-section" aria-label="Scenarios">
          <h3>Scenarios</h3>
          <ul className="guide-list">
            {scenarios.map((s) => (
              <li key={s.id}>
                <Link href={scenarioHref(s.id)}>{s.title}</Link>
                <span>{s.situation}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {calcs.length > 0 && (
        <section className="guide-section" aria-label="Calculations">
          <h3>Calculations</h3>
          <ul className="guide-list">
            {calcs.map((c) => (
              <li key={c.id}>
                <Link href={`${GUIDE_HOME}/calculations#${c.id}`}>{c.title}</Link>
                <span>{c.formula[0]}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {terms.length > 0 && (
        <section className="guide-section" aria-label="Definitions">
          <h3>Definitions</h3>
          <dl className="guide-defs">
            {terms.map((t) => (
              <div key={t.term}>
                <dt>{t.term}</dt>
                <dd>{t.meaning}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </div>
  );
}

export default function GuideSearch() {
  return (
    <Suspense fallback={null}>
      <Results />
    </Suspense>
  );
}
