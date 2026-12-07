'use client';

import { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { MiscTotalsView } from '@/components/totals/MiscTotals';
import { TotalHistoryView } from '@/components/totals/TotalHistory';
import { PageHeader, Tabs } from '@/components/ui';

type Tab = 'misc' | 'trail';
const TABS: { id: Tab; label: string }[] = [
  { id: 'misc', label: 'Miscellaneous totals' },
  { id: 'trail', label: 'Total audit trail' },
];
const isTab = (value: string | null): value is Tab => TABS.some((t) => t.id === value);
// Both tabs filter by the same store, dates and total level, so those follow you between tabs.
const CARRIED = ['store_id', 'date_from', 'date_to', 'level', 'dimension'];

function TotalsReviewContent() {
  const searchParams = useSearchParams();
  const requestedTab = searchParams.get('tab');
  const currentParams =
    typeof window === 'undefined'
      ? new URLSearchParams(searchParams.toString())
      : new URLSearchParams(window.location.search);
  const storeDayParams = new URLSearchParams();
  for (const key of ['store_id', 'date_from', 'date_to']) {
    const value = currentParams.get(key);
    if (value) storeDayParams.set(key, value);
  }
  storeDayParams.set('tab', 'days');
  const [tab, setTab] = useState<Tab>(() => {
    const requested =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('tab');
    return isTab(requested) ? requested : 'misc';
  });

  useEffect(() => {
    if (isTab(requestedTab)) setTab(requestedTab);
  }, [requestedTab]);

  const change = (value: string) => {
    if (!isTab(value) || value === tab) return;
    const current = new URLSearchParams(window.location.search);
    const next = new URLSearchParams({ tab: value });
    for (const key of CARRIED) {
      const carried = current.get(key);
      if (carried) next.set(key, carried);
    }
    window.history.replaceState(null, '', `${window.location.pathname}?${next.toString()}`);
    setTab(value);
  };

  return (
    <>
      <main className="page-container" style={{ paddingBottom: 0 }}>
        <PageHeader
          title="Totals Review"
          actions={
            <Link href={`/store-days?${storeDayParams.toString()}`} className="btn-secondary">
              Store Day totals
            </Link>
          }
        />
        <Tabs value={tab} onChange={change} items={TABS} />
      </main>
      {tab === 'misc' && <MiscTotalsView embedded />}
      {tab === 'trail' && <TotalHistoryView embedded />}
    </>
  );
}

export default function TotalsReviewPage() {
  return (
    <Suspense fallback={<main className="page-container" aria-busy="true" />}>
      <TotalsReviewContent />
    </Suspense>
  );
}
