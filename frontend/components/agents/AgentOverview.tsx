'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { api } from '@/lib/api';
import { formatNumber } from '@/lib/preferences';
import { ago, groupOf } from '@/lib/activityUtil';
import { useToast } from '@/components/Feedback';
import {
  Badge,
  Card,
  MetricGrid,
  MetricTile,
  Segmented,
  humanizeKey,
  summarizeValue,
} from '@/components/ui';
import type { AgentCfg, AgentConfig } from './types';

type Kind = 'all' | 'llm' | 'rules';
/** An agent is either LLM-based (it runs on a model) or rules-based (deterministic code, no model). */
const isLlm = (a: AgentCfg) => a.kind.startsWith('LLM');

/** The agents are fixed. What an administrator can switch is the model each language-model agent runs on. */
const MODEL_AGENTS: [string, string, string][] = [
  ['model', 'Investigation agent', 'Tests candidate causes against case evidence.'],
  ['specialist_model', 'Domain specialists', 'Read-only reviewers for one area of the audit.'],
  ['assistant_model', 'Assistant', 'Answers questions about cases, exposure and evidence.'],
  ['narration_model', 'Case narration', 'Writes the optional short note on a case.'],
];

function roleSummary(role: string) {
  if (role.length <= 180) return role;
  const sentenceEnd = role.indexOf('. ');
  return sentenceEnd > 0 ? role.slice(0, sentenceEnd + 1) : `${role.slice(0, 177).trimEnd()}…`;
}

function guardrailLabel(item: string) {
  if (/^(cannot|do not|never)\b/i.test(item)) return item;
  return `Cannot ${item.charAt(0).toLowerCase()}${item.slice(1)}`;
}

export function AgentOverview({
  cfg,
  isAdmin,
  onChanged,
}: {
  cfg: AgentConfig;
  isAdmin: boolean;
  onChanged: () => void;
}) {
  const toast = useToast();
  const [kind, setKind] = useState<Kind>('all');
  const rows = useMemo(
    () => cfg.agents.filter((a) => kind === 'all' || (kind === 'llm') === isLlm(a)),
    [cfg.agents, kind]
  );
  const llmCount = cfg.agents.filter(isLlm).length;
  const storeDayAgent = cfg.agents.find((agent) => agent.actor === 'store-day-agent');
  const duplicateResolution = storeDayAgent?.limits['exact duplicate resolution'];
  const duplicateResolutionCap = storeDayAgent?.limits['daily duplicate resolution cap'];

  const switchModel = async (key: string, label: string, model: string) => {
    try {
      await api.put('/api/agent/settings', { [key]: model });
      toast(`${label} now uses ${model}`, 'success');
      onChanged();
    } catch (e: any) {
      toast(e?.response?.data?.detail ?? 'Could not switch the model', 'error');
    }
  };

  return (
    <div className="ag-stack">
      <MetricGrid>
        <MetricTile
          label="Automated events (24h)"
          value={cfg.agents.reduce((n, a) => n + a.events_24h, 0)}
        />
        <MetricTile label="LLM runs · latest 200" value={cfg.agent_runs.recent} />
        <MetricTile
          label="Failures · latest 200 runs"
          value={cfg.agent_runs.failed}
          detail={
            cfg.agent_runs.recent
              ? `${Math.round((cfg.agent_runs.failed / cfg.agent_runs.recent) * 100)}% of recent runs`
              : undefined
          }
        />
        <MetricTile
          label="Tokens recorded · latest 200 runs"
          value={formatNumber(cfg.agent_runs.input_tokens + cfg.agent_runs.output_tokens)}
        />
        <MetricTile
          label="Exact duplicate auto-resolution"
          value={duplicateResolution === 'On' ? `On · ${duplicateResolutionCap}/day` : 'Off'}
          detail={
            duplicateResolution === 'On'
              ? 'Exact copies only; daily cap applies.'
              : 'Duplicates stay in the human review queue.'
          }
        />
      </MetricGrid>
      <div className="ag-toolbar">
        <Segmented
          value={kind}
          onChange={setKind}
          options={[
            { value: 'all', label: `All agents (${cfg.agents.length})` },
            { value: 'llm', label: `LLM-based (${llmCount})` },
            { value: 'rules', label: `Rules-based (${cfg.agents.length - llmCount})` },
          ]}
        />
      </div>
      {rows.length ? (
        <div className="ag-agent-list" aria-label="Agent roles and boundaries">
          {rows.map((agent) => {
            const limits = Object.entries(agent.limits);
            return (
              <article
                className="ag-agent-card"
                key={agent.actor}
                aria-label={`${agent.name} agent profile`}
              >
                <header className="ag-agent-card-head">
                  <div className="ag-agent-identity">
                    <div className="ag-agent-name-row">
                      <h2>{agent.name}</h2>
                      <Badge variant={isLlm(agent) ? 'info' : 'secondary'}>
                        {isLlm(agent)
                          ? 'LLM-based'
                          : agent.kind === 'Rules + optional narrative'
                            ? 'Rules-based · optional narrative'
                            : 'Rules-based'}
                      </Badge>
                    </div>
                    <p>{roleSummary(agent.role)}</p>
                  </div>
                  <div className="ag-agent-status">
                    <span>
                      <small>{isLlm(agent) ? 'Model' : 'Automation'}</small>
                      <b>
                        {isLlm(agent)
                          ? (agent.model ?? 'Not active')
                          : agent.enabled
                            ? 'On'
                            : 'Off'}
                      </b>
                    </span>
                    <span>
                      <small>Events · 24h</small>
                      <b>{formatNumber(agent.events_24h)}</b>
                    </span>
                    <span>
                      <small>Last active</small>
                      <b>{agent.last_active ? ago(agent.last_active) : 'No recorded activity'}</b>
                    </span>
                    <Link
                      className="ac-link"
                      href={`/audit?tab=agents&agent=${groupOf(agent.actor)}`}
                    >
                      View activity
                    </Link>
                  </div>
                </header>

                <div className="ag-agent-body">
                  <div className="ag-agent-capabilities">
                    <section aria-label={`${agent.name} responsibilities`}>
                      <h3>Responsibilities</h3>
                      <ul>
                        {agent.can.length ? (
                          agent.can.map((item) => <li key={item}>{item}</li>)
                        ) : (
                          <li>No listed actions</li>
                        )}
                      </ul>
                    </section>
                    <section aria-label={`${agent.name} guardrails`}>
                      <h3>Guardrails</h3>
                      <ul>
                        {agent.cannot.length ? (
                          agent.cannot.map((item) => <li key={item}>{guardrailLabel(item)}</li>)
                        ) : (
                          <li>No additional restrictions listed</li>
                        )}
                      </ul>
                    </section>
                  </div>

                  <div className="ag-agent-runtime">
                    <section aria-label={`${agent.name} execution and limits`}>
                      <h3>Execution &amp; limits</h3>
                      <p>
                        {isLlm(agent) ? 'LLM agent' : 'Deterministic rules'}
                        {agent.mode_note ? ` · ${agent.mode_note}` : ''}
                      </p>
                      {limits.length ? (
                        <ul className="ag-limit-list">
                          {limits.map(([key, value]) => (
                            <li
                              key={key}
                              className={
                                summarizeValue(value).length > 60 ? 'ag-limit-long' : undefined
                              }
                            >
                              <span>{humanizeKey(key)}</span>
                              <b>{summarizeValue(value)}</b>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p>No additional run limits.</p>
                      )}
                    </section>
                    <section aria-label={`${agent.name} tools`}>
                      <h3>Tools</h3>
                      {agent.tools.length ? (
                        <ul className="ag-tool-list">
                          {agent.tools.map((tool) => (
                            <li key={tool}>{humanizeKey(tool)}</li>
                          ))}
                        </ul>
                      ) : (
                        <p>
                          {isLlm(agent)
                            ? 'No tools enabled.'
                            : 'No model tools; rules run directly.'}
                        </p>
                      )}
                    </section>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <Card title="No agents in this view">Choose another agent type to view its roles.</Card>
      )}
      <Card title={cfg.llm_key_configured ? 'Model assignments' : 'Model assignments · inactive'}>
        <p className="hint">
          {cfg.llm_key_configured
            ? 'Choose the model used by each model-backed role.'
            : 'Saved model choices activate when a provider is configured.'}
          {!isAdmin && ' Only an administrator can switch models.'}
        </p>
        {MODEL_AGENTS.map(([key, label, about]) => (
          <div key={key} className="ag-model-row">
            <div>
              <b>{label}</b>
              <p className="hint">{about}</p>
            </div>
            <select
              aria-label={`${label} model`}
              disabled={!isAdmin}
              value={cfg.settings[key]}
              onChange={(e) => switchModel(key, label, e.target.value)}
            >
              {[...new Set([cfg.settings[key], ...cfg.options.models])].map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </div>
        ))}
      </Card>
      <p className="hint">{cfg.human_in_loop} Secrets are never shown.</p>
    </div>
  );
}
