'use client';

import { useState } from 'react';
import { ItemSummaryView } from '@/components/summaries/ItemSummary';
import { RegisterSummaryView } from '@/components/summaries/RegisterSummary';
import { TenderSummaryView } from '@/components/summaries/TenderSummary';
import { PageHeader, Tabs } from '@/components/ui';

type Tab = 'item' | 'tender' | 'cashier';
const TABS: { id: Tab; label: string }[] = [
  { id: 'item', label: 'Products' },
  { id: 'tender', label: 'Tenders' },
  { id: 'cashier', label: 'Cashiers & registers' },
];

const isTab = (value: string | null): value is Tab => TABS.some((t) => t.id === value);

/**
 * Carry the store and date range across tabs. Items and Tenders use a date range; Cashiers & registers
 * uses one business date, so a range collapses to its first day and a single day expands to a range.
 */
function carryFilters(from: Tab, to: Tab, current: URLSearchParams): string {
  const next = new URLSearchParams({ tab: to });
  const store = current.get('store_id');
  if (store) next.set('store_id', store);
  const start = current.get(from === 'cashier' ? 'business_date' : 'date_from');
  const end = current.get(from === 'cashier' ? 'business_date' : 'date_to') ?? start;
  if (to === 'cashier') {
    if (start) next.set('business_date', start);
  } else {
    if (start) next.set('date_from', start);
    if (end) next.set('date_to', end);
  }
  return next.toString();
}

export default function SummariesPage() {
  const [tab, setTab] = useState<Tab>(() => {
    const requested =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('tab');
    return isTab(requested) ? requested : 'item';
  });

  const change = (value: string) => {
    if (!isTab(value) || value === tab) return;
    const query = carryFilters(tab, value, new URLSearchParams(window.location.search));
    window.history.replaceState(null, '', `${window.location.pathname}?${query}`);
    setTab(value);
  };

  return (
    <>
      <main className="page-container" style={{ paddingBottom: 0 }}>
        <PageHeader
          title="Summaries"
          subtitle="Roll store-day activity up by product, tender, or cashier and register. The store and dates carry across tabs."
        />
        <Tabs value={tab} onChange={change} items={TABS} />
      </main>
      {tab === 'item' && <ItemSummaryView embedded />}
      {tab === 'tender' && <TenderSummaryView embedded />}
      {tab === 'cashier' && <RegisterSummaryView embedded />}
    </>
  );
}
