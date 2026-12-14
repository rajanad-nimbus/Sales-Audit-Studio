'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useGuide } from '@/components/guide/useGuide';
import { StepFigure } from '@/components/guide/Parts';
import { shotForPath } from '@/lib/help-steps';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { GUIDE_HOME, workflowForId } from '@/lib/help-routes';

export default function WorkflowGuide() {
  const { id } = useParams<{ id: string }>();
  const guide = useGuide();
  const workflow = workflowForId(id);
  const allowed = workflow ? guide.workflows.some((item) => item.id === workflow.id) : false;

  if (!workflow || !allowed) {
    return (
      <div className="guide-stack">
        <Breadcrumb trail={[{ label: 'Workflows', href: `${GUIDE_HOME}/workflows` }]} />
        <EmptyGuide>
          {guide.loaded ? 'This workflow is not available for your role.' : 'Loading the guide…'}{' '}
          <Link href={`${GUIDE_HOME}/workflows`}>Back to workflows</Link>
        </EmptyGuide>
      </div>
    );
  }

  return (
    <article className="guide-stack">
      <Breadcrumb
        trail={[{ label: 'Workflows', href: `${GUIDE_HOME}/workflows` }, { label: workflow.title }]}
      />
      <header className="guide-article-head">
        <div>
          <h2>{workflow.title}</h2>
          <p>{workflow.summary}</p>
        </div>
        <Link className="btn-primary" href={workflow.steps[0].path}>
          Start: {workflow.steps[0].title}
        </Link>
      </header>
      <ol className="guide-timeline">
        {workflow.steps.map((step, index) => {
          // Show a screenshot only when it differs from the previous step's.
          const shot = shotForPath(step.path);
          const prevShot = index > 0 ? shotForPath(workflow.steps[index - 1].path) : undefined;
          const showShot = shot && shot.src !== prevShot?.src;
          return (
            <li key={step.title}>
              <span className="guide-timeline-n" aria-hidden="true">
                {index + 1}
              </span>
              <div>
                <h3>{step.title}</h3>
                <p>{step.detail}</p>
                {showShot && <StepFigure shot={shot} />}
                <Link href={step.path} className="guide-open-link">
                  Open {guide.labelFor(step.path.split('#')[0]) ?? step.path}
                </Link>
              </div>
            </li>
          );
        })}
      </ol>
    </article>
  );
}
