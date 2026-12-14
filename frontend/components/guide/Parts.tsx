import Link from 'next/link';
import type { ReactNode } from 'react';
import { GUIDE_HOME } from '@/lib/help-routes';

export function Breadcrumb({ trail }: { trail: { label: string; href?: string }[] }) {
  return (
    <nav className="guide-crumbs" aria-label="Breadcrumb">
      <Link href={GUIDE_HOME}>User Guide</Link>
      {trail.map((item) => (
        <span key={item.label}>
          <span aria-hidden="true"> › </span>
          {item.href ? <Link href={item.href}>{item.label}</Link> : <span>{item.label}</span>}
        </span>
      ))}
    </nav>
  );
}

export function GuideSection({
  title,
  children,
  id,
  tone,
}: {
  title: string;
  children: ReactNode;
  id?: string;
  tone?: 'tip';
}) {
  return (
    <section className={`guide-section${tone ? ` guide-${tone}` : ''}`} id={id} aria-label={title}>
      <h2>{title}</h2>
      {children}
    </section>
  );
}

export function EmptyGuide({ children }: { children: ReactNode }) {
  return <div className="guide-empty">{children}</div>;
}

/** A screenshot shown under a step. Clicking enlarges it. */
export function StepFigure({
  shot,
  label,
}: {
  shot: { src: string; alt: string; path: string };
  label?: string;
}) {
  return (
    <figure className="guide-shot guide-step-shot">
      <a href={shot.src} target="_blank" rel="noreferrer">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={shot.src} alt={shot.alt} loading="lazy" />
      </a>
      <figcaption>{label ?? shot.alt} (sample data; select to enlarge)</figcaption>
    </figure>
  );
}

/** A scenario summary card used in the scenario list and inside screen guides. */
export function ScenarioCard({
  scenario,
  href,
  showTheme = false,
}: {
  scenario: {
    title: string;
    theme: string;
    situation: string;
    outcome: string;
    case?: string;
    actions: string[];
  };
  href: string;
  showTheme?: boolean;
}) {
  return (
    <Link href={href} className="guide-scn">
      {(showTheme || scenario.case) && (
        <div className="guide-scn-top">
          {showTheme ? <span className="guide-scn-theme">{scenario.theme}</span> : <span />}
          {scenario.case && <span className="guide-case">{scenario.case}</span>}
        </div>
      )}
      <strong>{scenario.title}</strong>
      <dl>
        <div>
          <dt>Situation</dt>
          <dd>{scenario.situation}</dd>
        </div>
        <div>
          <dt>You see</dt>
          <dd>{scenario.outcome}</dd>
        </div>
      </dl>
      <span className="guide-scn-foot">
        {scenario.actions.length} {scenario.actions.length === 1 ? 'step' : 'steps'} with
        screenshots
        <b aria-hidden="true">Read walkthrough</b>
      </span>
    </Link>
  );
}
