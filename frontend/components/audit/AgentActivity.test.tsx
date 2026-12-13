import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { AgentActivityView as ActivityPage } from '@/components/audit/AgentActivity';
import { calls, ME, renderAs } from '@/test/utils';

const EVENT = {
  id: 'run-1',
  seq: 11,
  created_at: '2026-11-30T12:00:00Z',
  event_type: 'RECONCILIATION_RUN_COMPLETED',
  actor: 'reconciliation-engine',
  object_type: 'ReconciliationRun',
  object_id: 'run-1',
  case_id: null,
  description:
    'Source and sales reconciliation completed: 1 transaction(s), 0 matched pair(s), 1 case(s) created',
  after: {
    business_date: '2026-11-30',
    store_ids: ['S1'],
    transactions_examined: 1,
    unmatched_transactions_by_source: { POS: 1 },
    matched_pairs: 0,
    exceptions: { BALANCING_VARIANCE: 1 },
    cases_created: 1,
  },
};

describe('Agent Activity reconciliation run details', () => {
  it('loads the Assistant activity group from a deep link', async () => {
    window.history.replaceState(null, '', '/audit?tab=agents&agent=assistant');
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [{ ...EVENT, actor: 'nimbus-assistant', event_type: 'CHAT_RUN' }],
        next_before_seq: null,
        has_more: false,
      },
    });

    expect(await screen.findByRole('combobox', { name: 'Who' })).toHaveValue('assistant');
    expect(await screen.findByText(EVENT.description)).toBeInTheDocument();
    expect(calls('get', '/api/audit/activity/page')[0][1]).toMatchObject({
      params: expect.objectContaining({ agent: 'assistant' }),
    });
    window.history.replaceState(null, '', '/');
  });

  it('filters specialist activity and presents the generic Product agent name', async () => {
    const specialistEvent = {
      ...EVENT,
      id: 'product-agent-run',
      event_type: 'SPECIALIST_RUN_COMPLETED',
      actor: 'specialist:item_master',
      description: 'Product checks completed',
    };
    const user = userEvent.setup();
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [specialistEvent],
        next_before_seq: null,
        has_more: false,
      },
    });

    const row = await screen.findByText('Product checks completed');
    expect(row.closest('tr')).toHaveTextContent('Product agent');
    expect(row.closest('tr')).not.toHaveTextContent('item master');

    await user.selectOptions(screen.getByRole('combobox', { name: 'Who' }), 'specialists');
    await waitFor(() => expect(calls('get', '/api/audit/activity/page')).toHaveLength(2));
    expect(calls('get', '/api/audit/activity/page')[1][1]).toMatchObject({
      params: expect.objectContaining({ agent: 'specialists' }),
    });
  });

  it('shows each investigation lookup, its filters, outcome, and rejected citation IDs', async () => {
    const investigationEvent = {
      ...EVENT,
      id: 'investigation-run-1',
      event_type: 'AGENT_RUN',
      case_id: 'case-activity',
      actor: 'investigation-agent',
      description: 'Investigation agent run',
      after: {
        model: 'test-model',
        via: 'agent runtime',
        input_tokens: 250,
        output_tokens: 90,
        cost_usd: 0.004,
        tool_calls: [
          {
            tool: 'lookup_item_catalog',
            args: { product_id: 'SKU-17', business_date: '2026-11-30' },
            status: 'completed',
            records_returned: 0,
          },
          {
            tool: 'list_transaction_details',
            args: { transaction_id: 'TX-5001' },
            status: 'failed',
            error: 'DatabaseUnavailable',
          },
          {
            tool: 'lookup_register_cashier_references',
            input_summary: 'Case store and business date; no additional filters',
            status: 'completed',
            records_returned: '1',
          },
        ],
        result: {
          summary: 'The product reference is missing; transaction detail lookup failed.',
          hypotheses: [
            {
              cause: 'Missing product reference',
              verdict: 'inconclusive',
              cited_ids: ['SOURCE-1'],
              reasoning: 'The product lookup returned no matching record.',
            },
          ],
          rejected_citations: ['GHOST-9'],
        },
      },
    };
    const user = userEvent.setup();
    await renderAs(
      <ActivityPage />,
      ME('viewer', 'tester', {
        screens: [
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Workspace',
            allowed: true,
            roles: ['Auditor'],
          },
        ],
      }),
      {
        'GET /api/agent/config': {
          settings: { investigator_enabled: true },
          llm_key_configured: true,
        },
        'GET /api/me/saved-views/activity': { views: [] },
        'GET /api/audit/activity/page': {
          items: [investigationEvent],
          next_before_seq: null,
          has_more: false,
        },
      }
    );

    const eventRow = (await screen.findByText('Investigation agent run')).closest('tr');
    expect(eventRow).toBeTruthy();
    await user.click(eventRow!);

    expect(
      await screen.findByText('The product reference is missing; transaction detail lookup failed.')
    ).toBeVisible();
    expect(screen.getByText('Unverified possibility: Missing product reference')).toBeVisible();
    expect(screen.getByText('Evidence IDs:')).toBeVisible();
    expect(screen.getByText('SOURCE-1')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review case evidence' })).toHaveAttribute(
      'href',
      '/cases/case-activity#records'
    );
    const toolSteps = screen.getByRole('region', { name: 'Agent tool steps' });
    expect(within(toolSteps).getByText('Product table lookup')).toBeVisible();
    expect(
      within(toolSteps).getByText(/Product ID: SKU-17 · Business date: 2026-11-30/)
    ).toBeVisible();
    expect(within(toolSteps).getByText(/0 records/)).toBeVisible();
    expect(within(toolSteps).getByText('List transaction details')).toBeVisible();
    expect(within(toolSteps).getByText(/Transaction ID: TX-5001/)).toBeVisible();
    expect(within(toolSteps).getByText('Failed')).toBeVisible();
    expect(within(toolSteps).getByText('Failed')).not.toHaveAttribute('title');
    expect(within(toolSteps).getByText(/No result returned/)).toBeVisible();
    const singleRecordRow = within(toolSteps)
      .getByText('Lookup register cashier references')
      .closest('tr');
    expect(singleRecordRow).toHaveTextContent('Completed · 1 record');
    expect(singleRecordRow).not.toHaveTextContent('1 records');
    expect(screen.getByRole('note')).toHaveTextContent(
      /Rejected citations: GHOST-9.*not returned by the recorded evidence lookups/
    );
    expect(
      screen.getByText(/Model test-model via agent runtime · 340 tokens · \$0\.004/)
    ).toBeVisible();
  });

  it('explains a failed investigation run and distinguishes it from successful evidence lookups', async () => {
    const failedRun = {
      ...EVENT,
      id: 'investigation-run-failed',
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Investigation agent run failed',
      after: {
        failure_code: 'provider_unavailable',
        failure_summary:
          'Agent provider returned a service error (HTTP 503); no findings were returned.',
        tool_calls: [
          {
            tool: 'list_transactions',
            input_summary: 'Store: S1',
            status: 'completed',
            records_returned: 3,
          },
        ],
        result: null,
      },
    };
    const user = userEvent.setup();
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': {
        settings: { investigator_enabled: true },
        llm_key_configured: true,
      },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [failedRun],
        next_before_seq: null,
        has_more: false,
      },
    });

    const eventRow = (
      await screen.findByText('Investigation agent run failed · Provider unavailable')
    ).closest('tr');
    expect(eventRow).toBeTruthy();
    expect(eventRow).toHaveTextContent('Provider unavailable');
    const attention = screen.getByRole('button', { name: /Needs attention/ });
    expect(attention).toHaveTextContent('1');
    expect(attention).toHaveTextContent('Failures and rejections');
    await user.click(attention);
    expect(attention).toHaveAttribute('aria-pressed', 'true');
    const visibleFailureRow = (
      await screen.findByText('Investigation agent run failed · Provider unavailable')
    ).closest('tr');
    expect(visibleFailureRow).toBeVisible();
    await user.click(visibleFailureRow!);
    expect(
      await screen.findByText(
        /Run failed: Agent provider returned a service error \(HTTP 503\); no findings were returned\./
      )
    ).toBeVisible();
    const toolSteps = screen.getByRole('region', { name: 'Agent tool steps' });
    expect(within(toolSteps).getByText('Completed')).toBeVisible();
    expect(within(toolSteps).getByText(/3 records/)).toBeVisible();
    expect(screen.queryByText('Evidence checks recorded')).not.toBeInTheDocument();
  });

  it('shows a readable failure when the investigator failed before any evidence lookup', async () => {
    const failedRun = {
      ...EVENT,
      id: 'investigation-run-before-tools',
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Investigation agent run failed',
      after: {
        failure_code: 'provider_auth',
        failure_summary:
          'Agent provider authorization failed (HTTP 401); no findings were returned.',
        tool_calls: [],
        result: null,
      },
    };
    const user = userEvent.setup();
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': {
        settings: { investigator_enabled: true },
        llm_key_configured: true,
      },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [failedRun],
        next_before_seq: null,
        has_more: false,
      },
    });

    const eventRow = (
      await screen.findByText('Investigation agent run failed · Provider authorization failed')
    ).closest('tr');
    expect(eventRow).toBeTruthy();
    await user.click(eventRow!);
    expect(
      await screen.findByText(
        /Run failed: Agent provider authorization failed \(HTTP 401\); no findings were returned\./
      )
    ).toBeVisible();
    expect(screen.getByRole('note')).toHaveTextContent(
      'No evidence lookups completed before this failure.'
    );
    expect(screen.queryByText('Evidence checks recorded')).not.toBeInTheDocument();
  });

  it('states when a saved scenario log does not include tool inputs or result counts', async () => {
    const user = userEvent.setup();
    const savedRun = {
      ...EVENT,
      id: 'saved-agent-run',
      case_id: 'saved-case',
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Saved agent run',
      after: {
        result: { summary: 'The transaction was unavailable.', hypotheses: [] },
        tool_calls: [{ tool: 'list_transactions', status: 'completed', records_returned: null }],
      },
    };
    await renderAs(
      <ActivityPage />,
      ME('viewer', 'tester', {
        screens: [
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Workspace',
            allowed: true,
            roles: ['Auditor'],
          },
        ],
      }),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        'GET /api/me/saved-views/activity': { views: [] },
        'GET /api/audit/activity/page': {
          items: [savedRun],
          next_before_seq: null,
          has_more: false,
        },
      }
    );
    await user.click((await screen.findByText('Saved agent run')).closest('tr')!);

    const toolSteps = await screen.findByRole('region', { name: 'Agent tool steps' });
    expect(within(toolSteps).getByText('Input details not recorded')).toBeVisible();
    expect(within(toolSteps).getByText(/Count not recorded/)).toBeVisible();
    expect(within(toolSteps).getByRole('note')).toHaveTextContent(
      /This saved run is missing lookup inputs, status, or result counts/
    );
    expect(within(toolSteps).getByRole('link', { name: 'Open case to rerun' })).toHaveAttribute(
      'href',
      '/cases/saved-case'
    );
  });

  it('does not claim evidence checks ran when a completed agent run has no recorded lookups', async () => {
    const user = userEvent.setup();
    const run = {
      ...EVENT,
      id: 'investigation-run-no-lookups',
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Investigation agent run completed',
      after: { result: { hypotheses: [] }, tool_calls: [] },
    };
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: true } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [run],
        next_before_seq: null,
        has_more: false,
      },
    });

    const eventRow = (await screen.findByText('Investigation agent run completed')).closest('tr');
    expect(eventRow).toBeTruthy();
    await user.click(eventRow!);
    expect(await screen.findByRole('note')).toHaveTextContent(
      'No evidence lookups were recorded for this run.'
    );
    expect(screen.queryByText('Evidence checks recorded')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Agent tool steps' })).not.toBeInTheDocument();
  });

  it('does not label a lookup with an unknown recorded status as completed', async () => {
    const user = userEvent.setup();
    const run = {
      ...EVENT,
      id: 'investigation-run-unknown-tool-status',
      event_type: 'AGENT_RUN',
      actor: 'investigation-agent',
      description: 'Investigation agent run',
      after: {
        result: { summary: 'A result was returned.' },
        tool_calls: [
          {
            tool: 'list_transactions',
            input_summary: 'Store: S1',
            status: 'unknown',
            records_returned: 0,
          },
        ],
      },
    };
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: true } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [run],
        next_before_seq: null,
        has_more: false,
      },
    });

    await user.click((await screen.findByText('Investigation agent run')).closest('tr')!);
    const toolSteps = await screen.findByRole('region', { name: 'Agent tool steps' });
    expect(within(toolSteps).getByText('Status not recorded')).toBeVisible();
    expect(within(toolSteps).queryByText('Completed')).not.toBeInTheDocument();
    expect(within(toolSteps).getByRole('note')).toHaveTextContent(
      'This saved run is missing lookup inputs, status, or result counts, so a reviewer cannot fully verify its checks.'
    );
  });

  it('makes a missing agent trace visible and states that its work cannot be verified', async () => {
    const user = userEvent.setup();
    const event = {
      ...EVENT,
      id: 'investigation-completed-without-trace',
      event_type: 'INVESTIGATION_COMPLETED',
      actor: 'investigation-agent',
      description: 'Investigation completed',
      after: undefined,
    };
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: true } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [event],
        next_before_seq: null,
        has_more: false,
      },
    });

    const eventRow = (await screen.findAllByText('Investigation completed'))[0].closest('tr');
    expect(eventRow).toBeTruthy();
    expect(eventRow).toHaveClass('ac-row');
    await user.click(eventRow!);
    expect(await screen.findByRole('note')).toHaveTextContent(
      'No run detail was retained for this event; evidence lookups and findings cannot be verified from this activity record.'
    );
  });

  it('describes a legacy evidence disposition as an unresolved source-data gap', async () => {
    const event = {
      ...EVENT,
      id: 'legacy-evidence-disposition',
      event_type: 'INVESTIGATION_COMPLETED',
      actor: 'investigation-agent',
      description:
        'Investigation INV-57102046 produced Request Evidence recommendation (ontology-v1.0)',
    };
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: true } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [event],
        next_before_seq: null,
        has_more: false,
      },
    });

    expect(
      await screen.findByText(
        'Saved recommendation: matching source data is needed to confirm the cause.'
      )
    ).toBeVisible();
    expect(screen.queryByText(/Request Evidence|source records for retrieval/i)).toBeNull();
  });

  it('shows a skipped evidence lookup as skipped without a missing-count warning', async () => {
    const user = userEvent.setup();
    const fallback = {
      ...EVENT,
      id: 'evidence-fallback',
      event_type: 'AGENT_EVIDENCE_FALLBACK',
      actor: 'evidence-validation-fallback',
      description: 'Read-only evidence pass',
      case_id: 'fallback-case',
      after: {
        summary:
          'The Product snapshot has no matching code. Sale-date validity remains unverified; keep the existing human review open.',
        tool_calls: [
          {
            tool: 'lookup_item_catalog',
            input_summary: 'Skipped: no scoped transaction records were returned.',
            status: 'not_applicable',
            records_returned: null,
          },
        ],
      },
    };
    await renderAs(
      <ActivityPage />,
      ME('viewer', 'tester', {
        screens: [
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Workspace',
            allowed: true,
            roles: ['Auditor'],
          },
        ],
      }),
      {
        'GET /api/agent/config': { settings: { investigator_enabled: false } },
        'GET /api/me/saved-views/activity': { views: [] },
        'GET /api/audit/activity/page': {
          items: [fallback],
          next_before_seq: null,
          has_more: false,
        },
      }
    );
    const eventRow = (
      await screen.findByText('Read-only lookups after an incomplete earlier trace.')
    ).closest('tr')!;
    expect(within(eventRow).getByText('Evidence recheck')).toBeVisible();
    expect(within(eventRow).getByText('Evidence recheck agent')).toBeVisible();
    await user.click(eventRow);

    const toolSteps = await screen.findByRole('region', { name: 'Agent tool steps' });
    expect(
      screen.getByText(
        'The Product snapshot has no matching code. Sale-date validity remains unverified; keep the existing human review open.'
      )
    ).toBeVisible();
    expect(within(toolSteps).getByText('Skipped')).toBeVisible();
    expect(within(toolSteps).getByText(/Lookup not run/)).toBeVisible();
    expect(within(toolSteps).queryByRole('note')).not.toBeInTheDocument();
  });

  it('keeps the append-only activity trail read-only', async () => {
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': {
        items: [EVENT],
        next_before_seq: null,
        has_more: false,
      },
    });

    expect(
      await screen.findByText(/Source and sales reconciliation completed/)
    ).toBeInTheDocument();
    expect(screen.getByText(/read-only audit trail/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /clear all activity/i })).not.toBeInTheDocument();
    expect(calls('delete', '/api/audit/activity')).toHaveLength(0);
  });

  it('hides results from the previous filter while the next activity page loads', async () => {
    let finish!: (value: unknown) => void;
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': (config) => {
        if (config?.params?.agent === 'reconciliation')
          return new Promise((resolve) => {
            finish = resolve;
          });
        return { items: [EVENT], next_before_seq: null, has_more: false };
      },
    });

    expect(
      await screen.findByText(/Source and sales reconciliation completed/)
    ).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Who' }), 'reconciliation');
    expect(await screen.findByRole('status', { name: 'Loading activity' })).toBeInTheDocument();
    expect(screen.queryByText(/Source and sales reconciliation completed/)).not.toBeInTheDocument();

    finish({ items: [], next_before_seq: null, has_more: false });
    expect(await screen.findByText('No activity')).toBeInTheDocument();
  });

  it('filters to reconciliation runs and exposes source counts in the expanded audit detail', async () => {
    const user = userEvent.setup();
    await renderAs(<ActivityPage />, undefined, {
      'GET /api/agent/config': { settings: { investigator_enabled: false } },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': { items: [EVENT], next_before_seq: null, has_more: false },
    });

    expect(
      await screen.findByText(/Source and sales reconciliation completed/)
    ).toBeInTheDocument();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Who' }), 'reconciliation');
    await waitFor(() => expect(calls('get', '/api/audit/activity/page')).toHaveLength(2));

    const row = screen.getByText(/Source and sales reconciliation completed/).closest('tr');
    expect(row).toBeTruthy();
    await user.click(row!);

    expect(await screen.findByText('Unmatched transactions by source')).toBeInTheDocument();
    const sourceLabel = screen.getByText('POS');
    expect(sourceLabel.nextElementSibling).toHaveTextContent('1');
    expect(screen.getByText('Balancing variance')).toBeInTheDocument();
  });
});
