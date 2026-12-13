import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { SettingsView } from '@/components/settings/SettingsView';
import { ThemeProvider } from '@/lib/ThemeContext';
import { ME, calls, renderAs } from '@/test/utils';

const routes = (
  unitOfWork: 'Transaction' | 'Store Day' = 'Store Day',
  missingRequiredTotal = false
) => ({
  'GET /api/system-options/package': {
    format: 'zetsa.system-options',
    version: 1,
    options: {
      export_unit_of_work: unitOfWork,
      store_days_worked_in_order: false,
      max_backdated_transaction_days: null,
      duplicate_missing_transaction_checks: true,
      automatic_audit_after_import: false,
      automatic_store_day_close: true,
      card_security_level: 'Restricted Access',
      card_number_mask: '•',
      fuel_items_included: true,
      fuel_department: null,
      inventory_reservation_for_layaway: true,
      inventory_reservation_from_sim: false,
      transaction_number_appended_with_workstation_id: false,
      partner_id_unique_across_types: false,
      default_chain: 'CHAIN-7',
      balancing_level: 'Store',
      sastdycr_commit_interval: 1,
    },
  },
  'GET /api/ingest/profiles': [],
  'GET /api/ontology/integration/status': {
    configured: false,
    source: 'local',
    last_error: null,
    approved_rule_codes: [],
    expected_rule_codes: [],
  },
  'GET /api/production-readiness': { ready: false, checks: [], sources: [], next_inputs: [] },
  'GET /api/reconciliation/policy': {
    amount_tolerance: '0',
    amount_tolerance_currency: 'USD',
    settlement_day_tolerance: 0,
    duplicate_lookback_days: 0,
    allow_cross_store_returns: false,
    gap_min_count: 10,
    gap_share: '0.1',
    source: 'default',
    updated_by: null,
  },
  'GET /api/system-options/export-unit-of-work': {
    unit_of_work: unitOfWork,
    updated_by: null,
  },
  'GET /api/system-options/backdated-transaction-limit': {
    max_days: null,
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/default-chain': {
    chain_id: 'CHAIN-7',
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/duplicate-missing-transaction-checks': {
    enabled: true,
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/partner-id-unique-across-types': {
    enabled: false,
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/audit-after-import': {
    enabled: false,
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/card-security': {
    security_level: 'Restricted Access',
    updated_by: null,
    updated_at: null,
  },
  'GET /api/system-options/card-number-mask': {
    mask_character: '•',
    updated_by: null,
    updated_at: null,
  },
  'GET /api/ingest/shopify/status': {
    connector: 'Shopify',
    status: 'no_syncs',
    last_sync_timestamp: null,
    quarantined_records: 0,
    hours_since_last_sync: null,
  },
  'GET /api/ach/transfer-configuration': {
    revision: 2,
    enabled: false,
    configured: true,
    originator_name: 'Retail Co',
    originator_id: '1234567890',
    banks: [
      {
        store_id: 'S1',
        bank_id: 'B1',
        bank_name: 'Main Bank',
        consolidating_account: 'C1',
        partner_country: 'US',
        partner_currency: 'USD',
        rdfi_account_type: 'Checking',
      },
    ],
  },
  'PUT /api/ach/transfer-configuration': ({ data }: { data: unknown }) => data,
  'PUT /api/system-options/export-unit-of-work': ({ data }: { data: unknown }) => data,
  'PUT /api/system-options/partner-id-unique-across-types': ({ data }: { data: unknown }) => data,
  'PUT /api/system-options/default-chain': ({ data }: { data: unknown }) => data,
  'PUT /api/reconciliation/policy': ({ data }: { data: unknown }) => data,
  'POST /api/system-options/package/preview': ({ data }: { data: { package: unknown } }) => ({
    valid: !missingRequiredTotal,
    preview_token: 'a'.repeat(64),
    changed: true,
    current: { balancing_level: 'Store' },
    proposed: (data.package as { options: unknown }).options,
    changes: [
      {
        key: 'balancing_level',
        label: 'System balancing level',
        current: 'Store',
        proposed: 'Cashier',
      },
    ],
    errors: missingRequiredTotal
      ? [
          {
            message:
              'An effective active OVRSHT_B total is required before using Register or Cashier system balancing.',
          },
        ]
      : [],
  }),
  'POST /api/system-options/package/apply': ({ data }: { data: { package: unknown } }) => ({
    changed: true,
    options: (data.package as { options: unknown }).options,
  }),
  'POST /api/ontology/integration/refresh': {
    configured: true,
    source: 'ontology-integration',
    last_error: null,
    approved_rule_codes: ['NSA-CLOSE-ELIGIBILITY'],
    expected_rule_codes: ['NSA-CLOSE-ELIGIBILITY'],
  },
});

async function openExportSettings(
  role: string,
  unitOfWork: 'Transaction' | 'Store Day' = 'Store Day',
  missingRequiredTotal = false
) {
  await renderAs(
    <ThemeProvider>
      <SettingsView scope="integrations" />
    </ThemeProvider>,
    ME(role),
    routes(unitOfWork, missingRequiredTotal)
  );
  await userEvent.click(await screen.findByRole('tab', { name: 'Audit & exports' }));
}

it('shows Finance the policy status without offering the IT-only refresh action', async () => {
  await renderAs(
    <ThemeProvider>
      <SettingsView scope="integrations" />
    </ThemeProvider>,
    ME('finance'),
    routes()
  );

  expect(await screen.findByText('Ontology policy')).toBeInTheDocument();
  expect(await screen.findByText('Approved rules loaded')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Refresh approved policy' })).not.toBeInTheDocument();
  expect(screen.getByText('Only an IT Admin can refresh the approved policy.')).toBeInTheDocument();
});

it('lets IT refresh the approved policy from Connections', async () => {
  await renderAs(
    <ThemeProvider>
      <SettingsView scope="integrations" />
    </ThemeProvider>,
    ME('it'),
    routes()
  );

  await userEvent.click(await screen.findByRole('button', { name: 'Refresh approved policy' }));
  await waitFor(() => expect(calls('post', '/api/ontology/integration/refresh')).toHaveLength(1));
});

it('lets IT enable audited Partner ID uniqueness across partner types', async () => {
  await openExportSettings('it');
  await userEvent.click(await screen.findByRole('tab', { name: 'Import policy' }));
  await userEvent.click(screen.getByRole('checkbox', { name: 'Require unique partner IDs' }));
  await userEvent.click(screen.getByRole('button', { name: 'Save Partner ID rule' }));
  await waitFor(() =>
    expect(calls('put', '/api/system-options/partner-id-unique-across-types')).toHaveLength(1)
  );
  expect(calls('put', '/api/system-options/partner-id-unique-across-types')[0][1]).toEqual({
    enabled: true,
  });
});

it('lets IT maintain the default sales chain used for new transactions', async () => {
  await openExportSettings('it');
  await userEvent.click(await screen.findByRole('tab', { name: 'Import policy' }));
  expect(await screen.findByLabelText(/Chain ID/)).toHaveValue('CHAIN-7');
  await userEvent.clear(screen.getByLabelText(/Chain ID/));
  await userEvent.type(screen.getByLabelText(/Chain ID/), 'CHAIN-9');
  await userEvent.click(screen.getByRole('button', { name: 'Save default chain' }));
  await waitFor(() => expect(calls('put', '/api/system-options/default-chain')).toHaveLength(1));
  expect(calls('put', '/api/system-options/default-chain')[0][1]).toEqual({
    chain_id: 'CHAIN-9',
  });
});

it('lets IT review and promote the system balancing level', async () => {
  await openExportSettings('it');
  await userEvent.click(await screen.findByRole('tab', { name: 'Import policy' }));
  const selector = await screen.findByLabelText('System balancing level');
  expect(
    screen.getByText(/Store balancing requires the configured OVRSHT_S total/)
  ).toBeInTheDocument();
  await userEvent.selectOptions(selector, 'Cashier');
  expect(
    screen.getByText(/Cashier balancing also requires an active, system-required OVRSHT_B total/)
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Review balancing level' }));
  await waitFor(() => expect(calls('post', '/api/system-options/package/preview')).toHaveLength(1));
  expect(screen.getByText('System balancing level', { selector: 'td' })).toBeTruthy();
  await userEvent.type(screen.getByLabelText('Reason for promotion'), 'Set cashier balancing');
  await userEvent.click(screen.getByRole('button', { name: 'Apply system options' }));
  await waitFor(() => expect(calls('post', '/api/system-options/package/apply')).toHaveLength(1));
  expect(calls('post', '/api/system-options/package/apply')[0][1]).toMatchObject({
    package: { options: { balancing_level: 'Cashier' } },
    reason: 'Set cashier balancing',
  });
});

it('explains the missing OVRSHT_B dependency and blocks promotion for register balancing', async () => {
  await openExportSettings('it', 'Store Day', true);
  await userEvent.click(await screen.findByRole('tab', { name: 'Import policy' }));
  await userEvent.selectOptions(await screen.findByLabelText('System balancing level'), 'Register');
  await userEvent.click(screen.getByRole('button', { name: 'Review balancing level' }));

  expect(
    await screen.findByText(
      'An effective active OVRSHT_B total is required before using Register or Cashier system balancing.'
    )
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Apply system options' })).toBeDisabled();
});

it('lets IT configure the expected Store Day commit interval through reviewed promotion', async () => {
  await openExportSettings('it');
  await userEvent.click(await screen.findByRole('tab', { name: 'Import policy' }));
  const interval = await screen.findByLabelText('Expected Store Day commit interval');
  expect(interval).toHaveValue(1);
  await userEvent.clear(interval);
  await userEvent.type(interval, '25');
  await userEvent.click(screen.getByRole('button', { name: 'Review commit interval' }));
  await waitFor(() => expect(calls('post', '/api/system-options/package/preview')).toHaveLength(1));
  expect(calls('post', '/api/system-options/package/preview')[0][1]).toMatchObject({
    package: { options: { sastdycr_commit_interval: 25 } },
  });
  await userEvent.type(
    screen.getByLabelText('Reason for promotion'),
    'Match source commit interval'
  );
  await userEvent.click(screen.getByRole('button', { name: 'Apply system options' }));
  await waitFor(() => expect(calls('post', '/api/system-options/package/apply')).toHaveLength(1));
  expect(calls('post', '/api/system-options/package/apply')[0][1]).toMatchObject({
    package: { options: { sastdycr_commit_interval: 25 } },
    reason: 'Match source commit interval',
  });
});

describe('SettingsView export processing option', () => {
  it('shows the saved unit and lets IT save the other processing mode', async () => {
    await openExportSettings('it');

    expect(screen.getByLabelText('Processing unit')).toHaveValue('Store Day');
    await userEvent.selectOptions(screen.getByLabelText('Processing unit'), 'Transaction');
    await userEvent.click(screen.getByRole('button', { name: 'Save export processing' }));

    await waitFor(() =>
      expect(calls('put', '/api/system-options/export-unit-of-work')).toHaveLength(1)
    );
    expect(calls('put', '/api/system-options/export-unit-of-work')[0][1]).toEqual({
      unit_of_work: 'Transaction',
      updated_by: null,
    });
  });

  it('keeps the setting readable but makes saving unavailable to Finance', async () => {
    await openExportSettings('finance', 'Transaction');

    expect(screen.getByLabelText('Processing unit')).toHaveValue('Transaction');
    expect(screen.getByRole('button', { name: 'Save export processing' })).toBeDisabled();
    expect(screen.getByText('Only IT or admin can change this setting.')).toBeInTheDocument();
  });
});

describe('SettingsView duplicate comparison window', () => {
  it('lets Finance configure, explain, and save the historical duplicate lookback', async () => {
    await renderAs(
      <ThemeProvider>
        <SettingsView scope="integrations" />
      </ThemeProvider>,
      ME('finance'),
      routes()
    );
    await userEvent.click(await screen.findByRole('tab', { name: 'Matching tolerance' }));

    const lookback = await screen.findByLabelText(/Duplicate lookback days/);
    expect(lookback).toHaveValue(0);
    expect(
      screen.getByText(/Up to 365 days compares exact POS sale details with earlier sales/)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Only a unique exact reference from the same source system links/)
    ).toBeInTheDocument();
    await userEvent.clear(lookback);
    await userEvent.type(lookback, '14');
    await userEvent.type(
      screen.getByLabelText(/Reason for change/),
      'Review duplicates over two weeks'
    );
    const crossStore = screen.getByRole('checkbox', { name: /Allow cross-Store return matching/ });
    expect(crossStore).not.toBeChecked();
    await userEvent.click(crossStore);
    await userEvent.click(screen.getByRole('button', { name: 'Save policy' }));

    await waitFor(() => expect(calls('put', '/api/reconciliation/policy')).toHaveLength(1));
    expect(calls('put', '/api/reconciliation/policy')[0][1]).toMatchObject({
      duplicate_lookback_days: 14,
      allow_cross_store_returns: true,
      reason: 'Review duplicates over two weeks',
    });
    expect(await screen.findByText('Reconciliation policy saved.')).toBeInTheDocument();
  });

  it('keeps policy values readable but prevents IT from editing Finance-owned thresholds', async () => {
    await renderAs(
      <ThemeProvider>
        <SettingsView scope="integrations" />
      </ThemeProvider>,
      ME('it'),
      routes()
    );
    await userEvent.click(await screen.findByRole('tab', { name: 'Matching tolerance' }));

    expect(await screen.findByLabelText(/Duplicate lookback days/)).toBeDisabled();
    expect(screen.getByLabelText(/Reason for change/)).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /Allow cross-Store return matching/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save policy' })).toBeDisabled();
    expect(screen.getByText('Only Finance or admin can change this policy.')).toBeInTheDocument();
    expect(calls('put', '/api/reconciliation/policy')).toHaveLength(0);
  });
});

describe('SettingsView ACH transfer metadata', () => {
  it('lets IT revise bank grouping metadata while keeping credentials outside the app form', async () => {
    await renderAs(
      <ThemeProvider>
        <SettingsView scope="integrations" />
      </ThemeProvider>,
      ME('it'),
      routes()
    );
    await screen.findByLabelText('ACH bank mappings');
    expect(screen.queryByLabelText(/account number|routing number/i)).not.toBeInTheDocument();
    const mappings = screen.getByLabelText('ACH bank mappings');
    await userEvent.clear(mappings);
    fireEvent.change(mappings, {
      target: {
        value:
          '[{"store_id":"S1","bank_id":"B1","bank_name":"Main Bank","consolidating_account":"C1","partner_country":"US","partner_currency":"USD","rdfi_account_type":"Checking"}]',
      },
    });
    await userEvent.click(screen.getByLabelText('Enable transfer review'));
    await userEvent.click(screen.getByRole('button', { name: 'Save ACH transfer setup' }));
    await waitFor(() => expect(calls('put', '/api/ach/transfer-configuration')).toHaveLength(1));
    expect(calls('put', '/api/ach/transfer-configuration')[0][1]).toMatchObject({
      revision: 2,
      enabled: true,
      originator_name: 'Retail Co',
    });
  });

  it('keeps ACH metadata read-only for Finance', async () => {
    await renderAs(
      <ThemeProvider>
        <SettingsView scope="integrations" />
      </ThemeProvider>,
      ME('finance'),
      routes()
    );
    await screen.findByLabelText('Originator name');
    expect(screen.getByLabelText('Originator name')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Save ACH transfer setup' })
    ).not.toBeInTheDocument();
  });
});
