'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { TotalDialog } from '@/components/guide/TotalDialog';
import { TOTAL_CODES, type TotalKind } from '@/lib/help-total-codes';

const KINDS: Array<'All' | TotalKind> = ['All', 'Standard', 'Raw', 'Combined'];
const KIND_HELP: Record<TotalKind, string> = {
  Standard: 'Installed with the system: sales, returns, tender and tax totals.',
  Raw: 'Summed straight from transactions that match the listed conditions.',
  Combined: 'Built by adding or subtracting other totals in order.',
};

export default function TotalCodes() {
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<'All' | TotalKind>('All');
  const [side, setSide] = useState<'All' | 'Accountable For' | 'Accounted For'>('All');
  const [openCode, setOpenCode] = useState<string | null>(null);
  const q = query.trim().toLocaleLowerCase();

  const open = useCallback((code: string | null) => {
    setOpenCode(code);
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${code ? `#${code.toLowerCase()}` : ''}`
    );
  }, []);

  // A link such as /user-guide/total-codes#cash_over_short opens that total.
  useEffect(() => {
    const fromHash = () => {
      const code = decodeURIComponent(window.location.hash.slice(1)).toUpperCase();
      if (TOTAL_CODES.some((t) => t.code === code)) setOpenCode(code);
    };
    fromHash();
    window.addEventListener('hashchange', fromHash);
    return () => window.removeEventListener('hashchange', fromHash);
  }, []);

  const visible = useMemo(
    () =>
      TOTAL_CODES.filter(
        (t) =>
          (kind === 'All' || t.kind === kind) &&
          (side === 'All' || t.group === side) &&
          `${t.code} ${t.label} ${t.description} ${(t.operands ?? []).join(' ')} ${t.filters.join(' ')}`
            .toLocaleLowerCase()
            .includes(q)
      ),
    [q, kind, side]
  );

  const selected = TOTAL_CODES.find((t) => t.code === openCode);
  const at = selected ? visible.findIndex((t) => t.code === selected.code) : -1;

  return (
    <div className="guide-stack">
      <Breadcrumb trail={[{ label: 'Totals reference' }]} />
      <div className="guide-head">
        <h2>Totals reference</h2>
        <p>
          Every configured total and exactly how it is calculated. {TOTAL_CODES.length} totals. Use
          it to find out what a total in Totals Review means and what it is made of.
        </p>
        <input
          type="search"
          aria-label="Filter totals"
          placeholder="Search a total, e.g. cash over/short, voucher"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <div className="guide-filter" role="group" aria-label="Filter by kind">
          {KINDS.map((item) => (
            <button
              key={item}
              type="button"
              className={kind === item ? 'on' : undefined}
              aria-pressed={kind === item}
              onClick={() => setKind(item)}
            >
              {item}
            </button>
          ))}
        </div>
        <div className="guide-filter" role="group" aria-label="Filter by Over/Short side">
          {(['All', 'Accountable For', 'Accounted For'] as const).map((item) => (
            <button
              key={item}
              type="button"
              className={side === item ? 'on' : undefined}
              aria-pressed={side === item}
              onClick={() => setSide(item)}
            >
              {item === 'All' ? 'Any Over/Short side' : item}
            </button>
          ))}
        </div>
      </div>

      <section className="guide-card" aria-label="How codes are named">
        <h3>How to read the totals</h3>
        <ul className="guide-bullets">
          <li>
            <b>Declared</b> totals are the amounts the POS reported. <b>Over/short</b> totals show
            the difference for one item. The short code under each name is the one screens show
            beside it.
          </li>
          <li>
            <b>Accountable For</b> totals are what the store should hold, worked out from the
            transactions. <b>Accounted For</b> totals are what the store shows it holds, such as POS
            declarations. Over/Short = Accountable For − Accounted For.
          </li>
          <li>
            <b>Kinds</b>:{' '}
            {KINDS.slice(1)
              .map((k) => `${k}: ${KIND_HELP[k as TotalKind]}`)
              .join(' ')}
          </li>
        </ul>
      </section>

      {visible.length === 0 && <EmptyGuide>No totals match.</EmptyGuide>}
      <p className="guide-note" aria-live="polite">
        Showing {visible.length} of {TOTAL_CODES.length}
      </p>
      <div className="guide-code-list">
        {visible.map((t) => (
          <button
            type="button"
            className="guide-code guide-code-button"
            key={`${t.kind}-${t.code}`}
            onClick={() => open(t.code)}
            aria-haspopup="dialog"
          >
            <span className="guide-code-top">
              <strong>{t.label}</strong>
              <span className="guide-code-kind">{t.kind}</span>
            </span>
            {t.group && (
              <span className="guide-code-side">
                {t.group} ({t.operator === '-' ? '−' : '+'})
              </span>
            )}
            <span className="guide-code-summary">
              {t.operands
                ? `Built from ${t.operands.length} other totals`
                : `Sum of ${t.measure.toLowerCase()}${
                    t.filters.length ? ` · ${t.filters.length} conditions` : ''
                  }`}
            </span>
            <small>
              <code>{t.code}</code>
              <b aria-hidden="true">View calculation →</b>
            </small>
          </button>
        ))}
      </div>
      {selected && (
        <TotalDialog
          total={selected}
          neighbours={{ prev: visible[at - 1], next: visible[at + 1] }}
          onClose={() => open(null)}
          onSelect={open}
        />
      )}
    </div>
  );
}
