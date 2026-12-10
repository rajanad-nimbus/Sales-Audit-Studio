'use client';

import { useState } from 'react';
import { AuditJobsPanel } from '@/components/diagnostics/AuditJobsPanel';
import { DataFeeds } from '@/components/diagnostics/DataFeeds';
import { SystemHealth } from '@/components/diagnostics/SystemHealth';
import { PageHeader, Tabs } from '@/components/ui';

type Tab = 'health' | 'feeds';
const TABS: { id: Tab; label: string }[] = [
  { id: 'health', label: 'Health' },
  { id: 'feeds', label: 'Data feeds' },
];
const isTab = (value: string | null): value is Tab => TABS.some((t) => t.id === value);

export default function SystemStatusPage() {
  const [tab, setTab] = useState<Tab>(() => {
    const requested =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('tab');
    return isTab(requested) ? requested : 'health';
  });

  const change = (value: string) => {
    if (!isTab(value) || value === tab) return;
    window.history.replaceState(null, '', `${window.location.pathname}?tab=${value}`);
    setTab(value);
  };

  return (
    <>
      <main className="page-container" style={{ paddingBottom: 0 }}>
        <PageHeader
          title="System Health"
          subtitle="The database, the daily batch, and whether each data feed is arriving on time."
        />
        <Tabs value={tab} onChange={change} items={TABS} />
      </main>
      {tab === 'health' && (
        <>
          <SystemHealth embedded />
          <AuditJobsPanel />
        </>
      )}
      {tab === 'feeds' && <DataFeeds embedded />}
    </>
  );
}
