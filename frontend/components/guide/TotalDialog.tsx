'use client';

import { GuideDialog } from '@/components/guide/GuideDialog';
import type { TotalCode } from '@/lib/help-total-codes';

const SAMPLE = [20, 35, 15, 10, 5, 25, 40, 30, 12, 8];
const money = (value: number) =>
  `${value < 0 ? '−' : ''}${Math.abs(value).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;

/** Sample amounts for a combined total, so the signs and order can be followed with numbers. */
function combinedExample(operands: string[]) {
  const rows = operands.slice(0, 6).map((operand, index) => {
    const sign = operand.startsWith('-') ? -1 : 1;
    const name = operand.replace(/^[+-]\s/, '');
    const value = SAMPLE[index % SAMPLE.length];
    return { name, sign, value };
  });
  const result = rows.reduce((sum, row) => sum + row.sign * row.value, 0);
  const working = rows
    .map((row, index) =>
      index === 0 && row.sign > 0
        ? money(row.value)
        : `${row.sign > 0 ? '+' : '−'} ${money(row.value)}`
    )
    .join(' ');
  return { rows, result, working, more: operands.length - rows.length };
}

/** One configured total in a pop-up: what it is, how it is built and a worked illustration. */
export function TotalDialog({
  total,
  neighbours,
  onClose,
  onSelect,
}: {
  total: TotalCode;
  neighbours: { prev?: TotalCode; next?: TotalCode };
  onClose: () => void;
  onSelect: (code: string) => void;
}) {
  const combined = total.operands ? combinedExample(total.operands) : null;
  return (
    <GuideDialog
      kicker={`${total.kind} total`}
      title={total.label}
      subtitle={total.description}
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            disabled={!neighbours.prev}
            onClick={() => neighbours.prev && onSelect(neighbours.prev.code)}
          >
            ← {neighbours.prev?.label ?? 'Previous'}
          </button>
          <button
            type="button"
            disabled={!neighbours.next}
            onClick={() => neighbours.next && onSelect(neighbours.next.code)}
          >
            {neighbours.next?.label ?? 'Next'} →
          </button>
        </>
      }
    >
      <section aria-label="At a glance">
        <h4>At a glance</h4>
        <dl className="guide-calc-terms">
          <div>
            <dt>Short code</dt>
            <dd>
              <code>{total.code}</code>
            </dd>
          </div>
          <div>
            <dt>Kind</dt>
            <dd>{total.kind}</dd>
          </div>
          <div>
            <dt>Measure</dt>
            <dd>{total.measure}</dd>
          </div>
          <div>
            <dt>Over/Short side</dt>
            <dd>
              {total.group
                ? `${total.group}, ${total.operator === '-' ? 'subtracted from' : 'added to'} its side`
                : 'Not part of Over/Short'}
            </dd>
          </div>
        </dl>
      </section>

      <section aria-label="How it is calculated">
        <h4>How it is calculated</h4>
        {total.operands && combined ? (
          <>
            <div className="guide-formula">
              <code>
                {total.label} ={' '}
                {total.operands
                  .slice(0, 6)
                  .map((operand, index) =>
                    operand.startsWith('-')
                      ? `− ${operand.replace(/^[+-]\s/, '')}`
                      : `${index === 0 ? '' : '+ '}${operand.replace(/^[+-]\s/, '')}`
                  )
                  .join(' ')}
                {combined.more > 0 ? ` … and ${combined.more} more` : ''}
              </code>
            </div>
            <div className="guide-quick">
              <b>With sample numbers</b>
              <code>
                {combined.working} = {money(combined.result)}
              </code>
            </div>
            <article className="guide-example" aria-label="Sample amounts">
              <h5>Sample amounts, to follow the signs</h5>
              <table>
                <tbody>
                  {combined.rows.map((row, index) => (
                    <tr key={row.name + index}>
                      <th scope="row">
                        {row.sign > 0 ? 'Add' : 'Subtract'} {row.name}
                      </th>
                      <td>{money(row.value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="guide-result">
                Result with these sample amounts = {money(combined.result)}
              </p>
            </article>
          </>
        ) : (
          <>
            <div className="guide-formula">
              <code>
                {total.label} = sum of {total.measure.toLowerCase()} for every counted transaction
                that matches the conditions below
              </code>
            </div>
            {total.filters.length > 0 && (
              <ul className="guide-bullets" aria-label="Conditions">
                {total.filters.map((filter) => (
                  <li key={filter}>{filter}</li>
                ))}
              </ul>
            )}
            <div className="guide-quick">
              <b>With sample numbers</b>
              <code>20.00 + 35.00 + 15.00 = 70.00</code>
            </div>
            <p className="guide-note">
              Three matching transactions of 20.00, 35.00 and 15.00 give 70.00. Returns and refunds
              are negative, so they reduce the total. The amounts are only an illustration.
            </p>
          </>
        )}
      </section>

      {total.group && (
        <section aria-label="In Over/Short">
          <h4>How it feeds Over/Short</h4>
          <p>
            Over/Short = Accountable For − Accounted For. This total is on the <b>{total.group}</b>{' '}
            side and is {total.operator === '-' ? 'subtracted from' : 'added to'} it.
          </p>
        </section>
      )}
    </GuideDialog>
  );
}
