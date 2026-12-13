'use client';

import { GuideSection, StepFigure } from '@/components/guide/Parts';
import type { HelpScenario } from '@/lib/help-scenarios';
import { SCENARIO_NOTES } from '@/lib/help-scenario-notes';
import { shotForStep } from '@/lib/help-steps';

/** One scenario in full: what happened, what is shown, why it matters, the steps and the finish. */
export function ScenarioBody({
  scenario,
  heading: Heading = 'h2',
}: {
  scenario: HelpScenario;
  heading?: 'h2' | 'h3';
}) {
  const note = SCENARIO_NOTES[scenario.id];
  return (
    <>
      <header className="guide-article-head">
        <div>
          <span className="guide-kicker">{scenario.theme}</span>
          <Heading>{scenario.title}</Heading>
        </div>
        {scenario.case && <span className="guide-case">{scenario.case}</span>}
      </header>
      <div className="guide-pair">
        <GuideSection title="What happened">
          <p>{scenario.situation}</p>
        </GuideSection>
        <GuideSection title="What Sales Audit Studio shows">
          <p>{scenario.outcome}</p>
        </GuideSection>
      </div>
      {note && (
        <GuideSection title="Why this matters" tone="tip">
          <p>{note.why}</p>
        </GuideSection>
      )}
      <GuideSection title="What you do">
        <ol className="guide-steps">
          {scenario.actions.map((action, index) => {
            const shot = shotForStep(
              action,
              scenario.paths[Math.min(index, scenario.paths.length - 1)]
            );
            return (
              <li key={action}>
                <div className="guide-step-body">
                  <p>{action}</p>
                  {shot && <StepFigure shot={shot} />}
                </div>
              </li>
            );
          })}
        </ol>
      </GuideSection>
      {note && (
        <GuideSection title="How you know it is resolved">
          <p>{note.resolved}</p>
        </GuideSection>
      )}
    </>
  );
}
