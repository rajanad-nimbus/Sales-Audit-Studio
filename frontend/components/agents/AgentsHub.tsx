'use client';

import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { SkeletonRows } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import { AgentModeNotice, agentModeFromConfig } from '@/components/AgentMode';
import { Alert, Button, PageHeader, Tabs } from '@/components/ui';
import { AgentOverview } from './AgentOverview';
import { AgentSettingsPanel } from './AgentSettingsPanel';
import { EvaluationPanel } from './EvaluationPanel';
import { ObservabilityPanel } from './ObservabilityPanel';
import { PromptsPanel } from './PromptsPanel';
import type { AgentConfig } from './types';

const TABS = [
  { id: 'agents', label: 'Agents' },
  { id: 'observability', label: 'Observability' },
  { id: 'evaluation', label: 'Evaluation' },
  { id: 'settings', label: 'Settings' },
  { id: 'prompts', label: 'Prompts' },
];

/** Where agents are managed end to end: what they are, how they are configured, and what they are told. */
export function AgentsHub() {
  const { me } = useMe();
  const canManage = (me?.role === 'it' || me?.role === 'admin') && !me?.impersonating;
  const canChangeModel = me?.role === 'admin' && !me?.impersonating;
  const [tab, setTab] = useState('agents');
  const [cfg, setCfg] = useState<AgentConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mode = cfg ? agentModeFromConfig(cfg) : { state: 'unknown' as const };

  const load = useCallback(async () => {
    try {
      const data = (await api.get('/api/agent/config')).data as Partial<AgentConfig> | null;
      if (
        !data ||
        !data.settings ||
        !data.agent_runs ||
        !Array.isArray(data.agents) ||
        !Array.isArray(data.settings_history) ||
        !Array.isArray(data.options?.models) ||
        !Array.isArray(data.options?.tools)
      ) {
        throw new Error('Agent configuration response is incomplete.');
      }
      setCfg(data as AgentConfig);
      setError(null);
    } catch {
      setError('Could not load the agent configuration.');
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (window.location.hash === '#observability') setTab('observability');
  }, []);

  return (
    <>
      <PageHeader title="Agents" />
      <AgentModeNotice mode={mode} />
      <Tabs items={TABS} value={tab} onChange={setTab} />
      {tab === 'prompts' ? (
        <PromptsPanel canManage={canManage} mode={mode} />
      ) : tab === 'observability' ? (
        <ObservabilityPanel />
      ) : tab === 'evaluation' ? (
        <EvaluationPanel mode={mode} />
      ) : error ? (
        <Alert
          tone="error"
          action={
            <Button size="sm" className="alert-close" onClick={load}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      ) : !cfg ? (
        <SkeletonRows rows={6} label="Loading agent configuration" />
      ) : tab === 'settings' ? (
        <AgentSettingsPanel cfg={cfg} canManage={canManage} onSaved={load} />
      ) : (
        <AgentOverview
          cfg={cfg}
          canManage={canChangeModel}
          onChanged={load}
          onShowObservability={() => setTab('observability')}
        />
      )}
    </>
  );
}
