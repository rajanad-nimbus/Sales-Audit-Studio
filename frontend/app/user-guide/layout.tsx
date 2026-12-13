'use client';

import './guide.css';
import { useState, type FormEvent } from 'react';
import { Logo } from '@/components/Logo';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useGuide } from '@/components/guide/useGuide';
import { TOTAL_CODES } from '@/lib/help-total-codes';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_DEFINITION_GROUPS } from '@/lib/help-scenarios';
import { GUIDE_HOME, topicHref } from '@/lib/help-routes';

export default function UserGuideLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const guide = useGuide();
  const [query, setQuery] = useState('');
  const definitionCount = GUIDE_DEFINITION_GROUPS.reduce((sum, g) => sum + g.terms.length, 0);

  const on = (href: string, exact = false) =>
    exact ? pathname === href : pathname === href || pathname.startsWith(href + '/');
  const sections = [
    { href: GUIDE_HOME, label: 'Start here', hint: 'How Sales Audit Studio works', exact: true },
    {
      href: `${GUIDE_HOME}/topics`,
      label: 'Topics',
      hint: `${guide.topics.length} topics with scenarios`,
    },
    {
      href: `${GUIDE_HOME}/workflows`,
      label: 'Workflows',
      hint: `${guide.workflows.length} end-to-end procedures`,
    },
    {
      href: `${GUIDE_HOME}/calculations`,
      label: 'Calculations',
      hint: `${GUIDE_CALCULATIONS.length} formulas with examples`,
    },
    {
      href: `${GUIDE_HOME}/total-codes`,
      label: 'Totals reference',
      hint: `${TOTAL_CODES.length} totals and how each is built`,
    },
    {
      href: `${GUIDE_HOME}/glossary`,
      label: 'Glossary',
      hint: `${definitionCount} terms`,
    },
  ];

  const search = (event: FormEvent) => {
    event.preventDefault();
    const q = query.trim();
    router.push(q ? `${GUIDE_HOME}/search?q=${encodeURIComponent(q)}` : GUIDE_HOME);
  };

  return (
    <div className="guide">
      <aside className="guide-side">
        <div className="guide-brand">
          <Link href="/" className="guide-back">
            ← Back to Sales Audit Studio
          </Link>
          <Link href={GUIDE_HOME} className="guide-title" aria-label="Sales Audit Studio Docs">
            <span className="guide-mark">
              <Logo size={28} />
            </span>
            <b>Docs</b>
          </Link>
        </div>
        <form className="guide-search" role="search" onSubmit={search}>
          <label htmlFor="guide-search">Search the guide</label>
          <input
            id="guide-search"
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="e.g. missing tender"
          />
        </form>
        <nav className="guide-nav" aria-label="User guide sections">
          {sections.map((section) => (
            <Link
              key={section.href}
              href={section.href}
              className={`guide-link${on(section.href, section.exact) ? ' on' : ''}`}
              aria-current={on(section.href, section.exact) ? 'page' : undefined}
            >
              <b>{section.label}</b>
              <small>{section.hint}</small>
            </Link>
          ))}
          {on(`${GUIDE_HOME}/topics`) && (
            <div className="guide-subnav" aria-label="Topics">
              {guide.groups.map((group) => (
                <details key={group.title} open={group.topics.some((t) => on(topicHref(t.path)))}>
                  <summary>{group.title}</summary>
                  {group.topics.map((topic) => (
                    <Link
                      key={topic.path}
                      href={topicHref(topic.path)}
                      className={on(topicHref(topic.path)) ? 'on' : undefined}
                      aria-current={on(topicHref(topic.path)) ? 'page' : undefined}
                    >
                      {guide.labelFor(topic.path) ?? topic.title}
                    </Link>
                  ))}
                </details>
              ))}
            </div>
          )}
        </nav>
      </aside>
      <main className="guide-body" id="main-content">
        <div className="guide-page">{children}</div>
      </main>
    </div>
  );
}
