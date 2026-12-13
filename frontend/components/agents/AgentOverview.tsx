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
  Modal,
  MetricGrid,
  MetricTile,
  Segmented,
  humanizeKey,
  summarizeValue,
} from '@/components/ui';
import type { AgentCfg, AgentConfig } from './types';

type Kind = 'all' | 'llm' | 'rules';
/** AI-assisted agents use a configured model; rules-based agents use configured checks. */
const isLlm = (a: AgentCfg) => a.kind.startsWith('LLM');

/** The model settings each agent runs on, by actor. Only an Admin can switch them. */
const AGENT_MODELS: Record<string, [string, string][]> = {
  'investigation-agent': [
    ['model', 'Investigation agent'],
    ['specialist_model', 'Domain specialists'],
    ['narration_model', 'Case narration'],
  ],
  'nimbus-assistant': [['assistant_model', 'Assistant']],
};

function roleSummary(role: string) {
  if (role.length <= 180) return role;
  const sentenceEnd = role.indexOf('. ');
  return sentenceEnd > 0 ? role.slice(0, sentenceEnd + 1) : `${role.slice(0, 177).trimEnd()}…`;
}

function guardrailLabel(item: string) {
  if (/^(cannot|do not|never)\b/i.test(item)) return item;
  return `Cannot ${item.charAt(0).toLowerCase()}${item.slice(1)}`;
}

function kindLabel(agent: AgentCfg) {
  if (isLlm(agent)) return 'AI-assisted';
  return agent.kind === 'Rules + optional narrative'
    ? 'Rules with optional AI note'
    : 'Rules-based';
}

/** Whether the agent is running: a model is set for AI agents, automation is on for rule agents. */
const isActive = (a: AgentCfg) => (isLlm(a) ? !!a.model : a.enabled);
const statusText = (a: AgentCfg) =>
  isLlm(a) ? (a.model ?? 'Not active') : a.enabled ? 'On' : 'Off';

/** One quiet row per agent: who it is, whether it runs, how busy it was. The whole row opens the profile. */
function AgentRow({ agent, onOpen }: { agent: AgentCfg; onOpen: () => void }) {
  return (
    <li aria-label={`${agent.name} agent profile`}>
      <button
        type="button"
        className="ag-row"
        aria-label={`Show ${agent.name} details`}
        onClick={onOpen}
      >
        <span className="ag-row-main">
          <span className="ag-row-title">
            <strong>{agent.name}</strong>
            {isLlm(agent) && <Badge variant="info">AI-assisted</Badge>}
          </span>
          <span className="ag-row-role">{roleSummary(agent.role)}</span>
        </span>
        <span className="ag-row-status">
          <span className={`ag-dot${isActive(agent) ? ' is-on' : ''}`} aria-hidden="true" />
          <span>
            <span className="ag-row-label">{isLlm(agent) ? 'Model' : 'Automation'}</span>{' '}
            {statusText(agent)}
          </span>
        </span>
        <span className="ag-row-count">
          <b>{formatNumber(agent.events_24h)}</b>
          <span className="ag-row-label">events in 24h</span>
        </span>
        <svg className="ag-row-chevron" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      </button>
    </li>
  );
}

/** The complete profile of one agent: what it does on the left, how it runs on the right. */
function AgentDetails({
  agent,
  cfg,
  canManage,
  onSwitchModel,
  onClose,
}: {
  agent: AgentCfg;
  cfg: AgentConfig;
  canManage: boolean;
  onSwitchModel: (key: string, label: string, model: string) => void;
  onClose: () => void;
}) {
  const limits = Object.entries(agent.limits);
  const models = AGENT_MODELS[agent.actor] ?? [];
  return (
    <Modal title={agent.name} onClose={onClose} wide>
      <div className="ag-profile">
        <div className="ag-profile-main">
          <div className="ag-profile-intro">
            <Badge variant={isLlm(agent) ? 'info' : 'secondary'}>{kindLabel(agent)}</Badge>
            <p>{agent.role}</p>
          </div>
          <section aria-label={`${agent.name} responsibilities`}>
            <h3>Responsibilities</h3>
            <ul className="ag-profile-list">
              {agent.can.length ? (
                agent.can.map((item) => <li key={item}>{item}</li>)
              ) : (
                <li>No listed actions</li>
              )}
            </ul>
          </section>
          <section aria-label={`${agent.name} guardrails`}>
            <h3>Guardrails</h3>
            <ul className="ag-profile-list is-guardrails">
              {agent.cannot.length ? (
                agent.cannot.map((item) => <li key={item}>{guardrailLabel(item)}</li>)
              ) : (
                <li>No additional restrictions listed</li>
              )}
            </ul>
          </section>
          {(agent.tools.length > 0 || isLlm(agent)) && (
            <section aria-label={`${agent.name} tools`}>
              <h3>Tools</h3>
              {agent.tools.length ? (
                <ul className="ag-profile-list">
                  {agent.tools.map((tool) => (
                    <li key={tool}>{humanizeKey(tool)}</li>
                  ))}
                </ul>
              ) : (
                <p>None</p>
              )}
            </section>
          )}
        </div>
        <aside className="ag-profile-side">
          <dl className="ag-facts">
            {models.length === 0 && (
              <div>
                <dt>{isLlm(agent) ? 'Model' : 'Automation'}</dt>
                <dd>
                  <span className={`ag-dot${isActive(agent) ? ' is-on' : ''}`} aria-hidden="true" />
                  {statusText(agent)}
                </dd>
              </div>
            )}
            <div>
              <dt>Events in 24h</dt>
              <dd>{formatNumber(agent.events_24h)}</dd>
            </div>
            <div>
              <dt>Events in total</dt>
              <dd>{formatNumber(agent.events_total)}</dd>
            </div>
            <div>
              <dt>Last active</dt>
              <dd>{agent.last_active ? ago(agent.last_active) : 'No recorded activity'}</dd>
            </div>
          </dl>
          {models.length > 0 && (
            <section aria-label={`${agent.name} models`}>
              <h3>{models.length > 1 ? 'Models' : 'Model'}</h3>
              <div className="ag-model-pick">
                {models.map(([key, label]) => (
                  <label key={key}>
                    {models.length > 1 && <span>{label}</span>}
                    <select
                      aria-label={`${label} model`}
                      disabled={!canManage}
                      value={cfg.settings[key]}
                      onChange={(e) => onSwitchModel(key, label, e.target.value)}
                    >
                      {[...new Set([cfg.settings[key], ...cfg.options.models])].map((m) => (
                        <option key={m}>{m}</option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              {(!canManage || !cfg.llm_key_configured) && (
                <p className="ag-model-note">
                  {!cfg.llm_key_configured &&
                    'Saved model choices activate when a provider is configured. '}
                  {!canManage && 'Only an Admin can change the model.'}
                </p>
              )}
            </section>
          )}
          <section aria-label={`${agent.name} execution and limits`}>
            <h3>Execution &amp; limits</h3>
            <p>
              {isLlm(agent) ? 'AI-assisted review' : 'Configured audit checks'}
              {agent.mode_note ? `. ${agent.mode_note}` : ''}
            </p>
            {limits.length ? (
              <dl className="ag-limits">
                {limits.map(([key, value]) => (
                  <div key={key}>
                    <dt>{humanizeKey(key)}</dt>
                    <dd>{summarizeValue(value)}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
          </section>
          <Link className="ac-link" href={`/audit?tab=agents&agent=${groupOf(agent.actor)}`}>
            View activity
          </Link>
        </aside>
      </div>
    </Modal>
  );
}

export function AgentOverview({
  cfg,
  canManage,
  onChanged,
  onShowObservability,
}: {
  cfg: AgentConfig;
  canManage: boolean;
  onChanged: () => void;
  onShowObservability: () => void;
}) {
  const toast = useToast();
  const [kind, setKind] = useState<Kind>('all');
  const [openActor, setOpenActor] = useState<string | null>(null);
  const rows = useMemo(
    () => cfg.agents.filter((a) => kind === 'all' || (kind === 'llm') === isLlm(a)),
    [cfg.agents, kind]
  );
  const openAgent = cfg.agents.find((a) => a.actor === openActor);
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
        <MetricTile label="AI-assisted runs · latest 200" value={cfg.agent_runs.recent} />
        <MetricTile
          label="Failures · latest 200 runs"
          value={cfg.agent_runs.failed}
          onClick={cfg.agent_runs.failed > 0 ? onShowObservability : undefined}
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
            { value: 'llm', label: `AI-assisted (${llmCount})` },
            { value: 'rules', label: `Rules-only (${cfg.agents.length - llmCount})` },
          ]}
        />
      </div>
      {rows.length ? (
        <ul className="ag-list" aria-label="Agents">
          {rows.map((agent) => (
            <AgentRow key={agent.actor} agent={agent} onOpen={() => setOpenActor(agent.actor)} />
          ))}
        </ul>
      ) : (
        <Card title="No agents in this view">Choose another agent type to view its roles.</Card>
      )}
      {openAgent && (
        <AgentDetails
          agent={openAgent}
          cfg={cfg}
          canManage={canManage}
          onSwitchModel={switchModel}
          onClose={() => setOpenActor(null)}
        />
      )}
      <p className="hint">{cfg.human_in_loop} Secrets are never shown.</p>
    </div>
  );
}
