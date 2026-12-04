'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { ago } from '@/lib/activityUtil';
import { useToast } from '@/components/Feedback';
import { Button, Card, humanizeKey, summarizeValue } from '@/components/ui';
import type { AgentConfig, AgentSettings } from './types';

type Kind = 'bool' | 'int' | 'number' | 'text';
interface FieldSpec {
  key: string;
  label: string;
  kind: Kind;
  step?: number;
  hint?: string;
}
interface Group {
  id: string;
  title: string;
  description: string;
  fields: FieldSpec[];
  /** Show the tool list, which only the investigation agent has. */
  models?: boolean;
}

const GROUPS: Group[] = [
  {
    id: 'investigation',
    title: 'Investigation agent',
    description: 'The agent that tests candidate causes against case evidence.',
    models: true,
    fields: [
      { key: 'investigator_enabled', label: 'Use the LLM Investigation Agent', kind: 'bool' },
      { key: 'auto_investigate', label: 'Investigate new cases after each batch', kind: 'bool' },
      { key: 'investigator_max_turns', label: 'Most reasoning turns per case', kind: 'int' },
      { key: 'investigator_max_output_tokens', label: 'Most output tokens per turn', kind: 'int' },
      { key: 'investigator_timeout_s', label: 'Time limit per case (seconds)', kind: 'int' },
      {
        key: 'investigator_max_cost_usd',
        label: 'Spend limit per case (USD)',
        kind: 'number',
        step: 0.05,
      },
    ],
  },
  {
    id: 'specialists',
    title: 'Domain specialists',
    description: 'Read-only reviewers the investigation agent hands parts of a case to.',
    fields: [
      { key: 'specialist_max_per_case', label: 'Most specialists on one case', kind: 'int' },
      {
        key: 'specialist_budget_share',
        label: 'Share of the case budget specialists may spend (0.05–1)',
        kind: 'number',
        step: 0.05,
      },
      { key: 'specialist_max_turns', label: 'Most turns per specialist', kind: 'int' },
      { key: 'specialist_max_output_tokens', label: 'Most output tokens per turn', kind: 'int' },
    ],
  },
  {
    id: 'assistant',
    title: 'Assistant and case narration',
    description: 'The question-answering assistant and the optional short case note.',
    fields: [
      { key: 'chat_history_turns', label: 'Earlier chat turns the assistant sees', kind: 'int' },
      { key: 'chat_timeout_s', label: 'Time limit per answer (seconds)', kind: 'int' },
      { key: 'answer_word_limit', label: 'Words allowed in an answer', kind: 'int' },
      { key: 'narration_sentences', label: 'Sentences in a case note', kind: 'int' },
      { key: 'narration_max_tokens', label: 'Most output tokens for a case note', kind: 'int' },
    ],
  },
  {
    id: 'wording',
    title: 'Wording the agents use',
    description:
      'Names and limits filled into every prompt. Prompt text itself is on the Prompts tab.',
    fields: [
      { key: 'organization_name', label: 'Organization named in prompts', kind: 'text' },
      { key: 'audit_domain', label: 'Audit domain the agents work in', kind: 'text' },
      { key: 'reviewer_audience', label: 'Who the agents write for', kind: 'text' },
      { key: 'rationale_word_limit', label: 'Words allowed in a finding rationale', kind: 'int' },
      {
        key: 'summary_max_sentences',
        label: 'Sentences allowed in an investigation summary',
        kind: 'int',
      },
    ],
  },
  {
    id: 'duplicates',
    title: 'Automatic duplicate handling',
    description: 'Exact duplicate copies the Store Day agent may resolve without a person.',
    fields: [
      {
        key: 'act_duplicate_enabled',
        label: 'Resolve exact duplicates automatically',
        kind: 'bool',
      },
      { key: 'act_daily_cap', label: 'Most duplicate resolutions per day', kind: 'int' },
    ],
  },
  {
    id: 'learning',
    title: 'Learned rules and approval',
    description: 'How the agents learn from decisions and which scenarios skip a person.',
    fields: [
      { key: 'judgment_rules_enabled', label: 'Let agents use learned rules', kind: 'bool' },
      {
        key: 'approval_bypass_enabled',
        label: 'Allow approved scenarios to be handled without a person',
        kind: 'bool',
      },
      {
        key: 'bypass_requires_second_approver',
        label: 'A second person must approve each automatic scenario',
        kind: 'bool',
      },
      {
        key: 'auto_review_sample_rate',
        label: 'Share of automatic cases sent to a person as a spot check (0–1)',
        kind: 'number',
        step: 0.05,
      },
      {
        key: 'bypass_offer_min_approvals',
        label: 'Unchanged approvals before offering automatic handling',
        kind: 'int',
      },
      {
        key: 'bypass_offer_window_days',
        label: 'Days those approvals are counted over',
        kind: 'int',
      },
      {
        key: 'distill_min_support',
        label: 'Decisions a pattern needs before it becomes a candidate rule',
        kind: 'int',
      },
      {
        key: 'distill_min_agreement',
        label: 'Share of those decisions that must agree (0.5–1)',
        kind: 'number',
        step: 0.05,
      },
      { key: 'distill_window_days', label: 'Days of decisions the learner looks at', kind: 'int' },
      {
        key: 'rule_contradiction_ratio',
        label: 'Overrides over uses that flag a rule for review (0.05–1)',
        kind: 'number',
        step: 0.05,
      },
      {
        key: 'rule_contradiction_min',
        label: 'Fewest overrides before a rule can be flagged',
        kind: 'int',
      },
    ],
  },
];

/** Every editable agent setting, grouped by the agent it belongs to. One Save writes the changes, each audited. */
export function AgentSettingsPanel({
  cfg,
  isAdmin,
  onSaved,
}: {
  cfg: AgentConfig;
  isAdmin: boolean;
  onSaved: () => void;
}) {
  const toast = useToast();
  const [draft, setDraft] = useState<AgentSettings>(cfg.settings);
  const [saved, setSaved] = useState(false);
  useEffect(() => setDraft(cfg.settings), [cfg.settings]);
  const dirty = JSON.stringify(cfg.settings) !== JSON.stringify(draft);
  const set = (key: string, value: unknown) => {
    setSaved(false);
    setDraft({ ...draft, [key]: value });
  };

  const save = async () => {
    // Send only what changed, so an unrelated setting is never overwritten by a stale screen.
    const changes = Object.fromEntries(
      Object.entries(draft).filter(
        ([k, v]) => JSON.stringify(v) !== JSON.stringify(cfg.settings[k])
      )
    );
    try {
      await api.put('/api/agent/settings', changes);
      setSaved(true);
      onSaved();
    } catch (e: any) {
      toast(e?.response?.data?.detail ?? 'Could not save settings', 'error');
    }
  };

  return (
    <div className="ag-stack">
      {!isAdmin && (
        <p className="hint">
          Only an administrator can change these settings. You can review them.
        </p>
      )}
      {GROUPS.map((g) => (
        <Card key={g.id} title={g.title}>
          <p className="hint">{g.description}</p>
          <fieldset
            disabled={!isAdmin}
            className="cfg-form"
            style={{ border: 0, padding: 0, margin: 0 }}
            aria-label={g.title}
          >
            {g.fields.map((f) => (
              <label key={f.key} className="ag-form-row">
                <span>{f.label}</span>
                {f.kind === 'bool' ? (
                  <input
                    type="checkbox"
                    checked={!!draft[f.key]}
                    disabled={f.key === 'investigator_enabled' && !cfg.llm_key_configured}
                    title={
                      f.key === 'investigator_enabled' && !cfg.llm_key_configured
                        ? 'Configure a model provider before enabling LLM investigations.'
                        : undefined
                    }
                    onChange={(e) => set(f.key, e.target.checked)}
                  />
                ) : (
                  <input
                    type={f.kind === 'text' ? 'text' : 'number'}
                    step={f.kind === 'number' ? (f.step ?? 0.05) : 1}
                    value={draft[f.key] ?? ''}
                    onChange={(e) =>
                      set(f.key, f.kind === 'text' ? e.target.value : Number(e.target.value))
                    }
                  />
                )}
              </label>
            ))}
            {g.models && (
              <>
                <div className="ag-form-row" style={{ alignItems: 'flex-start' }}>
                  <span>Tools the agent may use</span>
                  <div>
                    {cfg.options.tools.map((t) => (
                      <label key={t} style={{ display: 'block' }}>
                        <input
                          type="checkbox"
                          checked={draft.tools.includes(t)}
                          onChange={(e) =>
                            set(
                              'tools',
                              e.target.checked
                                ? [...draft.tools, t]
                                : draft.tools.filter((x: string) => x !== t)
                            )
                          }
                        />{' '}
                        {humanizeKey(t)}
                      </label>
                    ))}
                  </div>
                </div>
              </>
            )}
          </fieldset>
        </Card>
      ))}
      {isAdmin && (
        <>
          {saved && (
            <p className="hint" role="status">
              Agent settings saved and audited.
            </p>
          )}
          <div className="cc-actions">
            <Button
              variant="primary"
              size="sm"
              disabled={!dirty || draft.tools.length === 0}
              onClick={save}
            >
              Save changes
            </Button>
            <Button
              size="sm"
              disabled={!dirty}
              onClick={() => {
                setSaved(false);
                setDraft(cfg.settings);
              }}
            >
              Reset
            </Button>
          </div>
        </>
      )}
      {cfg.settings_history.length > 0 && (
        <Card title="Recent setting changes">
          <ul>
            {cfg.settings_history.map((h, i) => (
              <li key={i}>
                {ago(h.at)}, {h.by} changed {humanizeKey(h.setting).toLowerCase()} from{' '}
                <b>{summarizeValue(h.before)}</b> to <b>{summarizeValue(h.after)}</b>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
