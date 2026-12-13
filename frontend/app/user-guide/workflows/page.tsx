'use client';

import Link from 'next/link';
import { useGuide } from '@/components/guide/useGuide';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { workflowHref } from '@/lib/help-routes';

export default function Workflows() {
  const guide = useGuide();
  return (
    <div className="guide-stack">
      <Breadcrumb trail={[{ label: 'Workflows' }]} />
      <div className="guide-head">
        <h2>Workflows</h2>
        <p>
          Procedures that move across several screens. A workflow appears when you can open every
          screen in it.
        </p>
      </div>
      {guide.workflows.length === 0 ? (
        <EmptyGuide>
          {guide.loaded
            ? 'No complete workflow is available to your role. Use the screen guides for individual tasks.'
            : 'Loading the guides for your role…'}
        </EmptyGuide>
      ) : (
        <div className="guide-grid">
          {guide.workflows.map((workflow) => (
            <Link
              key={workflow.id}
              href={workflowHref(workflow.id)}
              className="guide-card guide-link-card"
            >
              <strong>{workflow.title}</strong>
              <span>{workflow.summary}</span>
              <small>{workflow.steps.length} steps</small>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
