'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { api, caseMoney, money } from '@/lib/api';
import { CaseLink } from '@/components/MeProvider';
import { Alert, Badge } from '@/components/ui';
import {
  apiError,
  dayApi,
  dayPath,
  formatRollupKey,
  outcomeVariant,
  readinessVariant,
  storeDayBlockerAction,
} from '@/lib/storeDays';
import type { StoreDayBrief as Brief } from '@/lib/storeDays';
import { auditStatusLabel, plural, tidyPlurals } from '@/lib/humanize';

/**
 * What holds one store day back, shown inline under its row. It loads only when the row opens and
 * only a few items of each kind, so opening many rows on a busy day stays cheap.
 */
export function StoreDayBrief({
  storeId,
  businessDate,
}: {
  storeId: string;
  businessDate: string;
}) {
  const [brief, setBrief] = useState<Brief | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api
      .get<Brief>(`${dayApi({ store_id: storeId, business_date: businessDate })}/brief`)
      .then(({ data }) => current && setBrief(data))
      .catch((e) => current && setError(apiError(e, 'Could not load this store day.')));
    return () => {
      current = false;
    };
  }, [storeId, businessDate]);

  if (error) return <Alert tone="error">{error}</Alert>;
  if (!brief) return <p className="hint">Loading…</p>;

  const { readiness, blockers, variances, cases } = brief;
  const reviewHref = (
    tab: 'analysis' | 'closure' | 'cases' | 'errors' | 'io' | 'missing' | 'totals'
  ) => `${dayPath({ store_id: storeId, business_date: businessDate })}?tab=${tab}`;
  const auditReviewTab = () => {
    if (readiness.audit.open_cases > 0) return 'cases' as const;
    if ((readiness.audit.missing_transactions ?? 0) > 0) return 'missing' as const;
    if (readiness.audit.unexplained_variances > 0) return 'totals' as const;
    if (readiness.audit.state === 'Not totaled' || readiness.audit.state === 'Out of date') {
      return 'totals' as const;
    }
    return readiness.audit.state === 'Clean' ? ('closure' as const) : ('errors' as const);
  };
  const parts = [
    [
      'Sales audit',
      readiness.audit.overall_status ??
        (readiness.audit.state === 'Clean' &&
        readiness.ingest.state === 'Complete'
          ? 'Sales Audit Complete'
          : 'Sales Audit In Progress'),
      'Overall store-day audit lifecycle',
    ],
    [
      'Source reconciliation',
      readiness.ingest.state,
      `${readiness.ingest.detail}. Processor and bank reconciliation follows the operational close. Audited sales totals are exported to Finance once the Store Day is audited and closed.`,
    ],
    ...(readiness.ingest.day_close
      ? [
          [
            'Store-level POS close',
            readiness.ingest.day_close.state,
            readiness.ingest.day_close.markers
              ? `${plural(readiness.ingest.day_close.markers, 'store-level close marker')} received`
              : readiness.ingest.day_close.required
                ? 'The required store-level POS Day Close marker has not been received'
                : readiness.ingest.day_close.events
                  ? 'Register events arrived without the store-level Day Close marker'
                  : 'The POS feed has not supplied register events or the store-level close marker',
          ] as const,
        ]
      : []),
    ['Audit', auditStatusLabel(readiness.audit.audit_status ?? readiness.audit.state), readiness.audit.detail],
    [
      'Export',
      readiness.export.state,
      readiness.export.records
        ? `${plural(readiness.export.records, 'record')}, ${readiness.export.acknowledged} acknowledged`
        : 'Nothing exported',
    ],
  ] as const;

  const linkFor = (label: string) =>
    reviewHref(
      label === 'Source reconciliation' || label === 'Store-level POS close'
        ? 'analysis'
        : label === 'Audit'
          ? auditReviewTab()
          : label === 'Export'
            ? 'io'
            : 'closure'
    );
  const sentence = (text: string) => {
    const t = tidyPlurals(text);
    return t.charAt(0).toUpperCase() + t.slice(1);
  };
  const nothingHeld =
    blockers.length === 0 &&
    brief.registers_with_gaps === 0 &&
    variances.unexplained === 0 &&
    cases.open === 0;

  return (
    <div className="brief">
      <section className="brief-status" aria-label="Lifecycle">
        {parts.map(([label, state, note]) => (
          <div key={label} className="brief-row">
            <span className="brief-label">{label}</span>
            <span className="brief-state">
              <Badge variant={readinessVariant(state)} size="sm">
                {state}
              </Badge>
            </span>
            <span className="brief-note">{note ? sentence(note) : ''}</span>
            <Link className="brief-link" href={linkFor(label)} aria-label={`Review ${label}`}>
              Review
            </Link>
          </div>
        ))}
      </section>

      <section className="brief-attention" aria-label="Needs attention">
        {nothingHeld ? (
          <p className="brief-clear">Nothing is holding this day back.</p>
        ) : (
          <>
            {blockers.length > 0 && (
              <div className="brief-group">
                <h4>Holding it back</h4>
                <ul className="brief-list">
                  {blockers.map((reason, index) => {
                    const action = storeDayBlockerAction(reason);
                    return (
                      <li key={`${reason}-${index}`}>
                        <span>{sentence(reason)}</span>
                        <Link href={reviewHref(action.tab)}>{action.label}</Link>
                      </li>
                    );
                  })}
                  {brief.registers_with_gaps > 0 && (
                    <li>
                      <span>
                        Transaction numbers missing on{' '}
                        {plural(brief.registers_with_gaps, 'register')}
                      </span>
                      <Link href={reviewHref('missing')}>Review missing</Link>
                    </li>
                  )}
                </ul>
              </div>
            )}
            {variances.unexplained > 0 && (
              <div className="brief-group">
                <h4>{plural(variances.unexplained, 'unexplained variance')}</h4>
                <ul className="brief-list">
                  {variances.top_unexplained.map((v) => (
                    <li key={`${v.name}|${v.level}|${v.dimension ?? ''}|${v.rollup_key ?? ''}`}>
                      <span>
                        {v.name}
                        {v.dimension ? ` · ${v.dimension}` : ''}
                        {v.rollup_key ? ` · ${formatRollupKey(v.rollup_key)}` : ''}
                      </span>
                      <span className="brief-amount">{money(v.variance, v.currency)}</span>
                      <Badge variant={outcomeVariant(v.outcome, false)} size="sm">
                        {v.outcome}
                      </Badge>
                    </li>
                  ))}
                </ul>
                <Link className="brief-more" href={reviewHref('totals')}>
                  {variances.unexplained > variances.top_unexplained.length
                    ? `Review all ${variances.unexplained} on the store day`
                    : 'Review totals'}
                </Link>
              </div>
            )}
            {cases.open > 0 && (
              <div className="brief-group">
                <h4>{plural(cases.open, 'open case')}</h4>
                <ul className="brief-list">
                  {cases.top.map((c) => (
                    <li key={c.id}>
                      <span>
                        <CaseLink id={c.id}>{c.case_type}</CaseLink>
                        <small className="brief-ref">{c.case_number}</small>
                      </span>
                      <span className="brief-amount">{caseMoney(c.exposure, c.currency)}</span>
                      <Badge variant="secondary" size="sm">
                        {c.status}
                      </Badge>
                    </li>
                  ))}
                </ul>
                {cases.open > cases.top.length && (
                  <Link className="brief-more" href={reviewHref('cases')}>
                    Review all {cases.open} cases
                  </Link>
                )}
              </div>
            )}
          </>
        )}
      </section>

      <footer className="brief-foot">
        <Link
          className="btn-secondary btn-sm"
          href={dayPath({ store_id: storeId, business_date: businessDate })}
        >
          Open store day
        </Link>
      </footer>
    </div>
  );
}
