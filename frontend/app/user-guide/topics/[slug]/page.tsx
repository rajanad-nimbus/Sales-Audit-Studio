'use client';

import { Fragment, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useGuide } from '@/components/guide/useGuide';
import {
  Breadcrumb,
  EmptyGuide,
  GuideSection,
  ScenarioCard,
  StepFigure,
} from '@/components/guide/Parts';
import { shotForStep } from '@/lib/help-steps';
import { TOPIC_DETAILS, TOPIC_SCREENSHOTS } from '@/lib/help-detail';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { ScenarioBody } from '@/components/guide/ScenarioBody';
import { SCENARIO_THEMES } from '@/lib/help-scenarios';
import {
  GUIDE_HOME,
  caseScenariosTouching,
  scenarioHref,
  scenariosForTopic,
  topicForSlug,
  topicHref,
} from '@/lib/help-routes';

export default function ScreenGuide() {
  const { slug } = useParams<{ slug: string }>();
  const guide = useGuide();
  const [active, setActive] = useState('');
  useEffect(() => {
    const targets = Array.from(
      document.querySelectorAll<HTMLElement>('.guide-with-toc article [id]')
    ).filter((el) => /^(guide|scn-|scenarios|case-scenarios|calculations|related)/.test(el.id));
    if (targets.length === 0 || typeof IntersectionObserver === 'undefined') return;
    // Jump to a scenario linked by hash once the page content has rendered.
    if (window.location.hash) {
      document.getElementById(decodeURIComponent(window.location.hash.slice(1)))?.scrollIntoView();
    }
    const seen = new Set<string>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) seen.add(entry.target.id);
          else seen.delete(entry.target.id);
        }
        const first = [...targets].reverse().find((el) => seen.has(el.id));
        if (first) setActive(first.id);
      },
      { rootMargin: '0px 0px -65% 0px' }
    );
    targets.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [slug, guide.loaded]);

  const topic = topicForSlug(slug);
  const allowed = topic ? guide.topics.some((item) => item.path === topic.path) : false;

  if (!topic || !allowed) {
    return (
      <div className="guide-stack">
        <Breadcrumb trail={[{ label: 'Topics', href: `${GUIDE_HOME}/topics` }]} />
        <EmptyGuide>
          {guide.loaded
            ? 'This screen guide is not available for your role.'
            : 'Loading the guide…'}{' '}
          <Link href={`${GUIDE_HOME}/topics`}>Back to topics</Link>
        </EmptyGuide>
      </div>
    );
  }

  const detail = TOPIC_DETAILS[topic.path];
  const shot = TOPIC_SCREENSHOTS[topic.path];
  const label = guide.labelFor(topic.path) ?? topic.title;
  const scenarios = scenariosForTopic(topic.path);
  const touching = caseScenariosTouching(topic.path);
  const themes = SCENARIO_THEMES.filter((t) => scenarios.some((item) => item.theme === t));
  const calcLinks = GUIDE_CALCULATIONS.filter((c) => c.paths.includes(topic.path));
  const related = (detail?.related ?? []).filter(guide.canOpen);
  const flat = guide.topics;
  const index = flat.findIndex((item) => item.path === topic.path);
  const prev = flat[index - 1];
  const next = flat[index + 1];

  const themeId = (theme: string) => `theme-${theme.toLowerCase().replace(/[^a-z]+/g, '-')}`;
  const outline = [
    ['guide', 'Guide'],
    scenarios.length > 0 && ['scenarios', 'Worked scenarios'],
    touching.length > 0 && ['case-scenarios', 'Related case scenarios'],
    calcLinks.length > 0 && ['calculations', 'How the numbers are calculated'],
    related.length > 0 && ['related', 'Related screens'],
  ].filter(Boolean) as [string, string][];
  const activeTheme = themes.find((theme) =>
    scenarios.some((item) => item.theme === theme && active === `scn-${item.id}`)
  );

  return (
    <div className="guide-with-toc">
      <article className="guide-stack">
        <Breadcrumb trail={[{ label: 'Topics', href: `${GUIDE_HOME}/topics` }, { label }]} />
        <header className="guide-article-head" id="guide">
          <div>
            <h2>{topic.title}</h2>
            <p>{topic.summary}</p>
          </div>
          <Link className="btn-primary" href={topic.path}>
            Open {label}
          </Link>
        </header>

        {shot && (
          <figure className="guide-shot">
            <a href={shot.src} target="_blank" rel="noreferrer">
              <img src={shot.src} alt={shot.alt} loading="lazy" />
            </a>
            <figcaption>
              Example with sample data. Select to enlarge; your data and actions may differ.
            </figcaption>
          </figure>
        )}

        {detail?.purpose && (
          <GuideSection title="When to use it" id="use">
            <p>{detail.purpose}</p>
          </GuideSection>
        )}
        {detail?.before && (
          <GuideSection title="Before you start" id="before">
            <ul className="guide-bullets">
              {detail.before.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </GuideSection>
        )}
        <GuideSection title="Steps" id="steps">
          <ol className="guide-steps">
            {topic.steps.map((step, index) => {
              const own = shotForStep(step, topic.path);
              const prev = index > 0 ? shotForStep(topic.steps[index - 1], topic.path) : undefined;
              const show = own && (index === 0 || own.src !== prev?.src);
              return (
                <li key={step}>
                  <div className="guide-step-body">
                    <p>{step}</p>
                    {show && <StepFigure shot={own} />}
                  </div>
                </li>
              );
            })}
          </ol>
          {detail?.result && (
            <p className="guide-done">
              <strong>When you are done:</strong> {detail.result}
            </p>
          )}
          {topic.notes?.map((note) => (
            <p className="guide-note" key={note}>
              {note}
            </p>
          ))}
        </GuideSection>
        {detail?.tips && (
          <GuideSection title="Tips" id="tips" tone="tip">
            <ul className="guide-bullets">
              {detail.tips.map((tip) => (
                <li key={tip}>{tip}</li>
              ))}
            </ul>
          </GuideSection>
        )}
        {detail?.troubleshooting && (
          <GuideSection title="If something looks wrong" id="fixes">
            <dl className="guide-fixes">
              {detail.troubleshooting.map((item) => (
                <div key={item.problem}>
                  <dt>{item.problem}</dt>
                  <dd>{item.fix}</dd>
                </div>
              ))}
            </dl>
          </GuideSection>
        )}
        {scenarios.length > 0 && (
          <section className="guide-scenarios" id="scenarios" aria-label="Worked scenarios">
            <h3 className="guide-group-title">
              Worked scenarios <small>{scenarios.length}</small>
            </h3>
            <p className="guide-note">
              Real situations with what happened, what Sales Audit Studio shows, and the steps to
              resolve each. Use “On this page” to jump to one.
            </p>
            {themes.map((theme) => (
              <div key={theme} className="guide-scn-theme-block">
                <h4 className="guide-scn-theme-title" id={themeId(theme)}>
                  {theme}
                </h4>
                {scenarios
                  .filter((item) => item.theme === theme)
                  .map((item) => (
                    <article className="guide-scn-full" id={`scn-${item.id}`} key={item.id}>
                      <ScenarioBody scenario={item} heading="h3" />
                    </article>
                  ))}
              </div>
            ))}
          </section>
        )}
        {touching.length > 0 && (
          <GuideSection title="Related case scenarios" id="case-scenarios">
            <ul className="guide-list">
              {touching.map((item) => (
                <li key={item.id}>
                  <Link href={scenarioHref(item.id)}>{item.title}</Link>
                  <span>{item.case}</span>
                </li>
              ))}
            </ul>
          </GuideSection>
        )}
        {calcLinks.length > 0 && (
          <GuideSection title="How the numbers are calculated" id="calculations" tone="tip">
            <ul className="guide-list">
              {calcLinks.map((c) => (
                <li key={c.id}>
                  <Link href={`${GUIDE_HOME}/calculations#${c.id}`}>{c.title}</Link>
                  <span>{c.formula[c.formula.length - 1]}</span>
                </li>
              ))}
            </ul>
          </GuideSection>
        )}
        {related.length > 0 && (
          <GuideSection title="Related screens" id="related">
            <ul className="guide-chips">
              {related.map((path) => (
                <li key={path}>
                  <Link href={flat.some((t) => t.path === path) ? topicHref(path) : path}>
                    {guide.labelFor(path) ?? path}
                  </Link>
                </li>
              ))}
            </ul>
          </GuideSection>
        )}

        <nav className="guide-pager" aria-label="More screen guides">
          {prev ? (
            <Link href={topicHref(prev.path)}>
              <small>Previous</small>
              {guide.labelFor(prev.path) ?? prev.title}
            </Link>
          ) : (
            <span />
          )}
          {next ? (
            <Link href={topicHref(next.path)} className="next">
              <small>Next</small>
              {guide.labelFor(next.path) ?? next.title}
            </Link>
          ) : (
            <span />
          )}
        </nav>
      </article>
      <aside className="guide-toc" aria-label="On this page">
        <b>On this page</b>
        {outline.map(([id, title]) => (
          <Fragment key={id}>
            <a href={`#${id}`} className={active === id ? 'on' : undefined}>
              {title}
            </a>
            {id === 'scenarios' &&
              themes.map((theme) => (
                <div className="guide-toc-group" key={theme}>
                  <a
                    href={`#${themeId(theme)}`}
                    className={activeTheme === theme ? 'on' : undefined}
                  >
                    {theme}
                    <small>{scenarios.filter((item) => item.theme === theme).length}</small>
                  </a>
                  {activeTheme === theme &&
                    scenarios
                      .filter((item) => item.theme === theme)
                      .map((item) => (
                        <a
                          key={item.id}
                          href={`#scn-${item.id}`}
                          className={`guide-toc-sub${active === `scn-${item.id}` ? ' on' : ''}`}
                        >
                          {item.title}
                        </a>
                      ))}
                </div>
              ))}
          </Fragment>
        ))}
      </aside>
    </div>
  );
}
