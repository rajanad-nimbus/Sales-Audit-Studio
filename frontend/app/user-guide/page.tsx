'use client';

import Link from 'next/link';
import { useGuide } from '@/components/guide/useGuide';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_BASICS } from '@/lib/help-detail';
import { GUIDE_HOME, workflowHref } from '@/lib/help-routes';

export default function UserGuideHome() {
  const guide = useGuide();
  const tiles = [
    {
      href: `${GUIDE_HOME}/topics`,
      title: 'Topics',
      text: 'One page per screen: steps with screenshots, tips, fixes and worked scenarios.',
      count: `${guide.topics.length} topics`,
    },
    {
      href: `${GUIDE_HOME}/workflows`,
      title: 'Workflows',
      text: 'End-to-end procedures that span several screens.',
      count: `${guide.workflows.length} workflows`,
    },
    {
      href: `${GUIDE_HOME}/calculations`,
      title: 'Calculations',
      text: 'The formula behind each total, with worked examples you can check.',
      count: `${GUIDE_CALCULATIONS.length} formulas`,
    },
    {
      href: `${GUIDE_HOME}/glossary`,
      title: 'Glossary',
      text: 'Plain-language meaning of the terms used across Sales Audit Studio.',
      count: 'Glossary',
    },
  ];
  return (
    <div className="guide-stack">
      <section className="guide-tiles" aria-label="Guide sections">
        {tiles.map((tile) => (
          <Link key={tile.href} href={tile.href} className="guide-tile">
            <span className="guide-tile-count">{tile.count}</span>
            <strong>{tile.title}</strong>
            <span>{tile.text}</span>
          </Link>
        ))}
      </section>

      {guide.workflows.length > 0 && (
        <section className="guide-card">
          <h2>Common starting points</h2>
          <ul className="guide-list">
            {guide.workflows.slice(0, 4).map((workflow) => (
              <li key={workflow.id}>
                <Link href={workflowHref(workflow.id)}>{workflow.title}</Link>
                <span>{workflow.summary}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {GUIDE_BASICS.map((section) => (
        <section className="guide-card" key={section.title} aria-labelledby={`b-${section.title}`}>
          <h2 id={`b-${section.title}`}>{section.title}</h2>
          {section.body && <p>{section.body}</p>}
          {section.points && (
            <ul className="guide-bullets">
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
