'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useGuide } from '@/components/guide/useGuide';
import { Breadcrumb, EmptyGuide } from '@/components/guide/Parts';
import { topicHref } from '@/lib/help-routes';

export default function ScreenGuides() {
  const guide = useGuide();
  const [query, setQuery] = useState('');
  const q = query.trim().toLocaleLowerCase();
  const groups = guide.groups
    .map((group) => ({
      ...group,
      topics: group.topics.filter((topic) =>
        `${topic.title} ${topic.summary} ${guide.labelFor(topic.path) ?? ''}`
          .toLocaleLowerCase()
          .includes(q)
      ),
    }))
    .filter((group) => group.topics.length > 0);

  const count = (path: string) =>
    guide.scenarios.filter((item) => item.paths.includes(path)).length;

  return (
    <div className="guide-stack">
      <Breadcrumb trail={[{ label: 'Topics' }]} />
      <div className="guide-head">
        <h2>Topics</h2>
        <p>
          One page per screen: what it is for, how to use it with screenshots, what to do when
          something looks wrong, and worked scenarios. You see the topics your role can open.
        </p>
        <input
          type="search"
          aria-label="Filter topics"
          placeholder="Filter topics"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </div>
      {groups.length === 0 && (
        <EmptyGuide>
          {guide.loaded ? 'No topics match.' : 'Loading the guides for your role…'}
        </EmptyGuide>
      )}
      {groups.map((group) => (
        <section key={group.title} aria-label={group.title}>
          <h3 className="guide-group-title">{group.title}</h3>
          <ul className="gl-rows">
            {group.topics.map((topic) => {
              const n = count(topic.path);
              return (
                <li key={topic.path}>
                  <Link href={topicHref(topic.path)}>
                    <span className="gl-rows-text">
                      <b>{guide.labelFor(topic.path) ?? topic.title}</b>
                      <span>{topic.summary}</span>
                    </span>
                    {n > 0 && (
                      <small className="gl-rows-meta">
                        {n} {n === 1 ? 'scenario' : 'scenarios'}
                      </small>
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
