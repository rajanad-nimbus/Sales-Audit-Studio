'use client';

import { Fragment, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { CalcDialog } from '@/components/guide/CalcDialog';
import { useGuide } from '@/components/guide/useGuide';
import { CALC_GROUPS, GUIDE_CALCULATIONS, SIGN_RULES } from '@/lib/help-calculations';
import { GUIDE_TOPICS, topicHref } from '@/lib/help-routes';

/** The line that states the formula: the last equation, or the first line. */
const headline = (formula: string[]) =>
  [...formula].reverse().find((line) => line.includes(' = ')) ?? formula[0];

const groupId = (group: string) => `group-${group.toLowerCase().replace(/[^a-z]+/g, '-')}`;

export default function Calculations() {
  const guide = useGuide();
  const [query, setQuery] = useState('');
  const [openId, setOpenId] = useState<string | null>(null);
  const [active, setActive] = useState('');
  const q = query.trim().toLocaleLowerCase();

  const visible = GUIDE_CALCULATIONS.filter((calc) =>
    JSON.stringify([calc.title, calc.meaning, calc.formula, calc.terms, calc.reading])
      .toLocaleLowerCase()
      .includes(q)
  );

  const open = useCallback((id: string | null) => {
    setOpenId(id);
    const url = `${window.location.pathname}${id ? `#${id}` : ''}`;
    window.history.replaceState(null, '', url);
  }, []);

  // A link such as /user-guide/calculations#cash-expected opens that calculation.
  useEffect(() => {
    const fromHash = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      if (GUIDE_CALCULATIONS.some((calc) => calc.id === id)) setOpenId(id);
    };
    fromHash();
    window.addEventListener('hashchange', fromHash);
    return () => window.removeEventListener('hashchange', fromHash);
  }, []);

  useEffect(() => {
    const targets = Array.from(document.querySelectorAll<HTMLElement>('[data-toc]'));
    if (targets.length === 0 || typeof IntersectionObserver === 'undefined') return;
    const seen = new Set<string>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) seen.add(entry.target.id);
          else seen.delete(entry.target.id);
        }
        const current = [...targets].reverse().find((el) => seen.has(el.id));
        if (current) setActive(current.id);
      },
      { rootMargin: '0px 0px -65% 0px' }
    );
    targets.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [guide.loaded, query]);

  const selected = GUIDE_CALCULATIONS.find((calc) => calc.id === openId);
  const siblings = selected ? GUIDE_CALCULATIONS.filter((c) => c.group === selected.group) : [];
  const at = selected ? siblings.findIndex((c) => c.id === selected.id) : -1;
  const places = selected
    ? selected.paths.filter(guide.canOpen).map((path) => ({
        href: GUIDE_TOPICS.some((t) => t.path === path) ? topicHref(path) : path,
        label: guide.labelFor(path) ?? path,
      }))
    : [];

  return (
    <div className="guide-with-toc">
      <div className="guide-stack">
        <Breadcrumb trail={[{ label: 'Calculations' }]} />
        <div className="guide-head">
          <h2>Totals and calculations</h2>
          <p>
            How each total is worked out. Select a calculation to see the formula, what every part
            means, and worked examples with figures you can check against the screen.{' '}
            {GUIDE_CALCULATIONS.length} calculations. To look up a single total, use the{' '}
            <Link href="/user-guide/total-codes">Totals reference</Link>.
          </p>
          <input
            type="search"
            aria-label="Filter calculations"
            placeholder="Search a total, e.g. cash, tax, over/short"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>

        <section className="guide-card guide-tip" aria-label="Sign rules" id="signs" data-toc>
          <h3>Read this first: how signs work</h3>
          <ul className="guide-bullets">
            {SIGN_RULES.map((rule) => (
              <li key={rule}>{rule}</li>
            ))}
          </ul>
        </section>

        {visible.length === 0 && <EmptyGuide>No calculations match.</EmptyGuide>}

        {CALC_GROUPS.map((group) => {
          const items = visible.filter((calc) => calc.group === group);
          if (items.length === 0) return null;
          return (
            <section key={group} aria-label={group} id={groupId(group)} data-toc>
              <h3 className="guide-group-title">
                {group} <small>{items.length}</small>
              </h3>
              <div className="guide-calc-grid">
                {items.map((calc) => (
                  <button
                    type="button"
                    className="guide-calc-card"
                    key={calc.id}
                    onClick={() => open(calc.id)}
                    aria-haspopup="dialog"
                  >
                    <strong>{calc.title}</strong>
                    <span>{calc.meaning}</span>
                    <code>{headline(calc.formula)}</code>
                    <code className="guide-calc-numbers">{calc.quick}</code>
                    <small>
                      {calc.examples.length} worked{' '}
                      {calc.examples.length === 1 ? 'example' : 'examples'}
                      <b aria-hidden="true">View calculation →</b>
                    </small>
                  </button>
                ))}
              </div>
            </section>
          );
        })}
      </div>

      <aside className="guide-toc" aria-label="On this page">
        <b>On this page</b>
        <a href="#signs" className={active === 'signs' ? 'on' : undefined}>
          How signs work
        </a>
        {CALC_GROUPS.map((group) => {
          const items = visible.filter((calc) => calc.group === group);
          if (items.length === 0) return null;
          const current = active === groupId(group);
          return (
            <Fragment key={group}>
              <div className="guide-toc-group">
                <a href={`#${groupId(group)}`} className={current ? 'on' : undefined}>
                  {group}
                  <small>{items.length}</small>
                </a>
                {current &&
                  items.map((calc) => (
                    <button
                      type="button"
                      key={calc.id}
                      className="guide-toc-sub guide-toc-button"
                      onClick={() => open(calc.id)}
                    >
                      {calc.title}
                    </button>
                  ))}
              </div>
            </Fragment>
          );
        })}
      </aside>

      {selected && (
        <CalcDialog
          calc={selected}
          neighbours={{ prev: siblings[at - 1], next: siblings[at + 1] }}
          places={places}
          onClose={() => open(null)}
          onSelect={open}
        />
      )}
    </div>
  );
}
