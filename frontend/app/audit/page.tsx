'use client';

import { useState } from 'react';
import { AgentActivityView } from '@/components/audit/AgentActivity';
import { AuditEventsView } from '@/components/audit/AuditEvents';
import { AuditActivity } from '@/components/diagnostics/AuditActivity';
import { AuditIntegrity } from '@/components/diagnostics/AuditIntegrity';
import { PageHeader, Tabs } from '@/components/ui';

type Tab = 'events' | 'agents' | 'summary' | 'integrity';
const TABS: { id: Tab; label: string }[] = [
  { id: 'events', label: 'Events' },
  { id: 'agents', label: 'Agent activity' },
  { id: 'summary', label: 'Summary' },
  { id: 'integrity', label: 'Integrity' },
];
const isTab = (value: string | null): value is Tab => TABS.some((t) => t.id === value);

/** The audit trail in four views: every event, what agents and connectors did, who did what, and whether the chain is intact. */
export default function AuditPage() {
  const [tab, setTab] = useState<Tab>(() => {
    const requested =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('tab');
    return isTab(requested) ? requested : 'events';
  });

  const change = (value: string) => {
    if (!isTab(value) || value === tab) return;
    const params = new URLSearchParams(window.location.search);
    params.set('tab', value);
    window.history.replaceState(null, '', `${window.location.pathname}?${params.toString()}`);
    setTab(value);
  };

  return (
    <>
      <main className="page-container" style={{ paddingBottom: 0 }}>
        <PageHeader title="Audit & Activity" />
        <Tabs value={tab} onChange={change} items={TABS} />
      </main>
      {tab === 'events' && <AuditEventsView embedded />}
      {tab === 'agents' && <AgentActivityView embedded />}
      {tab === 'summary' && <AuditActivity embedded />}
      {tab === 'integrity' && <AuditIntegrity embedded />}
    </>
  );
}
