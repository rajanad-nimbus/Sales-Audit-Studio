'use client';

import { Fragment, useMemo, useState } from 'react';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { GUIDE_DEFINITION_GROUPS, type HelpDefinition } from '@/lib/help-scenarios';

type Entry = HelpDefinition & { group: string; id: string };
type View = 'category' | 'alphabet';

const slug = (term: string) =>
  'term-' +
  term
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');

export default function Glossary() {
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState<string>('All');
  const [view, setView] = useState<View>('category');

  const entries: Entry[] = useMemo(
    () =>
      GUIDE_DEFINITION_GROUPS.flatMap((g) =>
        g.terms.map((t) => ({ ...t, group: g.title, id: slug(t.term) }))
      ),
    []
  );
  const q = query.trim().toLocaleLowerCase();
  const visible = entries.filter(
    (e) =>
      (group === 'All' || e.group === group) &&
      `${e.term} ${e.meaning} ${e.example ?? ''}`.toLocaleLowerCase().includes(q)
  );

  /** Other glossary terms named in a definition, so readers can follow the thread. */
  const related = (entry: Entry) =>
    entries
      .filter(
        (o) =>
          o.id !== entry.id &&
          o.term.length > 3 &&
          entry.meaning.toLocaleLowerCase().includes(o.term.toLocaleLowerCase())
      )
      .slice(0, 4);

  const highlight = (text: string) => {
    if (!q) return text;
    const i = text.toLocaleLowerCase().indexOf(q);
    if (i < 0) return text;
    return (
      <>
        {text.slice(0, i)}
        <mark>{text.slice(i, i + q.length)}</mark>
        {text.slice(i + q.length)}
      </>
    );
  };

  const card = (entry: Entry) => (
    <article className="guide-term" id={entry.id} key={entry.id}>
      <header>
        <h4>{highlight(entry.term)}</h4>
        {view !== 'category' && <span className="guide-term-group">{entry.group}</span>}
      </header>
      <p>{highlight(entry.meaning)}</p>
      {entry.example && (
        <p className="guide-term-example">
          <b>Example</b> {entry.example}
        </p>
      )}
      {related(entry).length > 0 && (
        <p className="guide-term-related">
          <b>See also</b>{' '}
          {related(entry).map((o, i) => (
            <Fragment key={o.id}>
              {i > 0 && ', '}
              <a
                href={`#${o.id}`}
                onClick={() => {
                  setQuery('');
                  setGroup('All');
                }}
              >
                {o.term}
              </a>
            </Fragment>
          ))}
        </p>
      )}
    </article>
  );

  const letters = Array.from(new Set(visible.map((e) => e.term[0].toUpperCase()))).sort();
  const sorted = [...visible].sort((a, b) => a.term.localeCompare(b.term));

  return (
    <div className="guide-stack">
      <Breadcrumb trail={[{ label: 'Glossary' }]} />
      <div className="guide-head">
        <h2>Glossary</h2>
        <p>
          The terms used across Sales Audit Studio in plain language, with examples.{' '}
          {entries.length} terms in {GUIDE_DEFINITION_GROUPS.length} categories.
        </p>
        <div className="guide-glossary-bar">
          <input
            type="search"
            aria-label="Filter definitions"
            placeholder="Search terms, meanings and examples"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <div className="guide-seg" role="group" aria-label="Glossary view">
            {(
              [
                ['category', 'By category'],
                ['alphabet', 'A–Z'],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={view === key ? 'on' : undefined}
                aria-pressed={view === key}
                onClick={() => setView(key)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="guide-filter" role="group" aria-label="Filter by category">
          {['All', ...GUIDE_DEFINITION_GROUPS.map((g) => g.title)].map((item) => (
            <button
              key={item}
              type="button"
              className={group === item ? 'on' : undefined}
              aria-pressed={group === item}
              onClick={() => setGroup(item)}
            >
              {item}
              <small>
                {item === 'All'
                  ? entries.length
                  : GUIDE_DEFINITION_GROUPS.find((g) => g.title === item)?.terms.length}
              </small>
            </button>
          ))}
        </div>
      </div>

      {visible.length === 0 && <EmptyGuide>No terms match.</EmptyGuide>}

      {view === 'category' &&
        GUIDE_DEFINITION_GROUPS.map((g) => {
          const items = visible.filter((e) => e.group === g.title);
          if (items.length === 0) return null;
          return (
            <section key={g.title} aria-label={g.title}>
              <h3 className="guide-group-title">
                {g.title} <small>{items.length}</small>
              </h3>
              <div className="guide-term-grid">{items.map(card)}</div>
            </section>
          );
        })}

      {view === 'alphabet' && visible.length > 0 && (
        <>
          <nav className="guide-az" aria-label="Jump to letter">
            {letters.map((l) => (
              <a key={l} href={`#letter-${l}`}>
                {l}
              </a>
            ))}
          </nav>
          {letters.map((l) => (
            <section key={l} id={`letter-${l}`} aria-label={`Terms starting with ${l}`}>
              <h3 className="guide-group-title">{l}</h3>
              <div className="guide-term-grid">
                {sorted.filter((e) => e.term[0].toUpperCase() === l).map(card)}
              </div>
            </section>
          ))}
        </>
      )}
    </div>
  );
}
