'use client';

import { statusLabel } from '@/lib/humanize';
import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { useDataChanged } from '@/lib/sync';
import { Alert } from '@/components/ui';

export type AgentMode =
  | { state: 'llm'; automatic: boolean }
  | { state: 'off' }
  | { state: 'no_key' }
  | { state: 'unknown' };

export function agentModeFromConfig(data: unknown): AgentMode {
  if (!data || typeof data !== 'object') return { state: 'unknown' };
  const config = data as {
    llm_key_configured?: unknown;
    settings?: { investigator_enabled?: unknown; auto_investigate?: unknown } | null;
  };
  if (
    typeof config.llm_key_configured !== 'boolean' ||
    !config.settings ||
    typeof config.settings.investigator_enabled !== 'boolean'
  ) {
    return { state: 'unknown' };
  }
  if (!config.llm_key_configured) return { state: 'no_key' };
  if (!config.settings.investigator_enabled) return { state: 'off' };
  return { state: 'llm', automatic: config.settings.auto_investigate === true };
}

/** Reads the configured investigation mode from the same access-controlled settings as the Agents screen. */
export function useAgentMode(): AgentMode {
  const [mode, setMode] = useState<AgentMode>({ state: 'unknown' });
  const load = () => {
    api
      .get('/api/agent/config')
      .then(({ data }) => {
        setMode(agentModeFromConfig(data));
      })
      .catch(() => setMode({ state: 'unknown' }));
  };
  useEffect(load, []);
  useDataChanged(load);
  return mode;
}

/** Honest status line that distinguishes AI-assisted investigation from rules-only review. */
export function AgentModeNotice({ mode, compact = false }: { mode: AgentMode; compact?: boolean }) {
  if (mode.state === 'unknown') {
    const message =
      'Agent mode could not be verified. Confirm its status before relying on an automated investigation.';
    return compact ? (
      <span className="badge badge-sm badge-warning" title={message}>
        Mode unavailable
      </span>
    ) : (
      <Alert tone="warning">{message}</Alert>
    );
  }
  if (mode.state === 'llm') {
    const schedule = mode.automatic ? 'automatic after batch' : 'run on request';
    return (
      <span
        className="badge badge-sm badge-info"
        title={`AI-assisted investigations are configured to ${schedule}. Audit rules remain active; human approvals are still required.`}
      >
        AI review · {mode.automatic ? 'automatic' : 'on request'}
      </span>
    );
  }
  const text =
    mode.state === 'off'
      ? 'AI-assisted investigations are off. Audit, validation and reconciliation checks remain active.'
      : 'AI-assisted investigations are unavailable: IT Admin must configure the provider in deployment settings. Rule-based evidence checks remain active.';
  if (compact)
    return (
      <span className="badge badge-sm badge-warning" title={text}>
        {statusLabel(String(mode.state === 'off' ? 'AI review off' : 'Rules-only review'))}
      </span>
    );
  return <Alert tone="warning">{text}</Alert>;
}
