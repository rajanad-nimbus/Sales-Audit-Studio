'use client';

import Link from 'next/link';
import { useGuide } from '@/components/guide/useGuide';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_BASICS } from '@/lib/help-detail';
import { TOTAL_CODES } from '@/lib/help-total-codes';
import { GUIDE_DEFINITION_GROUPS } from '@/lib/help-scenarios';
import { GUIDE_HOME, workflowHref } from '@/lib/help-routes';

const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** "Label: text" → { head, text }; a point without a label keeps its text. */
function split(point: string) {
  const i = point.indexOf(':');
  return i > 0 && i < 40
    ? { head: point.slice(0, i), text: sentence(point.slice(i + 1).trim()) }
    : { head: '', text: point };
}

export default function UserGuideHome() {
  const guide = useGuide();
  const terms = GUIDE_DEFINITION_GROUPS.reduce((sum, g) => sum + g.terms.length, 0);
  const [flow, roles, ...rest] = GUIDE_BASICS;
  const stages = (flow?.points ?? []).map(split);
  const roleRows = (roles?.points ?? []).map(split);

  const index = [
    {
      href: `${GUIDE_HOME}/topics`,
      title: 'Topics',
      text: 'One page per screen, with steps, screenshots, fixes and worked scenarios.',
      count: guide.topics.length,
    },
    {
      href: `${GUIDE_HOME}/workflows`,
      title: 'Workflows',
      text: 'End-to-end procedures that span several screens.',
      count: guide.workflows.length,
    },
    {
      href: `${GUIDE_HOME}/calculations`,
      title: 'Calculations',
      text: 'The formula behind each total, with examples you can check.',
      count: GUIDE_CALCULATIONS.length,
    },
    {
      href: `${GUIDE_HOME}/total-codes`,
      title: 'Totals reference',
      text: 'Every total and how it is built.',
      count: TOTAL_CODES.length,
    },
    {
      href: `${GUIDE_HOME}/glossary`,
      title: 'Glossary',
      text: 'Plain-language meaning of the terms used across Sales Audit Studio.',
      count: terms,
    },
  ];

  return (
    <div className="gh">
      <header className="gh-intro">
        <h1>Every store day, from register to ledger</h1>
        {flow?.body && <p>{flow.body}</p>}
      </header>

      {stages.length > 0 && (
        <section aria-labelledby="gh-flow">
          <h2 id="gh-flow" className="gh-visually-hidden">
            {flow.title}
          </h2>
          <ol className="gh-rail">
            {stages.map((stage, n) => (
              <li key={stage.head || n}>
                <span className="gh-rail-dot" aria-hidden="true">
                  {n + 1}
                </span>
                <strong>{stage.head}</strong>
                <p>{stage.text}</p>
              </li>
            ))}
          </ol>
        </section>
      )}

      <div className="gh-split">
        <section aria-labelledby="gh-browse">
          <h2 id="gh-browse" className="gh-h2">
            Browse the guide
          </h2>
          <nav aria-label="Guide sections">
            <ul className="gh-index">
              {index.map((item) => (
                <li key={item.href}>
                  <Link href={item.href}>
                    <span className="gh-index-text">
                      <b>{item.title}</b>
                      <span>{item.text}</span>
                    </span>
                    <span className="gh-index-count" aria-label={`${item.count} entries`}>
                      {item.count}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
        </section>

        {guide.workflows.length > 0 && (
          <section aria-labelledby="gh-tasks">
            <h2 id="gh-tasks" className="gh-h2">
              Start with a task
            </h2>
            <ul className="gh-tasks">
              {guide.workflows.slice(0, 5).map((workflow) => (
                <li key={workflow.id}>
                  <Link href={workflowHref(workflow.id)}>{workflow.title}</Link>
                  <span>{workflow.summary}</span>
                  <small>{workflow.steps.length} steps</small>
                </li>
              ))}
            </ul>
            <Link href={`${GUIDE_HOME}/workflows`} className="gh-more">
              All {guide.workflows.length} workflows
            </Link>
          </section>
        )}
      </div>

      {roles && (
        <section aria-labelledby="gh-roles" className="gh-block">
          <h2 id="gh-roles" className="gh-h2">
            {roles.title}
          </h2>
          <dl className="gh-roles">
            {roleRows
              .filter((r) => r.head)
              .map((r) => (
                <div key={r.head}>
                  <dt>{r.head}</dt>
                  <dd>{r.text}</dd>
                </div>
              ))}
          </dl>
          {roleRows
            .filter((r) => !r.head)
            .map((r) => (
              <p key={r.text} className="gh-note">
                {r.text}
              </p>
            ))}
        </section>
      )}

      {rest.map((section) => (
        <section className="gh-block" key={section.title} aria-labelledby={`b-${section.title}`}>
          <h2 id={`b-${section.title}`} className="gh-h2">
            {section.title}
          </h2>
          {section.body && <p className="gh-lede">{section.body}</p>}
          {section.points && (
            <ul className="gh-points">
              {section.points.map((point) => (
                <li key={point}>{point}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  );
}
