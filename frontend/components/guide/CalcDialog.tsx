'use client';

import Link from 'next/link';
import { GuideDialog } from '@/components/guide/GuideDialog';
import type { Calculation } from '@/lib/help-calculations';

/** One calculation in a pop-up: the formula, what each part means, worked examples and how to read the result. */
export function CalcDialog({
  calc,
  neighbours,
  places,
  onClose,
  onSelect,
}: {
  calc: Calculation;
  neighbours: { prev?: Calculation; next?: Calculation };
  /** Screens where the figure appears, already limited to those the user can open. */
  places: Array<{ href: string; label: string }>;
  onClose: () => void;
  onSelect: (id: string) => void;
}) {
  return (
    <GuideDialog
      kicker={calc.group}
      title={calc.title}
      subtitle={calc.meaning}
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            disabled={!neighbours.prev}
            onClick={() => neighbours.prev && onSelect(neighbours.prev.id)}
          >
            ← {neighbours.prev?.title ?? 'Previous'}
          </button>
          <button
            type="button"
            disabled={!neighbours.next}
            onClick={() => neighbours.next && onSelect(neighbours.next.id)}
          >
            {neighbours.next?.title ?? 'Next'} →
          </button>
        </>
      }
    >
      <section aria-label="Formula">
        <h4>Formula</h4>
        <div className="guide-formula">
          {calc.formula.map((line) => (
            <code key={line}>{line}</code>
          ))}
        </div>
        <div className="guide-quick">
          <b>With numbers</b>
          <code>{calc.quick}</code>
        </div>
      </section>

      <section aria-label="What each part means">
        <h4>What each part means</h4>
        <dl className="guide-calc-terms">
          {calc.terms.map(([term, meaning]) => (
            <div key={term}>
              <dt>{term}</dt>
              <dd>{meaning}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section aria-label="Worked examples">
        <h4>Worked {calc.examples.length === 1 ? 'example' : 'examples'}</h4>
        {calc.examples.map((example, index) => (
          <article className="guide-example" key={example.title} aria-label={example.title}>
            <h5>
              <span className="guide-example-n">{index + 1}</span>
              {example.title}
              {example.verifiedBy && (
                <span
                  className="guide-verified"
                  title="These figures are asserted by an end-to-end test"
                >
                  Checked by {example.verifiedBy}
                </span>
              )}
            </h5>
            <table>
              <tbody>
                {example.rows.map(([label, value]) => (
                  <tr key={label}>
                    <th scope="row">{label}</th>
                    <td>{value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <ol className="guide-working">
              {example.working.map((line) => (
                <li key={line}>
                  <code>{line}</code>
                </li>
              ))}
            </ol>
            <p className="guide-result">{example.result}</p>
          </article>
        ))}
      </section>

      <section aria-label="How to read it">
        <h4>How to read it</h4>
        <ul className="guide-bullets">
          {calc.reading.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>

      {places.length > 0 && (
        <section aria-label="Where to see it">
          <h4>Where to see it</h4>
          <ul className="guide-chips">
            {places.map((place) => (
              <li key={place.href}>
                <Link href={place.href}>{place.label}</Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </GuideDialog>
  );
}
