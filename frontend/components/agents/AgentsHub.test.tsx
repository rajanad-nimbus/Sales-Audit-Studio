import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { AgentsHub } from '@/components/agents/AgentsHub';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';

const settings = {
  investigator_enabled: false,
  auto_investigate: false,
  act_duplicate_enabled: true,
  act_daily_cap: 200,
  investigator_max_turns: 8,
  investigator_max_output_tokens: 1200,
  investigator_timeout_s: 90,
  investigator_max_cost_usd: 0.5,
  specialist_max_per_case: 3,
  specialist_budget_share: 0.4,
  specialist_max_turns: 5,
  specialist_max_output_tokens: 600,
  chat_history_turns: 10,
  chat_timeout_s: 60,
  answer_word_limit: 150,
  narration_sentences: 2,
  narration_max_tokens: 250,
  organization_name: 'Nimbus',
  audit_domain: 'retail sales audit',
  reviewer_audience: 'finance reviewer',
  rationale_word_limit: 45,
  summary_max_sentences: 3,
  model: 'claude-sonnet-5-5',
  specialist_model: 'claude-sonnet-5-5',
  assistant_model: 'claude-sonnet-5-5',
  narration_model: 'claude-sonnet-5-5',
  tools: ['get_case_context'],
};
const config = {
  settings,
  options: {
    models: ['claude-sonnet-5-5', 'claude-haiku-5-5'],
    tools: ['get_case_context'],
  },
  llm_key_configured: true,
  settings_history: [],
  human_in_loop: 'Financial approvals require an authorized person.',
  agent_runs: { recent: 2, failed: 0, input_tokens: 10, output_tokens: 5 },
  agents: [
    {
      actor: 'nimbus-assistant',
      name: 'Nexus',
      kind: 'LLM agent',
      enabled: true,
      role: 'Answers questions about cases.',
      can: ['Explain cases'],
      cannot: ['Approve anything', 'Do not answer outside case context'],
      model: 'claude-sonnet-5-5',
      tools: [],
      limits: {},
      events_total: 0,
      events_24h: 0,
      last_active: null,
    },
    {
      actor: 'reconciliation-engine',
      name: 'Reconciliation Agent',
      kind: 'Rules',
      enabled: true,
      role: 'Reconciles POS and processor totals.',
      can: ['Create cases'],
      cannot: ['Change Store Day lifecycle status', 'Approve, correct or close cases'],
      model: null,
      tools: [],
      limits: {},
      events_total: 0,
      events_24h: 0,
      last_active: null,
    },
    {
      actor: 'investigation-agent',
      name: 'Investigation Agent',
      kind: 'LLM',
      enabled: true,
      role: 'Collects scoped evidence for a case and tests candidate causes.',
      can: ['Read transactions'],
      cannot: ['Approve anything'],
      model: null,
      tools: [],
      limits: { max_turns: 8 },
      events_total: 0,
      events_24h: 0,
      last_active: null,
    },
  ],
};

const NAME = 'narration_system';
const version = (n: number, text: string, active: boolean) => ({
  version: n,
  text,
  note: n === 1 ? 'Built-in default' : 'shorter',
  active,
  created_by: n === 1 ? 'system' : 'admin.one',
  created_at: '2026-12-05T10:00:00Z',
});
const summary = {
  name: NAME,
  label: 'Narration: standing instructions',
  description: 'The one-line role for the optional case narration.',
  group: 'Assistant and narration',
  placeholders: ['reviewer_audience'],
  required: [],
  active_version: 1,
  versions: 1,
  text: 'You write notes for {reviewer_audience}s.',
  default: 'You write notes for {reviewer_audience}s.',
  modified: false,
  updated_by: 'system',
  updated_at: '2026-12-05T10:00:00Z',
};

const openDetails = async (name: string) => {
  await userEvent.click(await screen.findByRole('button', { name: `Show ${name} details` }));
  return screen.findByRole('dialog', { name });
};
const closeDetails = () => userEvent.keyboard('{Escape}');

describe('Agents screen', () => {
  it('opens run history directly when linked from System Health', async () => {
    window.history.replaceState({}, '', '/agents#observability');
    const bucket = {
      runs: 0,
      failed: 0,
      input_tokens: 0,
      output_tokens: 0,
      cost_usd: 0,
      tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: null },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [],
        recent_offset: 0,
        recent_limit: 30,
        recent_has_more: false,
      },
    });

    expect(screen.getByRole('tab', { name: 'Observability' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    expect(await screen.findAllByText('No runs yet')).toHaveLength(2);
    window.history.replaceState({}, '', '/');
  });

  it('rejects incomplete agent configuration and retries to a usable agent list', async () => {
    let attempts = 0;
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': () => (attempts++ === 0 ? { settings: {}, agents: [] } : config),
    });

    expect(await screen.findByText('Could not load the agent configuration.')).toBeVisible();
    expect(screen.queryByText('Investigation Agent')).not.toBeInTheDocument();
    expect(calls('get', '/api/agent/config')).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Investigation Agent')).toBeVisible();
    expect(calls('get', '/api/agent/config')).toHaveLength(2);
    expect(attempts).toBe(2);
  });

  it('keeps a long role summary concise while leaving its responsibilities visible', async () => {
    const verboseRole =
      'After the Store Day Agent closes the operational day, compares POS/OMS sales with source controls and online day totals. It reconciles transactions to processor activity and compares processor settlements with bank deposits by settlement date. Breaks create follow-up cases and do not block or reopen Store Day close.';
    const verboseConfig = {
      ...config,
      agents: config.agents.map((agent) =>
        agent.actor === 'reconciliation-engine'
          ? {
              ...agent,
              role: verboseRole,
              can: [
                'Reconcile POS/OMS controls and online day totals after operational close',
                'Match sales transactions to processor activity',
                'Reconcile processor settlements with bank deposits by settlement date',
              ],
            }
          : agent
      ),
    };
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': verboseConfig });

    const row = await screen.findByRole('listitem', {
      name: 'Reconciliation Agent agent profile',
    });
    expect(
      within(row).getByText(
        'After the Store Day Agent closes the operational day, compares POS/OMS sales with source controls and online day totals.'
      )
    ).toBeVisible();
    expect(within(row).queryByText(/It reconciles transactions to processor activity/)).toBeNull();
    const card = await openDetails('Reconciliation Agent');
    expect(
      within(card).getByText(
        'Reconcile processor settlements with bank deposits by settlement date'
      )
    ).toBeVisible();
  });

  it('shows each agent on the first tab', async () => {
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': config });
    expect(await screen.findByText('Investigation Agent')).toBeInTheDocument();
    const investigatorCard = await openDetails('Investigation Agent');
    expect(screen.getByRole('list', { name: 'Agents' })).toBeVisible();
    for (const heading of ['Responsibilities', 'Guardrails', 'Execution & limits', 'Tools'])
      expect(within(investigatorCard).getByRole('heading', { name: heading })).toBeVisible();
    expect(within(investigatorCard).getByText('Read transactions')).toBeVisible();
    expect(within(investigatorCard).getByText('Cannot approve anything')).toBeVisible();
    const investigatorExecution = within(investigatorCard).getByRole('region', {
      name: 'Investigation Agent execution and limits',
    });
    expect(investigatorExecution).toHaveTextContent(/Max turns\s*8/);
    expect(investigatorCard).toHaveTextContent('None');
    await closeDetails();
    const assistantCard = await openDetails('Nexus');
    expect(within(assistantCard).getByText('Do not answer outside case context')).toBeVisible();
    await closeDetails();
    const rulesCard = await openDetails('Reconciliation Agent');
    expect(within(rulesCard).getByText('Cannot change Store Day lifecycle status')).toBeVisible();
    expect(within(rulesCard).getByText('Cannot approve, correct or close cases')).toBeVisible();
    expect(rulesCard).toHaveTextContent(/Automation\s*On/);
    expect(rulesCard).toHaveTextContent('Configured audit checks');
    expect(
      within(rulesCard).queryByRole('region', { name: 'Reconciliation Agent tools' })
    ).not.toBeInTheDocument();
    expect(rulesCard).not.toHaveTextContent('No additional run limits');
    expect(rulesCard).not.toHaveTextContent('Model: Not active');
    expect(screen.getByText('Automated events (24h)')).toBeInTheDocument();
    expect(screen.getByText('AI-assisted runs · latest 200')).toBeInTheDocument();
    expect(screen.getByText('Failures · latest 200 runs')).toBeInTheDocument();
    expect(screen.getByText('Tokens recorded · latest 200 runs')).toBeInTheDocument();
    for (const name of ['Observability', 'Evaluation', 'Settings', 'Prompts'])
      expect(screen.getByRole('tab', { name })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /add agent|create agent/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /expand all|collapse all/i })).toBeNull();
  });

  it('keeps every enabled model tool visible in the agent profile', async () => {
    const configuredTools = {
      ...config,
      agents: config.agents.map((agent) =>
        agent.actor === 'investigation-agent'
          ? { ...agent, tools: ['list_transactions', 'lookup_item_catalog'] }
          : agent
      ),
    };
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': configuredTools });
    await openDetails('Investigation Agent');
    const tools = await screen.findByRole('region', { name: 'Investigation Agent tools' });
    expect(within(tools).getByText('List transactions')).toBeVisible();
    expect(within(tools).getByText('Lookup item catalog')).toBeVisible();
    expect(screen.queryByRole('button', { name: /show more tools|view tools/i })).toBeNull();
  });

  it('shows when a deterministic audit agent is switched off', async () => {
    const disabledConfig = {
      ...config,
      agents: config.agents.map((agent) =>
        agent.actor === 'reconciliation-engine' ? { ...agent, enabled: false } : agent
      ),
    };
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': disabledConfig });
    const rulesCard = await openDetails('Reconciliation Agent');
    expect(rulesCard).toHaveTextContent(/Automation\s*Off/);
    expect(rulesCard).toHaveTextContent('Configured audit checks');
  });

  it('separates AI-assisted agents from rules-only agents', async () => {
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': config });
    expect(await screen.findByText('Reconciliation Agent')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /AI-assisted \(2\)/ }));
    expect(screen.queryByText('Reconciliation Agent')).not.toBeInTheDocument();
    expect(screen.getByText('Investigation Agent')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Rules-only \(1\)/ }));
    expect(screen.getByText('Reconciliation Agent')).toBeInTheDocument();
  });

  it('links an agent to its filtered audit activity view', async () => {
    await renderAs(<AgentsHub />, ME('finance'), { 'GET /api/agent/config': config });
    const assistant = await screen.findByText('Nexus');
    expect(assistant).toBeVisible();
    const assistantCard = await openDetails('Nexus');
    expect(assistantCard).not.toBeNull();
    expect(
      await within(assistantCard!).findByRole('link', { name: 'View activity' })
    ).toHaveAttribute('href', '/audit?tab=agents&agent=assistant');
  });

  it('opens Observability from the failure metric when recent runs failed', async () => {
    const bucket = {
      runs: 2,
      failed: 1,
      input_tokens: 8,
      output_tokens: 4,
      cost_usd: 0.01,
      tool_calls: 1,
      failed_tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': {
        ...config,
        agent_runs: { recent: 2, failed: 1, input_tokens: 8, output_tokens: 4 },
      },
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 0.5 },
        by_day: [],
        by_agent: [],
        by_source: [{ ...bucket, run_source: 'not_recorded' }],
        by_model: [],
        tools: [],
        failure_reasons: [{ reason: 'provider_rate_limit', count: 1 }],
        recent: [],
        recent_offset: 0,
        recent_limit: 30,
        recent_has_more: false,
      },
    });

    await userEvent.click(
      await screen.findByRole('button', { name: /Failures · latest 200 runs/ })
    );
    expect(await screen.findByText('Why runs failed')).toBeVisible();
    expect(screen.getByText('Provider rate limit')).toBeVisible();
    expect(screen.getByText(/Recommended next step/).closest('.alert')).toHaveTextContent(
      'Rate limits affected 1 run of 1 failed run. Have the IT Admin check provider quota, rate limits, and service health; review affected cases and retry after recovery. 2 runs have no recorded trigger; verify source logging for new investigations.'
    );
  });

  it('recommends recording run sources even when there are no failed runs', async () => {
    const bucket = {
      runs: 2,
      failed: 0,
      input_tokens: 8,
      output_tokens: 4,
      cost_usd: 0.01,
      tool_calls: 1,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_source: [{ ...bucket, run_source: 'not_recorded' }],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [],
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    const recommendation = await screen.findByText(/Recommended next step/);
    expect(recommendation.closest('.alert')).toHaveTextContent(
      '2 runs have no recorded trigger; verify source logging for new investigations.'
    );
  });

  it('recommends trace review before changing agent limits after turn-limit failures', async () => {
    const bucket = {
      runs: 1,
      failed: 1,
      input_tokens: 8,
      output_tokens: 4,
      cost_usd: 0,
      tool_calls: 1,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 0 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [{ reason: 'turn_limit', count: 1 }],
        recent: [],
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    const recommendation = await screen.findByText(/Recommended next step/);
    expect(recommendation.closest('.alert')).toHaveTextContent(
      'Review the failed run trace and its evidence steps before changing turn limits or retrying.'
    );
  });

  it('uses generic Product wording for the internal item specialist key', async () => {
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 8,
      output_tokens: 4,
      cost_usd: 0.01,
      tool_calls: 1,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [{ agent: 'specialist:item_master', ...bucket }],
        by_model: [{ model: 'claude-sonnet-5-5', ...bucket }],
        tools: [],
        failure_reasons: [],
        recent: [
          {
            id: 'product-run',
            at: '2026-12-05T10:00:00Z',
            case_id: 'c-product',
            case_number: 'CASE-PRODUCT',
            agent: 'specialist:item_master',
            model: 'claude-sonnet-5-5',
            via: 'messages-api',
            ok: true,
            turns: 1,
            tool_calls: 1,
            input_tokens: 8,
            output_tokens: 4,
            cost_usd: 0.01,
            terminal_reason: null,
            prompt_versions: {},
          },
        ],
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    expect(await screen.findAllByText('Product agent')).not.toHaveLength(0);
    expect(screen.queryByText(/item master/i)).not.toBeInTheDocument();
  });

  it('makes staged model assignments explicit while no provider is configured', async () => {
    await renderAs(<AgentsHub />, ME('admin', 'admin.one'), {
      'GET /api/agent/config': {
        ...config,
        llm_key_configured: false,
        agents: config.agents.map((agent) => ({
          ...agent,
          kind: 'Rules',
          model: null,
          mode_note: 'AI answers are unavailable; responses use configured rules',
        })),
      },
      'PUT /api/agent/settings': { saved: true },
    });

    const investigator = await openDetails('Investigation Agent');
    expect(investigator).toHaveTextContent(
      'Saved model choices activate when a provider is configured.'
    );
    expect(within(investigator).getByLabelText('Investigation agent model')).toBeEnabled();
    await closeDetails();
    expect(screen.queryByRole('heading', { name: /Model assignments/ })).toBeNull();
    expect(screen.getByText('AI-assisted (0)')).toBeInTheDocument();
    for (const agent of config.agents) {
      await openDetails(agent.name);
      expect(
        within(screen.getByRole('dialog', { name: agent.name })).getByText(
          /AI answers are unavailable; responses use configured rules/
        )
      ).toBeVisible();
      await closeDetails();
    }
    expect(screen.getByText('Exact duplicate auto-resolution')).toBeInTheDocument();
    expect(screen.getByText('Off', { selector: 'b' })).toBeInTheDocument();
    expect(screen.getByText('Duplicates stay in the human review queue.')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: 'Settings' }));
    const investigationToggle = screen.getByRole('checkbox', {
      name: 'Use AI-assisted investigations',
    });
    expect(investigationToggle).toBeDisabled();
    expect(investigationToggle).toHaveAttribute(
      'title',
      'Configure the AI provider in deployment settings before enabling AI-assisted investigations.'
    );
  });

  it('shows the exact duplicate automatic action cap when enabled', async () => {
    await renderAs(<AgentsHub />, ME('admin', 'admin.one'), {
      'GET /api/agent/config': {
        ...config,
        agents: [
          ...config.agents,
          {
            actor: 'store-day-agent',
            name: 'Store Day Agent',
            kind: 'Rules',
            enabled: true,
            role: 'Opens and totals Store Days.',
            can: [],
            cannot: [],
            model: null,
            tools: [],
            limits: {
              'exact duplicate resolution': 'On',
              'daily duplicate resolution cap': 25,
            },
            events_total: 0,
            events_24h: 0,
            last_active: null,
          },
        ],
      },
    });

    expect(await screen.findByText('On · 25/day', { selector: 'b' })).toBeInTheDocument();
    expect(screen.getByText('Exact copies only; daily cap applies.')).toBeInTheDocument();
  });

  it('lets only an Admin change the model, not IT Admin or others', async () => {
    await renderAs(<AgentsHub />, ME('it', 'it.one'), { 'GET /api/agent/config': config });
    const investigator = await openDetails('Investigation Agent');
    expect(within(investigator).getByLabelText('Domain specialists model')).toBeDisabled();
    expect(investigator).toHaveTextContent('Only an Admin can change the model.');
    await closeDetails();
    const reconciliation = await openDetails('Reconciliation Agent');
    expect(within(reconciliation).queryByRole('combobox')).toBeNull();
  });

  it('lets an Admin switch only the model of an AI-assisted agent', async () => {
    await renderAs(<AgentsHub />, ME('admin', 'admin.one'), {
      'GET /api/agent/config': config,
      'PUT /api/agent/settings': { saved: true },
    });
    await openDetails('Nexus');
    expect(screen.getByLabelText('Assistant model')).toBeEnabled();
    await closeDetails();
    const investigator = await openDetails('Investigation Agent');
    const pick = within(investigator).getByLabelText('Domain specialists model');
    await userEvent.selectOptions(pick, 'claude-haiku-5-5');
    await waitFor(() =>
      expect(calls('put', '/api/agent/settings').at(-1)?.[1]).toEqual({
        specialist_model: 'claude-haiku-5-5',
      })
    );
  });

  it('shows run activity and opens a run to see its trace', async () => {
    const run = {
      id: 'r1',
      at: '2026-12-05T10:00:00Z',
      case_id: 'c1',
      case_number: 'CASE-1',
      agent: 'investigation-agent',
      run_source: 'bulk_action',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 3,
      latency_ms: 90500,
      tool_calls: 3,
      failed_tool_calls: 1,
      input_tokens: 100,
      output_tokens: 20,
      cost_usd: 0.12,
      terminal_reason: null,
      prompt_versions: { investigator_system: 2 },
    };
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 100,
      output_tokens: 20,
      cost_usd: 0.12,
      tool_calls: 3,
      failed_tool_calls: 1,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [{ date: '2026-12-05', ...bucket, runs: 3, failed: 1 }],
        by_agent: [{ agent: 'investigation-agent', ...bucket }],
        by_source: [{ run_source: 'bulk_action', ...bucket }],
        by_model: [{ model: 'claude-sonnet-5-5', ...bucket }],
        tools: [
          { tool: 'list_transactions', calls: 1, failed: 0 },
          { tool: 'get_source_record', calls: 1, failed: 1 },
          { tool: 'lookup_item_catalog', calls: 1, failed: 0 },
        ],
        failure_reasons: [],
        recent: [run],
      },
      'GET /api/agent/runs/r1': {
        ...run,
        summary: 'Timing difference.',
        error: null,
        missing_evidence: ['Complete POS receipt payload'],
        hypotheses: [
          { cause: 'Timing', verdict: 'supported', reasoning: 'Matched.', cited_ids: ['t1'] },
        ],
        tool_trace: [
          {
            tool: 'list_transactions',
            input_summary: 'Case store and business date; Source system: POS',
            args: { payment_reference: 'private-payment-token' },
            status: 'completed',
            records_returned: 4,
            truncated: true,
          },
          { tool: 'get_source_record', status: 'failed', error: 'TimeoutError' },
          { tool: 'lookup_item_catalog', status: 'pending' },
        ],
      },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    expect(await screen.findByText('CASE-1')).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /Action Center 1 0/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Execution status' })).toBeVisible();
    expect(screen.getByText('Run completion')).toBeInTheDocument();
    expect(screen.getByText('Run status; evidence checks tracked separately')).toBeInTheDocument();
    const agentChecks = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Agent check' }));
    expect(agentChecks).toBeDefined();
    expect(
      within(agentChecks!).getByRole('row', { name: 'Check Product records 1 0' })
    ).toBeVisible();
    expect(screen.getByText('1 failed', { selector: '.cc-kpi-detail' })).toBeInTheDocument();
    expect(screen.queryByText('Success rate')).not.toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
    expect(screen.queryByText('Recommended next step')).not.toBeInTheDocument();
    const dailyRuns = screen
      .getAllByRole('table')
      .find((table) => within(table).queryByRole('columnheader', { name: 'Business date' }));
    expect(dailyRuns).toBeDefined();
    expect(within(dailyRuns!).getByRole('row', { name: '2026-12-05 2 1 3' })).toBeVisible();
    expect(
      screen.getAllByRole('time').some((time) => time.getAttribute('datetime') === run.at)
    ).toBe(true);
    await userEvent.click(screen.getByText('CASE-1'));
    expect(await screen.findByText('Timing difference.')).toBeInTheDocument();
    expect(
      screen.getAllByRole('time').some((time) => time.getAttribute('datetime') === run.at)
    ).toBe(true);
    expect(screen.getByText('1 supported')).toBeVisible();
    expect(screen.getByText('1 failed evidence check')).toBeInTheDocument();
    const runDrawer = screen.getByRole('dialog', { name: 'Agent run · CASE-1' });
    expect(runDrawer).toHaveClass('ds-wide');
    expect(runDrawer).toHaveTextContent('Started from: Action Center');
    const promptVersions = within(runDrawer).getByRole('table', {
      name: 'Prompt versions in force',
    });
    expect(
      within(promptVersions).getByRole('row', { name: 'Investigator system v2' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open case evidence' })).toHaveAttribute(
      'href',
      '/cases/c1#records'
    );
    expect(screen.getByRole('link', { name: 'Review case' })).toHaveAttribute('href', '/cases/c1');
    expect(screen.getByText('t1', { selector: 'code' })).toBeInTheDocument();
    expect(within(runDrawer).getByRole('heading', { name: 'Agent steps (3)' })).toBeVisible();
    expect(within(runDrawer).getByRole('heading', { name: 'Source data gaps' })).toBeVisible();
    expect(within(runDrawer).getByText('Complete POS receipt payload')).toBeVisible();
    expect(runDrawer).toHaveTextContent('Duration 1m 31s');
    const trace = within(runDrawer).getByRole('table', { name: 'Agent steps' });
    expect(within(trace).queryByRole('columnheader', { name: 'Provider' })).toBeNull();
    const firstStep = within(trace).getByRole('row', { name: /1 Find transactions/ });
    expect(within(trace).queryByText('list transactions')).not.toBeInTheDocument();
    expect(within(firstStep).getByText('Partial result')).toHaveClass('badge-warning');
    expect(firstStep).toHaveTextContent('4 records returned; result may be incomplete.');
    expect(firstStep).toHaveTextContent('Case store and business date; Source system: POS');
    expect(within(runDrawer).queryByText('private-payment-token')).not.toBeInTheDocument();
    const secondStep = within(trace).getByRole('row', { name: /2 Read source record/ });
    expect(secondStep).toHaveTextContent('Failed');
    expect(within(trace).getByText('Lookup failed; no evidence was used.')).toBeInTheDocument();
    const thirdStep = within(trace).getByRole('row', { name: /3 Check Product records/ });
    expect(thirdStep).toHaveTextContent('Status unavailable');
    expect(within(thirdStep).getByText('Status unavailable')).toHaveClass('badge-warning');
    expect(thirdStep).toHaveTextContent('Result unavailable');
    expect(within(runDrawer).getByText('t1', { selector: 'code' })).toBeInTheDocument();
  });

  it('keeps a run without a linked case reviewable without implying a broken case link', async () => {
    const run = {
      id: 'r-standalone',
      at: '2026-12-05T10:00:00Z',
      case_id: null,
      case_number: null,
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 1,
      tool_calls: 1,
      failed_tool_calls: 0,
      input_tokens: 20,
      output_tokens: 8,
      cost_usd: 0.01,
      terminal_reason: null,
      prompt_versions: {},
    };
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 20,
      output_tokens: 8,
      cost_usd: 0.01,
      tool_calls: 1,
      failed_tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [run],
      },
      'GET /api/agent/runs/r-standalone': {
        ...run,
        summary: 'The evidence check completed; it was not tied to a case.',
        hypotheses: [
          {
            cause: 'Source totals require review',
            verdict: 'inconclusive',
            reasoning: 'No case context was supplied.',
          },
        ],
        missing_evidence: ['Store Day reference'],
        tool_trace: [
          {
            tool: 'get_store_day',
            input_summary: 'Store day reference not supplied',
            status: 'completed',
            records_returned: 0,
            truncated: false,
          },
        ],
        error: null,
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    await userEvent.click(await screen.findByText('No linked case'));

    const drawer = screen.getByRole('dialog', { name: /Agent run ·/ });
    expect(within(drawer).getByRole('status')).toHaveTextContent(/not linked to a case/i);
    expect(drawer).toHaveTextContent('Started from: Trigger not recorded');
    expect(
      within(drawer).getByText('The evidence check completed; it was not tied to a case.')
    ).toBeVisible();
    expect(within(drawer).getByText('Store Day reference')).toBeVisible();
    expect(within(drawer).getByRole('heading', { name: 'Source data gaps' })).toBeVisible();
    expect(within(drawer).getByRole('row', { name: /1 Check Store Day details/ })).toBeVisible();
    expect(within(drawer).getByRole('table', { name: 'Agent steps' })).toHaveTextContent(
      'Store day reference not supplied'
    );
    expect(within(drawer).queryByRole('link', { name: 'Review case' })).not.toBeInTheDocument();
    expect(
      within(drawer).queryByRole('link', { name: 'Open case evidence' })
    ).not.toBeInTheDocument();
  });

  it('distinguishes a completed investigation with no grounded finding', async () => {
    const run = {
      id: 'r-no-finding',
      at: '2026-12-05T10:00:00Z',
      case_id: 'c-no-finding',
      case_number: 'CASE-NO-FINDING',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 2,
      tool_calls: 1,
      failed_tool_calls: 0,
      input_tokens: 70,
      output_tokens: 10,
      usage_recorded: true,
      cost_usd: 0.02,
      terminal_reason: null,
      prompt_versions: {},
    };
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 70,
      output_tokens: 10,
      cost_usd: 0.02,
      tool_calls: 1,
      failed_tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [run],
      },
      'GET /api/agent/runs/r-no-finding': {
        ...run,
        summary: 'No cause confirmed; the available records were insufficient.',
        hypotheses: [],
        missing_evidence: ['Original POS receipt'],
        tool_trace: [],
        provider_attempts: [],
        error: null,
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    await userEvent.click(await screen.findByText('CASE-NO-FINDING'));
    const drawer = screen.getByRole('dialog', { name: 'Agent run · CASE-NO-FINDING' });
    expect(within(drawer).getByText('Completed')).toBeVisible();
    expect(within(drawer).getByText('No grounded finding')).toBeVisible();
    expect(within(drawer).getByText('Original POS receipt')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review case' })).toHaveAttribute(
      'href',
      '/cases/c-no-finding'
    );
    expect(screen.getByRole('link', { name: 'Open case evidence' })).toHaveAttribute(
      'href',
      '/cases/c-no-finding#records'
    );
  });

  it('labels an inconclusive candidate without presenting it as a finding', async () => {
    const run = {
      id: 'r-inconclusive',
      at: '2026-12-05T10:00:00Z',
      case_id: 'c-inconclusive',
      case_number: 'CASE-INCONCLUSIVE',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 2,
      tool_calls: 1,
      input_tokens: 70,
      output_tokens: 10,
      usage_recorded: true,
      cost_usd: 0.02,
      terminal_reason: null,
      prompt_versions: {},
    };
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 70,
      output_tokens: 10,
      cost_usd: 0.02,
      tool_calls: 1,
      failed_tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [run],
      },
      'GET /api/agent/runs/r-inconclusive': {
        ...run,
        summary: 'The available source records do not confirm the cause.',
        hypotheses: [
          {
            cause: 'Possible source mapping issue',
            verdict: 'inconclusive',
            reasoning: 'The source mapping record is unavailable.',
            cited_ids: [],
          },
        ],
        missing_evidence: ['Source mapping record'],
        tool_trace: [],
        provider_attempts: [],
        error: null,
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    await userEvent.click(await screen.findByText('CASE-INCONCLUSIVE'));
    const drawer = screen.getByRole('dialog', { name: 'Agent run · CASE-INCONCLUSIVE' });
    expect(within(drawer).getByText('1 inconclusive candidate')).toBeVisible();
    expect(
      within(drawer).getByText('Unverified possibility: Possible source mapping issue')
    ).toBeVisible();
    expect(within(drawer).queryByText(/candidate finding returned/)).not.toBeInTheDocument();
    expect(within(drawer).getByText('Source mapping record')).toBeVisible();
  });

  it('surfaces an agent hypothesis whose verdict was not recorded', async () => {
    const run = {
      id: 'r-unclassified',
      at: '2026-12-05T10:00:00Z',
      case_id: 'c-unclassified',
      case_number: 'CASE-UNCLASSIFIED',
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 1,
      tool_calls: 0,
      input_tokens: 20,
      output_tokens: 10,
      usage_recorded: true,
      cost_usd: 0.01,
      terminal_reason: null,
      prompt_versions: {},
    };
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 20,
      output_tokens: 10,
      cost_usd: 0.01,
      tool_calls: 0,
      failed_tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [run],
      },
      'GET /api/agent/runs/r-unclassified': {
        ...run,
        summary: 'A possible cause needs review.',
        hypotheses: [{ cause: 'Possible data mismatch', reasoning: 'Evidence is incomplete.' }],
        missing_evidence: ['Source transaction record'],
        tool_trace: [],
        provider_attempts: [],
        error: null,
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    await userEvent.click(await screen.findByText('CASE-UNCLASSIFIED'));
    const drawer = screen.getByRole('dialog', { name: 'Agent run · CASE-UNCLASSIFIED' });
    expect(within(drawer).getByText('1 unclassified')).toBeVisible();
    expect(within(drawer).getByText('Source transaction record')).toBeVisible();
  });

  it.each([
    ['finance', false],
    ['it', true],
  ])(
    'separates automatic run failure from provider attempts for %s',
    async (role, canSeeTechnicalFailureType) => {
      const failedRun = {
        id: 'r-turn-limit',
        at: '2026-12-05T10:00:00Z',
        case_id: 'c-turn-limit',
        case_number: 'CASE-TURN-LIMIT',
        agent: 'investigation-agent',
        model: 'claude-haiku-5-5',
        via: 'claude-agent-sdk',
        ok: false,
        turns: null,
        tool_calls: 19,
        input_tokens: 0,
        output_tokens: 0,
        usage_recorded: false,
        cost_usd: null,
        terminal_reason: null,
        prompt_versions: {},
      };
      const bucket = {
        runs: 1,
        failed: 1,
        input_tokens: 0,
        output_tokens: 0,
        cost_usd: 0,
        tool_calls: 19,
      };
      await renderAs(<AgentsHub />, ME(role), {
        'GET /api/agent/config': config,
        'GET /api/agent/observability': {
          days: 14,
          totals: { ...bucket, success_rate: 0 },
          by_day: [{ date: '2026-12-05', ...bucket }],
          by_agent: [{ agent: 'investigation-agent', ...bucket }],
          by_model: [{ model: failedRun.model, ...bucket }],
          tools: [{ tool: 'get_source_record', calls: 19 }],
          failure_reasons: [{ reason: 'investigation_runtime_error', count: 1 }],
          recent: [failedRun],
        },
        'GET /api/agent/runs/r-turn-limit': {
          ...failedRun,
          error: 'ResultMessage',
          failure_code: 'investigation_runtime_error',
          failure_phase: 'initial_investigation',
          failure_type: 'IntegrityError',
          failure_summary:
            'Automatic investigation stopped before returning findings. The case remains open for review.',
          summary: null,
          hypotheses: [],
          missing_evidence: [],
          tool_trace: [
            {
              provider: 'claude-agent-sdk',
              tool: 'get_source_record',
              status: 'completed',
              records_returned: 1,
              truncated: false,
            },
          ],
          provider_attempts: [
            {
              provider: 'claude-agent-sdk',
              result_returned: false,
              tool_calls: 19,
              failure_summary: 'Agent reached its turn limit before submitting findings.',
              terminal_reason: 'max_turns',
            },
            {
              provider: 'messages-api',
              result_returned: false,
              tool_calls: 0,
              failure_summary: 'Messages API unavailable.',
              terminal_reason: 'APIConnectionError',
            },
          ],
          provider_retries: [
            {
              turn: 2,
              retry: 1,
              reason: 'provider_rate_limit',
              wait_seconds: 1,
              provider: 'Claude Agent SDK',
            },
            {
              turn: 3,
              retry: 1,
              reason: 'provider_unavailable',
              wait_seconds: 2,
              provider: 'Messages API',
            },
          ],
        },
      });

      await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
      expect(await screen.findByText('Investigation runtime error')).toBeInTheDocument();
      const failedRunRow = screen.getByRole('row', { name: /CASE-TURN-LIMIT/ });
      expect(failedRunRow).toHaveTextContent('Not recorded');
      expect(failedRunRow).not.toHaveTextContent('Stopped: Max turns');
      await userEvent.click(screen.getByText('CASE-TURN-LIMIT'));
      const runDrawer = screen.getByRole('dialog', { name: 'Agent run · CASE-TURN-LIMIT' });
      expect(
        await within(runDrawer).findByText(
          'Automatic investigation stopped before returning findings. The case remains open for review.'
        )
      ).toBeInTheDocument();
      expect(
        within(runDrawer).getByText(
          canSeeTechnicalFailureType
            ? 'Failure context · Initial investigation · IntegrityError'
            : 'Failure context · Initial investigation'
        )
      ).toBeVisible();
      if (!canSeeTechnicalFailureType) expect(runDrawer).not.toHaveTextContent('IntegrityError');
      expect(runDrawer).toHaveTextContent('Token usage not recorded');
      expect(screen.queryByText('ResultMessage')).not.toBeInTheDocument();
      const attempts = screen.getByRole('table', { name: 'Provider attempts' });
      expect(within(attempts).getByRole('row', { name: /Claude Agent SDK/ })).toHaveTextContent(
        '19'
      );
      expect(within(attempts).getByRole('row', { name: /Claude Agent SDK/ })).toHaveTextContent(
        'Agent reached its turn limit before submitting findings.'
      );
      expect(within(attempts).getByRole('row', { name: /Messages API/ })).toHaveTextContent(
        'Messages API unavailable.'
      );
      expect(screen.getByRole('region', { name: 'Provider retries' })).toHaveTextContent(
        'Claude Agent SDK: Turn 2: retried after 1 second for a rate limit.'
      );
      expect(screen.getByRole('region', { name: 'Provider retries' })).toHaveTextContent(
        'Messages API: Turn 3: retried after 2 seconds for a temporary provider failure.'
      );
      const trace = screen.getByRole('table', { name: 'Agent steps' });
      expect(within(trace).getByRole('row', { name: /1 Read source record/ })).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Review case' })).toHaveAttribute(
        'href',
        '/cases/c-turn-limit'
      );
      expect(screen.queryByRole('link', { name: 'Open case evidence' })).not.toBeInTheDocument();
    }
  );

  it('labels aggregate provider failures by the safe cause instead of the SDK API error', async () => {
    const bucket = {
      runs: 1,
      failed: 1,
      input_tokens: 0,
      output_tokens: 0,
      cost_usd: 0,
      tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 0 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [{ reason: 'provider_rate_limit', count: 1 }],
        recent: [],
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    const failures = (await screen.findByRole('columnheader', { name: 'Why runs failed' })).closest(
      'table'
    )!;
    expect(within(failures).getByRole('row', { name: 'Provider rate limit 1' })).toBeVisible();
    expect(within(failures).queryByText('API error')).not.toBeInTheDocument();
  });

  it('hides prior-period results after a refresh failure and allows retry', async () => {
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: 0.01,
      tool_calls: 1,
    };
    let requests = 0;
    const activity = {
      days: 14,
      totals: { ...bucket, success_rate: 1 },
      by_day: [],
      by_agent: [],
      by_model: [],
      tools: [],
      failure_reasons: [],
      recent: [],
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': () => {
        requests += 1;
        if (requests === 2) return apiFailure('temporary refresh failure', 503);
        return activity;
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    expect(await screen.findByText('100%')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '7 days' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load agent activity.');
    expect(screen.queryByText('100%')).not.toBeInTheDocument();
    expect(screen.queryByText('Runs per day')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(calls('get', '/api/agent/observability')).toHaveLength(3));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
  });

  it('loads earlier agent runs from the selected period without duplicating visible rows', async () => {
    const bucket = {
      runs: 2,
      failed: 0,
      input_tokens: 20,
      output_tokens: 10,
      cost_usd: 0.02,
      tool_calls: 0,
    };
    const run = (id: string, caseNumber: string) => ({
      id,
      at: '2026-12-05T10:00:00Z',
      case_id: id,
      case_number: caseNumber,
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: true,
      turns: 1,
      tool_calls: 0,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: {},
    });
    const newest = run('run-new', 'CASE-NEW');
    const earlier = run('run-earlier', 'CASE-EARLIER');
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': (request) => {
        const offset = Number(request?.params?.offset ?? 0);
        return {
          days: 14,
          totals: { ...bucket, success_rate: 1 },
          by_day: [],
          by_agent: [],
          by_model: [],
          tools: [],
          failure_reasons: [],
          recent: offset === 0 ? [newest] : [earlier],
          recent_offset: offset,
          recent_limit: 30,
          recent_has_more: offset === 0,
        };
      },
      'GET /api/agent/runs/run-earlier': {
        ...earlier,
        summary: 'The POS code is absent from the applied Product snapshot.',
        error: null,
        missing_evidence: [],
        hypotheses: [
          {
            cause: 'Product is missing from the applied snapshot',
            verdict: 'supported',
            reasoning: 'The linked POS line and Product snapshot support this finding.',
            cited_ids: ['POS-RECORD-1', 'PRODUCT-SNAPSHOT-4'],
          },
        ],
        tool_trace: [],
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    expect(await screen.findByText('CASE-NEW')).toBeInTheDocument();
    expect(screen.getByText('Showing 1 of 2 runs')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Load earlier runs' }));

    expect(await screen.findByText('CASE-EARLIER')).toBeInTheDocument();
    expect(screen.getByText('Showing 2 of 2 runs')).toBeInTheDocument();
    expect(screen.queryAllByText('CASE-NEW')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Load earlier runs' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByText('CASE-EARLIER'));
    expect(
      await screen.findByText('The POS code is absent from the applied Product snapshot.')
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open case evidence' })).toHaveAttribute(
      'href',
      '/cases/run-earlier#records'
    );
    expect(calls('get', '/api/agent/observability')[1][1]).toEqual({
      params: { days: 14, limit: 30, offset: 1 },
    });
  });

  it('keeps the visible run page and retries when loading earlier agent runs fails', async () => {
    const run = (id: string, caseNumber: string) => ({
      id,
      at: '2026-12-05T10:00:00Z',
      case_id: id,
      case_number: caseNumber,
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'messages-api',
      ok: true,
      turns: 1,
      tool_calls: 0,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: {},
    });
    const first = run('run-first', 'CASE-FIRST');
    const older = run('run-older', 'CASE-OLDER');
    let requests = 0;
    const bucket = {
      runs: 2,
      failed: 0,
      input_tokens: 20,
      output_tokens: 10,
      cost_usd: 0.02,
      tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': (request) => {
        const offset = Number(request?.params?.offset ?? 0);
        if (offset > 0 && requests++ === 0) return apiFailure('temporary failure', 503);
        return {
          days: 14,
          totals: { ...bucket, success_rate: 1 },
          by_day: [],
          by_agent: [],
          by_model: [],
          tools: [],
          failure_reasons: [],
          recent: offset === 0 ? [first] : [older],
          recent_offset: offset,
          recent_limit: 30,
          recent_has_more: offset === 0,
        };
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    expect(await screen.findByText('CASE-FIRST')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Load earlier runs' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load earlier agent runs.'
    );
    expect(screen.getByText('CASE-FIRST')).toBeInTheDocument();
    expect(screen.getByText('Showing 1 of 2 runs')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('CASE-OLDER')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('replaces the selected run with an error and retries without showing stale findings', async () => {
    let attempts = 0;
    const run = (id: string, caseNumber: string) => ({
      id,
      at: '2026-12-05T10:00:00Z',
      case_id: id,
      case_number: caseNumber,
      agent: 'investigation-agent',
      model: 'claude-sonnet-5-5',
      via: 'claude-agent-sdk',
      ok: true,
      turns: 1,
      tool_calls: 0,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: null,
      terminal_reason: null,
      prompt_versions: {},
    });
    const firstRun = run('r1', 'CASE-1');
    const secondRun = run('r2', 'CASE-2');
    const bucket = {
      runs: 1,
      failed: 0,
      input_tokens: 10,
      output_tokens: 5,
      cost_usd: 0,
      tool_calls: 0,
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/observability': {
        days: 14,
        totals: { ...bucket, success_rate: 1 },
        by_day: [],
        by_agent: [],
        by_model: [],
        tools: [],
        failure_reasons: [],
        recent: [firstRun, secondRun],
      },
      'GET /api/agent/runs/r1': {
        ...firstRun,
        summary: 'Old run details.',
        error: null,
        missing_evidence: [],
        hypotheses: [],
        tool_trace: [],
      },
      'GET /api/agent/runs/r2': () =>
        attempts++ === 0
          ? apiFailure('Temporary failure', 503)
          : {
              ...secondRun,
              summary: 'Fresh run details.',
              error: null,
              missing_evidence: [],
              hypotheses: [],
              tool_trace: [],
            },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Observability' }));
    await userEvent.click(await screen.findByText('CASE-1'));
    expect(await screen.findByText('Old run details.')).toBeInTheDocument();
    await userEvent.click(screen.getByText('CASE-2'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load this run’s details.'
    );
    expect(screen.queryByText('Old run details.')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Fresh run details.')).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it('evaluates agent work and flags a scenario people keep rejecting', async () => {
    const rates = { decisions: 10, approved: 4, rejected: 6, other: 0, agreement: 0.4 };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/evaluation': {
        days: 90,
        recommendations: { ...rates, high_confidence_approved: 0.5 },
        by_scenario: [{ exception_type: 'TENDER_MISMATCH', ...rates }],
        by_confidence: [
          { confidence: 'High', decisions: 2, approved: 1, rejected: 1, other: 0, agreement: 0.5 },
        ],
        trend: [{ week: '2026-W49', ...rates }],
        needs_attention: [
          {
            exception_type: 'TENDER_MISMATCH',
            ...rates,
            why: 'People accepted only 40% of recommendations',
          },
        ],
        automation: { handled: 4, undone: 1, undo_rate: 0.25 },
        assistant: { answers: 4, model_answered: 3, fallback_rate: 0.25 },
        learned_rules: { applied: 3, decided: 2, accepted: 2, acceptance: 1 },
        findings: { hypotheses: 5, supported: 4, supported_with_citations: 4, citation_rate: 1 },
      },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Evaluation' }));
    expect(
      screen.getByText(
        'Accepted means a person approved the recommendation. Rejected decisions count separately. Samples under five are marked small.'
      )
    ).toBeInTheDocument();
    expect(await screen.findByText(/People accepted only 40%/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'By audit issue type' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Audit issue type' })).toBeInTheDocument();
    expect(screen.getByText(/for this audit issue type\./)).toBeInTheDocument();
    expect(screen.getByText('4 of 10 decisions')).toBeInTheDocument();
    expect(screen.getByText('1 of 2 decisions · small sample')).toBeInTheDocument();
    expect(screen.getByText('2 · small sample')).toBeInTheDocument();
    const undoneMetric = screen
      .getByText('Automatic approvals undone')
      .closest<HTMLElement>('.cc-kpi');
    expect(undoneMetric).not.toBeNull();
    expect(within(undoneMetric!).getByText('25%')).toBeInTheDocument();
    expect(
      within(undoneMetric!).getByText('1 of 4 cases returned to review before work started')
    ).toBeInTheDocument();
    expect(screen.getByText('2 of 2 decisions · small sample')).toBeInTheDocument();
    expect(screen.getByText('3 of 4 answers · small sample')).toBeInTheDocument();
    expect(screen.getByText('4 of 4 supported findings · small sample')).toBeInTheDocument();
    expect(screen.getByText('Nexus answered by the model')).toBeInTheDocument();
    expect(screen.getByText('Supported agent findings with citations')).toBeInTheDocument();
  });

  it('lets the reviewer retry evaluation after its history request fails', async () => {
    let attempts = 0;
    const evaluation = {
      days: 90,
      recommendations: {
        decisions: 1,
        approved: 1,
        rejected: 0,
        other: 0,
        agreement: 1,
        high_confidence_approved: null,
      },
      by_scenario: [],
      by_confidence: [],
      trend: [],
      needs_attention: [],
      automation: { handled: 0, undone: 0, undo_rate: 0 },
      assistant: { answers: 0, model_answered: 0, fallback_rate: null },
      learned_rules: { applied: 0, decided: 0, accepted: 0, acceptance: null },
      findings: { hypotheses: 0, supported: 0, supported_with_citations: 0, citation_rate: null },
    };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/evaluation': () =>
        attempts++ === 0 ? apiFailure('Temporary failure', 503) : evaluation,
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Evaluation' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the evaluation.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('1 of 1 decisions · small sample')).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it('keeps evaluation results aligned with the selected period when requests finish out of order', async () => {
    let resolveNinetyDays!: (value: unknown) => void;
    const ninetyDayResponse = new Promise<unknown>((resolve) => {
      resolveNinetyDays = resolve;
    });
    const evaluation = (decisions: number) => ({
      days: decisions === 10 ? 90 : 30,
      recommendations: {
        decisions,
        approved: 1,
        rejected: decisions - 1,
        other: 0,
        agreement: 1 / decisions,
        high_confidence_approved: null,
      },
      by_scenario: [],
      by_confidence: [],
      trend: [],
      needs_attention: [],
      automation: { handled: 0, undone: 0, undo_rate: 0 },
      assistant: { answers: 0, model_answered: 0, fallback_rate: null },
      learned_rules: { applied: 0, decided: 0, accepted: 0, acceptance: null },
      findings: { hypotheses: 0, supported: 0, supported_with_citations: 0, citation_rate: null },
    });
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/evaluation': (request = {}) =>
        request.params?.days === 90 ? ninetyDayResponse : evaluation(3),
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Evaluation' }));
    await waitFor(() => expect(calls('get', '/api/agent/evaluation')).toHaveLength(1));
    expect(await screen.findByText('Loading evaluation…')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '30 days' }));
    expect(await screen.findByText('1 of 3 decisions · small sample')).toBeInTheDocument();

    resolveNinetyDays(evaluation(10));
    await waitFor(() => expect(calls('get', '/api/agent/evaluation')).toHaveLength(2));
    expect(screen.getByText('1 of 3 decisions · small sample')).toBeInTheDocument();
    expect(screen.queryByText('1 of 10 decisions')).not.toBeInTheDocument();
  });

  it('labels evaluation metrics as historical when no model provider is configured now', async () => {
    const unconfigured = { ...config, llm_key_configured: false };
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': unconfigured,
      'GET /api/agent/evaluation': {
        days: 90,
        recommendations: {
          decisions: 4,
          approved: 2,
          rejected: 2,
          other: 0,
          agreement: 0.5,
          high_confidence_approved: null,
        },
        by_scenario: [],
        by_confidence: [],
        trend: [],
        needs_attention: [],
        automation: { handled: 0, undone: 0, undo_rate: 0 },
        assistant: { answers: 4, model_answered: 3, fallback_rate: 0.25 },
        learned_rules: { applied: 0, decided: 0, accepted: 0, acceptance: null },
        findings: { hypotheses: 0, supported: 0, supported_with_citations: 0, citation_rate: null },
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Evaluation' }));

    expect(
      await screen.findByText(
        'These results cover the selected period. AI assistance is unavailable now; earlier AI-assisted runs may still appear.'
      )
    ).toBeVisible();
    expect(screen.getByText('3 of 4 answers · small sample')).toBeVisible();
  });

  it('lets an IT Admin change a limit and saves only that change', async () => {
    await renderAs(<AgentsHub />, ME('it', 'it.one'), {
      'GET /api/agent/config': config,
      'PUT /api/agent/settings': { saved: true },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    const group = await screen.findByRole('group', { name: 'Domain specialists' });
    const box = within(group).getByLabelText(/Most specialists on one case/);
    await userEvent.clear(box);
    await userEvent.type(box, '2');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(calls('put', '/api/agent/settings').at(-1)?.[1]).toEqual({
        specialist_max_per_case: 2,
      })
    );
  });

  it('lets an IT Admin disable automatic duplicate resolution and change its daily cap', async () => {
    await renderAs(<AgentsHub />, ME('it', 'it.one'), {
      'GET /api/agent/config': config,
      'PUT /api/agent/settings': { saved: true },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    const group = await screen.findByRole('group', { name: 'Automatic duplicate handling' });
    const enabled = within(group).getByRole('checkbox', {
      name: 'Resolve exact duplicates automatically',
    });
    expect(enabled).toBeChecked();
    await userEvent.click(enabled);
    const cap = within(group).getByLabelText(/Most duplicate resolutions per day/);
    await userEvent.clear(cap);
    await userEvent.type(cap, '25');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(calls('put', '/api/agent/settings').at(-1)?.[1]).toEqual({
        act_duplicate_enabled: false,
        act_daily_cap: 25,
      })
    );
    expect(
      await screen.findByText('Agent settings saved and audited.', { exact: true })
    ).toHaveAttribute('role', 'status');
    expect(document.querySelector('.toast-stack .toast')).toBeNull();
  });

  it('keeps an agent setting editable and retryable when the save fails', async () => {
    let attempts = 0;
    await renderAs(<AgentsHub />, ME('admin', 'admin.one'), {
      'GET /api/agent/config': config,
      'PUT /api/agent/settings': () =>
        attempts++ === 0 ? apiFailure('Daily cap must be a whole number') : { saved: true },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    const group = await screen.findByRole('group', { name: 'Automatic duplicate handling' });
    const cap = within(group).getByLabelText(/Most duplicate resolutions per day/);
    await userEvent.clear(cap);
    await userEvent.type(cap, '25');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Daily cap must be a whole number')).toBeInTheDocument();
    expect(cap).toHaveValue(25);
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();

    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(
      await screen.findByText('Agent settings saved and audited.', { exact: true })
    ).toHaveAttribute('role', 'status');
    expect(document.querySelector('.toast-stack .toast.success')).toBeNull();
    expect(calls('put', '/api/agent/settings')).toHaveLength(2);
  });

  it('keeps agent settings read-only for Finance and Sales Auditor', async () => {
    const financeView = await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    expect(await screen.findByText('Only an IT Admin can change these settings.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument();

    // This test only needs to assert the same capability boundary for both read-only roles.
    financeView.unmount();
    const analystView = await renderAs(<AgentsHub />, ME('analyst'), {
      'GET /api/agent/config': config,
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    expect(await screen.findByText('Only an IT Admin can change these settings.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument();
    analystView.unmount();
  });

  it('lets IT Admins propose prompt changes', async () => {
    await renderAs(<AgentsHub />, ME('it', 'it.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
      'POST /api/agent/prompts/investigator_system/proposals': { proposal: { id: 'pending-it' } },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Prompts' }));
    const briefing = await screen.findByRole('article', { name: 'Investigation agent briefing' });
    expect(
      within(briefing).getByRole('button', {
        name: 'Propose a change to Investigation agent: standing instructions',
      })
    ).toBeVisible();
  });

  it('keeps prompt guidance read-only for Finance', async () => {
    await renderAs(<AgentsHub />, ME('finance'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Prompts' }));
    await screen.findByRole('article', { name: 'Investigation agent briefing' });
    expect(
      screen.queryByRole('button', {
        name: 'Propose a change to Investigation agent: standing instructions',
      })
    ).not.toBeInTheDocument();
  });

  const piece = (
    name: string,
    label: string,
    text: string,
    over: Record<string, unknown> = {}
  ) => ({
    ...summary,
    name,
    label,
    group: 'Investigation',
    placeholders: [],
    required: [],
    text,
    default: text,
    preview: text,
    ...over,
  });
  const prompts = () => [
    piece(
      'investigator_system',
      'Investigation agent: standing instructions',
      'Cite every record.',
      {
        modified: true,
        preview: 'Cite every record for a finance reviewer.',
      }
    ),
    piece('investigator_case', 'Investigation agent: the case it is given', 'Case {case_number}.', {
      placeholders: ['case_number'],
      required: ['case_number'],
    }),
    piece(
      'investigator_ontology',
      'Investigation agent: ontology context',
      'Ontology: {ontology_json}'
    ),
    piece(
      'investigator_assignment',
      'Investigation agent: assignment section',
      'Assignment:\n{assignment}'
    ),
    piece('specialist_assignment', 'Specialist: assignment', 'Role {label}. {instructions}'),
    piece('specialist.bank_treasury', 'Specialist: Bank and Treasury', 'Check bank postings.'),
    piece('specialist.tax_pricing', 'Specialist: Tax and pricing', 'Check tax rates.'),
    piece('lead_synthesis', 'Lead investigator: synthesis brief', 'Combine the reports.'),
    piece(
      'deferred_review_header',
      'Lead investigator: deferred co-review instructions',
      'Finish deferred reviews.'
    ),
    piece('assistant_system', 'Assistant: standing instructions', 'Explain the screen. {persona}'),
    piece('assistant_persona.analyst', 'Assistant: analyst lens', 'Emphasise evidence.'),
    summary,
    piece('narration', 'Narration: request', 'Explain {exception_label}.'),
  ];
  const proposal = (over: Record<string, unknown> = {}) => ({
    id: 'proposal-1',
    name: 'investigator_system',
    label: 'Investigation agent: standing instructions',
    kind: 'edit',
    text: 'Cite every record id.',
    preview: 'Cite every record id.',
    restore_version: null,
    base_version: 1,
    reason: 'Reviewers need record ids',
    status: 'Pending',
    proposed_by: 'admin.one',
    proposed_at: '2026-12-06T10:00:00Z',
    decided_by: null,
    decided_at: null,
    decision_note: null,
    resulting_version: null,
    ...over,
  });
  const openPrompts = async () => {
    await userEvent.click(await screen.findByRole('tab', { name: 'Prompts' }));
    return screen.findByRole('article', { name: 'Investigation agent briefing' });
  };

  it('shows what each agent reads, assembled in order and read-only', async () => {
    await renderAs(<AgentsHub />, ME('analyst', 'analyst.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
    });
    const doc = await openPrompts();
    const system = within(doc).getByRole('region', {
      name: 'Investigation agent: standing instructions',
    });
    expect(system).toHaveTextContent('Cite every record for a finance reviewer.');
    expect(system).toHaveTextContent('Also read by Domain specialists, Lead investigator.');
    expect(
      within(doc).getByRole('region', { name: 'Investigation agent: the case it is given' })
    ).toHaveTextContent('Case case number.');
    expect(within(doc).queryByRole('button', { name: /Propose a change/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Domain specialists/ }));
    const specialists = screen.getByRole('article', { name: 'Domain specialists briefing' });
    expect(
      within(specialists).getByRole('region', { name: 'Specialist: Bank and Treasury' })
    ).toHaveTextContent('Check bank postings.');
    await userEvent.selectOptions(
      within(specialists).getByRole('combobox'),
      'specialist.tax_pricing'
    );
    expect(
      within(specialists).getByRole('region', { name: 'Specialist: Tax and pricing' })
    ).toBeInTheDocument();
    expect(
      within(specialists).queryByRole('region', { name: 'Specialist: Bank and Treasury' })
    ).toBeNull();
  });

  it('submits a change to one piece for approval with a reason', async () => {
    let pending: unknown[] = [];
    await renderAs(<AgentsHub />, ME('it', 'admin.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': () => ({ prompts: prompts(), pending, recent: [] }),
      'POST /api/agent/prompts/investigator_system/proposals': () => {
        pending = [proposal()];
        return proposal();
      },
    });
    await openPrompts();
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Propose a change to Investigation agent: standing instructions',
      })
    );
    const box = screen.getByLabelText('Investigation agent: standing instructions text');
    await userEvent.clear(box);
    await userEvent.type(box, 'Cite every record id.');
    expect(screen.getByLabelText('Changes from the active version')).toHaveTextContent('id.');
    expect(
      screen.getByText(/Reaches Investigation agent, Domain specialists, Lead investigator/)
    ).toBeVisible();
    const submit = screen.getByRole('button', { name: 'Submit for approval' });
    expect(submit).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Reason for the change'),
      'Reviewers need record ids'
    );
    await userEvent.click(submit);
    await waitFor(() =>
      expect(calls('post', '/api/agent/prompts/investigator_system/proposals').at(-1)?.[1]).toEqual(
        {
          text: 'Cite every record id.',
          reason: 'Reviewers need record ids',
        }
      )
    );
    const review = await screen.findByRole('region', {
      name: 'Proposed change to Investigation agent: standing instructions',
    });
    expect(within(review).getByRole('button', { name: 'Withdraw' })).toBeEnabled();
    expect(within(review).queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
    const queue = screen.getByRole('region', { name: 'Prompt changes waiting for approval' });
    expect(queue).toHaveTextContent('Reviewers need record ids');
  });

  it('lets a second IT Admin approve a change from the queue, and requires a reason to reject', async () => {
    let pending: unknown[] = [
      proposal({ name: 'lead_synthesis', label: 'Lead investigator: synthesis brief' }),
    ];
    let recent: unknown[] = [];
    await renderAs(<AgentsHub />, ME('it', 'admin.two'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': () => ({ prompts: prompts(), pending, recent }),
      'POST /api/agent/prompts/proposals/proposal-1/approve': () => {
        recent = [
          proposal({
            name: 'lead_synthesis',
            label: 'Lead investigator: synthesis brief',
            status: 'Approved',
            decided_by: 'admin.two',
            decided_at: '2026-12-06T11:00:00Z',
          }),
        ];
        pending = [];
        return {};
      },
    });
    await openPrompts();
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Review the change to Lead investigator: synthesis brief',
      })
    );
    expect(screen.getByRole('article', { name: 'Lead investigator briefing' })).toBeInTheDocument();
    const review = screen.getByRole('region', {
      name: 'Proposed change to Lead investigator: synthesis brief',
    });
    await userEvent.click(within(review).getByRole('button', { name: 'Reject' }));
    expect(within(review).getByRole('button', { name: 'Reject change' })).toBeDisabled();
    await userEvent.click(within(review).getByRole('button', { name: 'Cancel' }));
    await userEvent.click(within(review).getByRole('button', { name: 'Approve and activate' }));
    await waitFor(() =>
      expect(calls('post', '/api/agent/prompts/proposals/proposal-1/approve')).toHaveLength(1)
    );
    const decisions = await screen.findByRole('region', { name: 'Recent decisions' });
    await waitFor(() => expect(decisions).toHaveTextContent('approved by admin.two'));
    expect(screen.queryByRole('region', { name: /Proposed change to/ })).not.toBeInTheDocument();
  });

  it('proposes restoring an earlier version from the history panel', async () => {
    await renderAs(<AgentsHub />, ME('it', 'admin.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
      'GET /api/agent/prompts/investigator_system': {
        ...prompts()[0],
        active_version: 2,
        history: [version(2, 'Cite every record.', true), version(1, 'Cite records.', false)],
        proposals: [],
      },
      'POST /api/agent/prompts/investigator_system/proposals/restore': proposal({
        kind: 'restore',
      }),
    });
    await openPrompts();
    await userEvent.click(
      screen.getByRole('button', { name: 'History of Investigation agent: standing instructions' })
    );
    const panel = await screen.findByRole('region', { name: 'Version history' });
    await userEvent.click(await within(panel).findByRole('button', { name: 'View v1' }));
    expect(within(panel).getByLabelText('Text of version 1')).toHaveTextContent('Cite records.');
    await userEvent.click(within(panel).getByRole('button', { name: 'Propose restoring v1' }));
    await userEvent.type(
      within(panel).getByLabelText('Reason to restore v1'),
      'The shorter wording was clearer'
    );
    await userEvent.click(within(panel).getByRole('button', { name: 'Submit for approval' }));
    await waitFor(() =>
      expect(
        calls('post', '/api/agent/prompts/investigator_system/proposals/restore').at(-1)?.[1]
      ).toEqual({
        version: 1,
        reason: 'The shorter wording was clearer',
      })
    );
  });

  it('explains that prompt edits do not change audit rules or source checks', async () => {
    await renderAs(<AgentsHub />, ME('it', 'admin.one'), {
      'GET /api/agent/config': { ...config, llm_key_configured: false },
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Prompts' }));
    expect(await screen.findByRole('note')).toHaveTextContent(
      'Prompt versions guide AI-generated case explanations. Audit rules and source checks run independently and are not changed by prompts.'
    );
  });

  it('blocks a proposal that removes an input required by the agent', async () => {
    await renderAs(<AgentsHub />, ME('it', 'admin.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': { prompts: prompts(), pending: [], recent: [] },
    });
    await openPrompts();
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Propose a change to Investigation agent: the case it is given',
      })
    );
    const box = screen.getByLabelText('Investigation agent: the case it is given text');
    await userEvent.clear(box);
    await userEvent.type(box, 'A case.');
    await userEvent.type(screen.getByLabelText('Reason for the change'), 'Shorter wording please');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Keep required placeholders in the prompt: {case_number}.'
    );
    expect(box).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('button', { name: 'Submit for approval' })).toBeDisabled();
    fireEvent.change(box, { target: { value: 'A case: {case_number}.' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for approval' })).toBeEnabled();
  });

  it('retries when the prompts cannot be loaded', async () => {
    let attempts = 0;
    await renderAs(<AgentsHub />, ME('it', 'admin.one'), {
      'GET /api/agent/config': config,
      'GET /api/agent/prompts': () =>
        ++attempts === 1
          ? apiFailure('temporary failure', 503)
          : { prompts: prompts(), pending: [], recent: [] },
    });
    await userEvent.click(await screen.findByRole('tab', { name: 'Prompts' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the agent prompts.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(
      await screen.findByRole('article', { name: 'Investigation agent briefing' })
    ).toBeInTheDocument();
  });
});
