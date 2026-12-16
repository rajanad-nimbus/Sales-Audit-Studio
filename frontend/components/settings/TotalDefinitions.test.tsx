import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TotalDefinitions } from '@/components/settings/TotalDefinitions';
import type { TotalRevision } from '@/components/settings/TotalDefinitions';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';

const revision = (over: Partial<TotalRevision>): TotalRevision => ({
  id: 'live',
  name: 'Sales',
  revision: 1,
  status: 'Active',
  description: null,
  category: 'Miscellaneous',
  reporting_category: 'Sales',
  over_short_group: null,
  over_short_operator: null,
  corresponds_to_rtlog: false,
  system_calculated: true,
  required_by_system: false,
  aggregation: 'Sum',
  measure: 'Amount',
  source_system: 'POS',
  transaction_types: [],
  tender_type: null,
  level: 'Store',
  active: true,
  start_date: null,
  end_date: null,
  calculation_basis: 'Raw',
  combined_total_ids: [],
  combined_operator: null,
  updated_by: 'editor',
  ...over,
});

const LIVE = revision({});
const DRAFT = revision({ id: 'draft', revision: 2, status: 'Worksheet', aggregation: 'Count' });
const PENDING = revision({
  id: 'draft',
  revision: 2,
  status: 'Pending Approval',
  aggregation: 'Count',
  submitted_by: 'editor',
  submitted_at: '2026-10-02T09:00:00Z',
  submitted_impact_fingerprint: 'a'.repeat(64),
});

const impact = (over: Record<string, unknown> = {}) => ({
  definition_id: 'draft',
  revision: 2,
  replaces_revision: 1,
  date_range: { start: null, end: null },
  limit: 500,
  truncated: false,
  fingerprint: 'a'.repeat(64),
  summary: {
    store_days: 2,
    changed: 1,
    net_change: '-13',
    absolute_change: '13',
    closed: 0,
    would_go_stale: 1,
    closure_requests_superseded: 0,
    errors: 0,
    rules_newly_breached: 0,
    rules_cleared: 0,
    over_short_changed: 0,
  },
  rows: [],
  ...over,
});

async function openTotal(revisions: TotalRevision[], me = ME('finance', 'editor'), routes = {}) {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  await renderAs(<TotalDefinitions revisions={revisions} onChanged={onChanged} />, me, routes);
  await userEvent.click(await screen.findByText('Sales'));
  return { onChanged, drawer: await screen.findByRole('dialog', { name: 'Sales' }) };
}

it('keeps all total-definition summary fields visible in a compact table', async () => {
  const definition = revision({
    total_id: 'NET-SALES',
    restrictions: [
      { realm: 'Transaction', field: 'transaction_type', operator: 'eq', value: 'Sale' },
      { realm: 'Tender', field: 'tender_type', operator: 'ne', value: 'Gift Card' },
    ],
    usages: [{ destination_id: 'finance-export' }],
    report_usages: ['flash_totals'],
  });
  await renderAs(
    <TotalDefinitions revisions={[definition]} onChanged={vi.fn()} />,
    ME('finance', 'editor'),
    { 'GET /api/exports/destinations': [] }
  );

  expect(screen.getByText(/approved by a second Finance user/)).toBeInTheDocument();
  expect(screen.queryByText(/Configured: \[definition name\]/)).not.toBeInTheDocument();
  expect(screen.getByRole('columnheader', { name: 'Calculation and source' })).toBeInTheDocument();
  expect(screen.getByRole('columnheader', { name: 'Usage' })).toBeInTheDocument();
  const row = await screen.findByRole('row', { name: /Sales/ });
  const text = row.textContent ?? '';
  for (const value of [
    'Total ID NET-SALES',
    'Source POS',
    'Store',
    '2 conditions',
    '1 export destination',
    'Flash Totals',
    'Live r1',
  ]) {
    expect(text).toContain(value);
  }
});

describe('TotalDefinitions: lifecycle', () => {
  it('previews the current editor body without saving a worksheet', async () => {
    const { drawer } = await openTotal([LIVE], ME('finance', 'editor'), {
      'GET /api/exports/destinations': [],
      'POST /api/total-definitions/preview-impact': impact({
        definition_id: 'preview-only',
        revision: 2,
        rows: [],
      }),
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Start a draft' }));
    const draft = await screen.findByRole('dialog', { name: 'New draft of Sales' });
    await userEvent.selectOptions(within(draft).getByLabelText('Aggregation'), 'Count');
    await userEvent.click(within(draft).getByRole('button', { name: 'Preview unsaved impact' }));

    expect(await within(draft).findByText(/Read-only preview/)).toBeInTheDocument();
    expect(within(draft).getByText('Impact of activating r2')).toBeInTheDocument();
    expect(calls('post', '/api/total-definitions/preview-impact')).toHaveLength(1);
    expect(calls('post', '/api/total-definitions/preview-impact')[0][1]).toMatchObject({
      name: 'Sales',
      aggregation: 'Count',
      status: 'Worksheet',
    });
    expect(calls('put', '/api/total-definitions/live')).toHaveLength(0);
  });

  it('blocks an invalid effective date range and unlocks the draft when corrected', async () => {
    await renderAs(
      <TotalDefinitions revisions={[]} onChanged={vi.fn()} />,
      ME('finance', 'editor'),
      { 'GET /api/exports/destinations': [] }
    );
    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const draft = await screen.findByRole('dialog', { name: 'New total' });
    await userEvent.type(within(draft).getByLabelText('Name'), 'Dated sales');
    const start = within(draft).getByLabelText('Effective from') as HTMLInputElement;
    const end = within(draft).getByLabelText('Effective to') as HTMLInputElement;
    fireEvent.change(start, { target: { value: '2026-10-02' } });
    fireEvent.change(end, { target: { value: '2026-10-01' } });
    expect(start).toHaveValue('2026-10-02');
    expect(end).toHaveValue('2026-10-01');

    expect(within(draft).getByRole('alert')).toHaveTextContent(
      'Effective to must be on or after Effective from.'
    );
    expect(end).toHaveAttribute('aria-invalid', 'true');
    expect(within(draft).getByRole('button', { name: 'Save draft' })).toBeDisabled();
    expect(within(draft).getByRole('button', { name: 'Preview unsaved impact' })).toBeDisabled();

    fireEvent.change(end, { target: { value: '2026-10-02' } });
    expect(within(draft).queryByRole('alert')).not.toBeInTheDocument();
    expect(end).toHaveAttribute('aria-invalid', 'false');
    expect(within(draft).getByRole('button', { name: 'Save draft' })).toBeEnabled();
  });

  it('saves Store and HQ reported-entry permissions with the next revision', async () => {
    const { drawer } = await openTotal([LIVE], ME('finance', 'editor'), {
      'GET /api/exports/destinations': [],
      'PUT /api/total-definitions/live': revision({
        id: 'draft',
        revision: 2,
        status: 'Worksheet',
        store_override_allowed: true,
        hq_override_allowed: true,
      }),
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Start a draft' }));
    const draft = await screen.findByRole('dialog', { name: 'New draft of Sales' });
    const storeEntry = within(draft).getByRole('checkbox', {
      name: 'Allow Store reported value entry',
    });
    const hqEntry = within(draft).getByRole('checkbox', {
      name: 'Allow HQ reported value entry',
    });
    expect(storeEntry).not.toBeChecked();
    expect(hqEntry).not.toBeChecked();
    await userEvent.click(storeEntry);
    await userEvent.click(hqEntry);
    await userEvent.click(within(draft).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('put', '/api/total-definitions/live')).toHaveLength(1));
    expect(calls('put', '/api/total-definitions/live')[0][1]).toMatchObject({
      store_override_allowed: true,
      hq_override_allowed: true,
      status: 'Worksheet',
    });
  });

  it('requires and saves the Over/Short group and add/subtract operator', async () => {
    await renderAs(
      <TotalDefinitions revisions={[]} onChanged={vi.fn()} />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'POST /api/total-definitions': revision({
          id: 'cash-accountable',
          name: 'Cash accountable',
          revision: 1,
          status: 'Worksheet',
          category: 'Over/Short',
          over_short_group: 'Accountable For',
          over_short_operator: '-',
          display_group: 7,
          corresponds_to_rtlog: true,
          system_calculated: false,
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const drawer = await screen.findByRole('dialog', { name: 'New total' });
    expect(
      within(drawer).getByText(
        'POS-declared values can be compared with calculated totals. This app does not capture Store/HQ-entered values.'
      )
    ).toBeVisible();
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Cash accountable');
    expect(within(drawer).getByLabelText(/Total ID/)).toHaveValue('CASHACCOUN');
    await userEvent.selectOptions(
      within(drawer).getByRole('combobox', { name: /Total type/ }),
      'Over/Short'
    );
    await userEvent.clear(within(drawer).getByLabelText(/Reporting category/));
    await userEvent.type(within(drawer).getByLabelText(/Reporting category/), 'Tender Type');

    const save = within(drawer).getByRole('button', { name: 'Save draft' });
    expect(save).toBeDisabled();
    await userEvent.selectOptions(within(drawer).getByLabelText('O/S group'), 'Accountable For');
    expect(save).toBeDisabled();
    await userEvent.selectOptions(within(drawer).getByLabelText('O/S operator'), '-');
    const displayGroup = within(drawer).getByRole('spinbutton', { name: /Display group/ });
    await userEvent.clear(displayGroup);
    await userEvent.type(displayGroup, '7');
    await userEvent.click(
      within(drawer).getByRole('checkbox', { name: 'POS value declared for this total' })
    );
    await userEvent.click(
      within(drawer).getByRole('checkbox', { name: 'System calculates this total' })
    );
    expect(save).toBeEnabled();
    await userEvent.click(save);

    await waitFor(() => expect(calls('post', '/api/total-definitions')).toHaveLength(1));
    expect(calls('post', '/api/total-definitions')[0][1]).toMatchObject({
      name: 'Cash accountable',
      total_id: 'CASHACCOUN',
      category: 'Over/Short',
      reporting_category: 'Tender Type',
      over_short_group: 'Accountable For',
      over_short_operator: '-',
      display_group: 7,
      corresponds_to_rtlog: true,
      system_calculated: false,
    });
  });

  it('shows the Over/Short total type, group and operator on an existing definition', async () => {
    const { drawer } = await openTotal(
      [
        revision({
          category: 'Over/Short',
          over_short_group: 'Accounted For',
          over_short_operator: '-',
          display_group: 12,
          corresponds_to_rtlog: true,
          system_calculated: true,
          required_by_system: true,
        }),
      ],
      ME('finance'),
      { 'GET /api/exports/destinations': [] }
    );

    expect(within(drawer).getByText('Total type')).toBeInTheDocument();
    expect(within(drawer).getByText('Reporting category').nextElementSibling).toHaveTextContent(
      'Sales'
    );
    expect(within(drawer).getByText('Over/Short')).toBeInTheDocument();
    expect(within(drawer).getByText('Accounted For · -')).toBeInTheDocument();
    expect(within(drawer).getByText('12')).toBeInTheDocument();
    expect(within(drawer).getByText('POS value declared').nextElementSibling).toHaveTextContent(
      'Yes'
    );
    expect(within(drawer).getByText('System calculated').nextElementSibling).toHaveTextContent(
      'Yes'
    );
    expect(within(drawer).getByText('System required').nextElementSibling).toHaveTextContent('Yes');
  });

  it('keeps a system-required workbook flag read-only and carries it into the next draft', async () => {
    const required = revision({
      id: 'live-required-over-short',
      required_by_system: true,
      category: 'Over/Short',
      over_short_group: 'Accounted For',
      over_short_operator: '-',
    });
    const { drawer } = await openTotal([required], ME('finance', 'editor'), {
      'GET /api/exports/destinations': [],
      'PUT /api/total-definitions/live-required-over-short': revision({
        ...required,
        id: 'draft-required-over-short',
        revision: 2,
        status: 'Worksheet',
      }),
    });

    expect(within(drawer).getByText('System required').nextElementSibling).toHaveTextContent('Yes');
    await userEvent.click(within(drawer).getByRole('button', { name: 'Start a draft' }));
    const draft = await screen.findByRole('dialog', { name: 'New draft of Sales' });
    expect(within(draft).queryByLabelText(/System required/i)).not.toBeInTheDocument();

    await userEvent.click(within(draft).getByRole('button', { name: 'Save draft' }));
    await waitFor(() =>
      expect(calls('put', '/api/total-definitions/live-required-over-short')).toHaveLength(1)
    );
    expect(calls('put', '/api/total-definitions/live-required-over-short')[0][1]).toMatchObject({
      required_by_system: true,
      category: 'Over/Short',
      over_short_group: 'Accounted For',
      over_short_operator: '-',
    });
  });

  it('clears Over/Short settings when changing a draft to another category', async () => {
    await renderAs(
      <TotalDefinitions revisions={[]} onChanged={vi.fn()} />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'POST /api/total-definitions': revision({
          id: 'misc-total',
          name: 'Misc total',
          revision: 1,
          status: 'Worksheet',
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const drawer = await screen.findByRole('dialog', { name: 'New total' });
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Misc total');
    const category = within(drawer).getByRole('combobox', { name: /Total type/ });
    await userEvent.selectOptions(category, 'Over/Short');
    await userEvent.selectOptions(within(drawer).getByLabelText('O/S group'), 'Accounted For');
    await userEvent.selectOptions(within(drawer).getByLabelText('O/S operator'), '+');
    await userEvent.selectOptions(category, 'Miscellaneous');

    expect(within(drawer).queryByLabelText('O/S group')).toBeNull();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('post', '/api/total-definitions')).toHaveLength(1));
    expect(calls('post', '/api/total-definitions')[0][1]).toMatchObject({
      category: 'Miscellaneous',
      over_short_group: null,
      over_short_operator: null,
    });
  });

  it('preserves a legacy total type while showing the two supported choices', async () => {
    const { drawer } = await openTotal([revision({ category: 'Tax', reporting_category: 'Tax' })]);
    await userEvent.click(within(drawer).getByRole('button', { name: 'Start a draft' }));
    const type = within(drawer).getByRole('combobox', { name: /Total type/ });
    expect(type).toHaveValue('Tax');
    expect(within(type).getByRole('option', { name: 'Other · Tax' })).toBeInTheDocument();
    expect(within(type).getByRole('option', { name: 'Miscellaneous' })).toBeInTheDocument();
    expect(within(type).getByRole('option', { name: 'Over/Short' })).toBeInTheDocument();
  });

  it('creates a raw total from filtered item detail and a detail-field roll-up', async () => {
    await renderAs(
      <TotalDefinitions revisions={[]} onChanged={vi.fn()} locationTraitOptions={['North']} />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'POST /api/total-definitions': revision({
          id: 'fuel-sales',
          name: 'Fuel sales by item',
          revision: 1,
          status: 'Worksheet',
          calculation_basis: 'Raw',
          aggregation: 'Sum',
          parameters: [{ realm: 'Line', field: 'gross_amount' }],
          realms: ['Transaction', 'Line'],
          joins: [{ parent_realm: 'Transaction', child_realm: 'Line' }],
          restrictions: [{ realm: 'Line', field: 'item_type', operator: 'eq', value: 'Fuel' }],
          rollups: [{ realm: 'Line', field: 'item_code' }],
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const drawer = await screen.findByRole('dialog', { name: 'New total' });
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Fuel sales by item');
    await userEvent.click(within(drawer).getByRole('checkbox', { name: 'Item lines' }));
    await userEvent.selectOptions(
      within(drawer).getByLabelText(/Parameter to sum or count/),
      'Line.gross_amount'
    );
    await userEvent.type(within(drawer).getByLabelText(/Transaction types/), 'Sale');
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add restriction' }));
    await userEvent.selectOptions(within(drawer).getByLabelText('Field'), 'item_type');
    await userEvent.type(within(drawer).getByLabelText('Value'), 'Fuel');
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add group field' }));
    await userEvent.selectOptions(within(drawer).getByLabelText('Group field 1'), 'Line.item_code');

    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('post', '/api/total-definitions')).toHaveLength(1));
    expect(calls('post', '/api/total-definitions')[0][1]).toMatchObject({
      name: 'Fuel sales by item',
      calculation_basis: 'Raw',
      aggregation: 'Sum',
      transaction_types: ['Sale'],
      parameters: [{ realm: 'Line', field: 'gross_amount' }],
      realms: ['Transaction', 'Line'],
      joins: [{ parent_realm: 'Transaction', child_realm: 'Line' }],
      location_traits: [],
      restrictions: [{ realm: 'Line', field: 'item_type', operator: 'eq', value: 'Fuel' }],
      rollups: [{ realm: 'Line', field: 'item_code' }],
    });
  });

  it('saves selected location traits on a total definition', async () => {
    await renderAs(
      <TotalDefinitions
        revisions={[]}
        onChanged={vi.fn()}
        locationTraitOptions={['Mall', 'North']}
      />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'POST /api/total-definitions': revision({
          id: 'mall-sales',
          name: 'Mall sales',
          revision: 1,
          status: 'Worksheet',
          location_traits: ['Mall'],
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const drawer = await screen.findByRole('dialog', { name: 'New total' });
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Mall sales');
    expect(
      within(drawer).getByRole('group', { name: 'Total store location traits' })
    ).toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('checkbox', { name: 'Mall' }));
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('post', '/api/total-definitions')).toHaveLength(1));
    expect(calls('post', '/api/total-definitions')[0][1]).toMatchObject({
      name: 'Mall sales',
      location_traits: ['Mall'],
    });
  });

  it('shows a total’s location-trait restriction in its revision summary', async () => {
    const { drawer } = await openTotal(
      [revision({ location_traits: ['North', 'Mall'] })],
      ME('finance'),
      { 'GET /api/exports/destinations': [] }
    );

    expect(within(drawer).getByText('Store location traits')).toBeInTheDocument();
    expect(within(drawer).getByText('Mall, North')).toBeInTheDocument();
  });

  it('reorders combined total terms to express the intended subtraction', async () => {
    await renderAs(
      <TotalDefinitions
        revisions={[
          LIVE,
          revision({
            id: 'returns',
            name: 'Returns',
            revision: 1,
            status: 'Active',
            calculation_basis: 'Raw',
          }),
        ]}
        onChanged={vi.fn()}
      />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'POST /api/total-definitions': revision({
          id: 'net-sales',
          name: 'Net sales',
          revision: 1,
          status: 'Worksheet',
          calculation_basis: 'Combined',
          combined_total_ids: ['live', 'returns'],
          combined_total_operators: ['-', '+'],
          combined_operator: null,
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'New total' }));
    const drawer = await screen.findByRole('dialog', { name: 'New total' });
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Net sales');
    await userEvent.selectOptions(within(drawer).getByLabelText('Calculation basis'), 'Combined');

    expect(within(drawer).getByRole('button', { name: 'Save draft' })).toBeDisabled();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add total' }));
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add total' }));
    expect(within(drawer).getByLabelText('Move total 1 up')).toBeDisabled();
    await userEvent.click(within(drawer).getByLabelText('Move total 1 down'));
    expect(within(drawer).getByLabelText('Total 1')).toHaveValue('live');
    expect(within(drawer).getByLabelText('Total 2')).toHaveValue('returns');
    await userEvent.selectOptions(within(drawer).getByLabelText('Operator 1'), '-');

    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('post', '/api/total-definitions')).toHaveLength(1));
    expect(calls('post', '/api/total-definitions')[0][1]).toMatchObject({
      name: 'Net sales',
      calculation_basis: 'Combined',
      combined_total_ids: ['live', 'returns'],
      combined_total_operators: ['-'],
      combined_operator: '-',
      parameters: [],
      restrictions: [],
    });
  });

  it('lets a combined draft pin to another worksheet revision for grouped approval', async () => {
    const other = revision({ id: 'other', name: 'Other', status: 'Active' });
    const pinned = revision({
      id: 'pinned',
      name: 'Pinned',
      status: 'Active',
      calculation_basis: 'Combined',
      combined_total_ids: ['live', 'other'],
      combined_operator: '+',
    });
    const pinnedDraft = revision({
      id: 'pinned-draft',
      name: 'Pinned',
      revision: 2,
      status: 'Worksheet',
      calculation_basis: 'Combined',
      combined_total_ids: ['draft', 'other'],
      combined_operator: '+',
    });
    await renderAs(
      <TotalDefinitions revisions={[LIVE, DRAFT, other, pinned]} onChanged={vi.fn()} />,
      ME('finance', 'editor'),
      {
        'GET /api/exports/destinations': [],
        'PUT /api/total-definitions/pinned': pinnedDraft,
      }
    );

    await userEvent.click(await screen.findByText('Pinned'));
    const drawer = await screen.findByRole('dialog', { name: 'Pinned' });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Start a draft' }));
    const editDrawer = await screen.findByRole('dialog', { name: 'New draft of Pinned' });
    await userEvent.selectOptions(within(editDrawer).getByLabelText('Total 1'), 'draft');
    expect(within(editDrawer).getByText(/submit both drafts together/i)).toBeInTheDocument();
    await userEvent.click(within(editDrawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('put', '/api/total-definitions/pinned')).toHaveLength(1));
    expect(calls('put', '/api/total-definitions/pinned')[0][1]).toMatchObject({
      combined_total_ids: ['draft', 'other'],
    });
  });

  it('shows a draft, a submission and a live revision distinctly in the list', async () => {
    await renderAs(
      <TotalDefinitions
        revisions={[
          LIVE,
          DRAFT,
          revision({ id: 'b', name: 'Tax', status: 'Pending Approval', revision: 3 }),
        ]}
        onChanged={vi.fn()}
      />
    );
    expect(await screen.findByText('Live r1')).toBeInTheDocument();
    expect(screen.getByText('Draft r2')).toBeInTheDocument();
    expect(screen.getByText('Awaiting approval r3')).toBeInTheDocument();
    expect(screen.getByText(/1 draft waiting to be previewed and submitted/)).toBeInTheDocument();
    expect(screen.getByText(/1 awaiting a second approver/)).toBeInTheDocument();
  });

  it('selects a financial export destination without maintaining its account mappings', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'GET /api/exports/destinations': [
        {
          id: 'financial-system',
          name: 'Financial System',
          kind: 'file',
          format: 'json',
          enabled: true,
        },
      ],
      'PUT /api/total-definitions/draft': revision({
        id: 'next',
        revision: 3,
        status: 'Worksheet',
        usages: [{ destination_id: 'financial-system' }],
      }),
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Edit draft' }));
    await userEvent.click(
      await within(drawer).findByRole('checkbox', { name: 'Financial System' })
    );
    expect(within(drawer).queryByLabelText(/GL (debit|credit) account/)).not.toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('put', '/api/total-definitions/draft')).toHaveLength(1));
    expect(calls('put', '/api/total-definitions/draft')[0][1].usages).toEqual([
      { destination_id: 'financial-system' },
    ]);
  });

  it('saves the three optional UAR reference values for a selected total destination', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'GET /api/exports/destinations': [
        {
          id: 'uar',
          name: 'UAR credit card clearing',
          kind: 'file',
          format: 'csv',
          enabled: true,
          target_application: 'UAR',
          uar_usage_type: 'Credit Card',
        },
      ],
      'PUT /api/total-definitions/draft': revision({
        id: 'next',
        revision: 3,
        status: 'Worksheet',
        usages: [
          {
            destination_id: 'uar',
            uar_usage_type: 'Credit Card',
            uar_reference_1: 'SETTLEMENT',
            uar_reference_2: 'BATCH',
            uar_reference_3: 'TRACE',
          },
        ],
      }),
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Edit draft' }));
    expect(within(drawer).getByText(/receiving financial system/)).toBeInTheDocument();
    await userEvent.click(
      await within(drawer).findByRole('checkbox', { name: 'UAR credit card clearing' })
    );
    await userEvent.type(
      within(drawer).getByLabelText('UAR reference 1 for UAR credit card clearing'),
      'SETTLEMENT'
    );
    await userEvent.type(
      within(drawer).getByLabelText('UAR reference 2 for UAR credit card clearing'),
      'BATCH'
    );
    await userEvent.type(
      within(drawer).getByLabelText('UAR reference 3 for UAR credit card clearing'),
      'TRACE'
    );
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save draft' }));

    await waitFor(() => expect(calls('put', '/api/total-definitions/draft')).toHaveLength(1));
    expect(calls('put', '/api/total-definitions/draft')[0][1].usages).toEqual([
      {
        destination_id: 'uar',
        uar_usage_type: 'Credit Card',
        uar_reference_1: 'SETTLEMENT',
        uar_reference_2: 'BATCH',
        uar_reference_3: 'TRACE',
      },
    ]);
  });
});

describe('TotalDefinitions: submitting a draft', () => {
  it('cannot be submitted until its impact has been previewed', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT]);
    expect(within(drawer).getByRole('button', { name: 'Submit r2 for approval' })).toBeDisabled();
    expect(within(drawer).queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
  });

  it('submits with the fingerprint of the preview that was reviewed', async () => {
    const { drawer, onChanged } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': impact(),
      'POST /api/total-definitions/draft/submit': {},
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    expect(await within(drawer).findByText('1 of 2')).toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Submit r2 for approval' }));

    await waitFor(() =>
      expect(calls('post', '/api/total-definitions/draft/submit')).toHaveLength(1)
    );
    expect(calls('post', '/api/total-definitions/draft/submit')[0][1]).toEqual({
      impact_fingerprint: 'a'.repeat(64),
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it('previews related drafts together and submits their shared impact for approval', async () => {
    const pinnedLive = revision({
      id: 'pinned-live',
      name: 'Pinned',
      status: 'Active',
      calculation_basis: 'Combined',
      combined_total_ids: ['live', 'other'],
      combined_operator: '+',
    });
    const pinnedDraft = revision({
      id: 'pinned-draft',
      name: 'Pinned',
      revision: 2,
      status: 'Worksheet',
      calculation_basis: 'Combined',
      combined_total_ids: ['draft', 'other'],
      combined_operator: '+',
    });
    const groupImpact = impact({
      definitions: [
        {
          definition_id: 'draft',
          name: 'Sales',
          revision: 2,
          replaces_definition_id: 'live',
          replaces_revision: 1,
        },
        {
          definition_id: 'pinned-draft',
          name: 'Pinned',
          revision: 2,
          replaces_definition_id: 'pinned-live',
          replaces_revision: 1,
        },
      ],
      rows: [],
    });
    await renderAs(
      <TotalDefinitions revisions={[LIVE, DRAFT, pinnedLive, pinnedDraft]} onChanged={vi.fn()} />,
      ME('finance', 'editor'),
      {
        'POST /api/total-definitions/activation-groups/preview-impact': groupImpact,
        'POST /api/total-definitions/activation-groups/submit': ({ data }: { data: unknown }) => ({
          id: 'activation-group-1',
          status: 'Pending Approval',
          ...((data as object) ?? {}),
        }),
      }
    );

    await userEvent.click(screen.getByRole('button', { name: 'Review related drafts together' }));
    const drawer = await screen.findByRole('dialog', {
      name: 'Review related total drafts together',
    });
    expect(within(drawer).getByLabelText('Sales · r2')).toBeChecked();
    expect(within(drawer).getByLabelText('Pinned · r2 · combined')).toBeChecked();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview group impact' }));
    expect(
      await within(drawer).findByRole('heading', {
        name: 'Impact of activating 2 total revisions together',
      })
    ).toBeInTheDocument();
    await userEvent.click(
      within(drawer).getByRole('button', { name: 'Submit selected drafts together' })
    );

    await waitFor(() =>
      expect(calls('post', '/api/total-definitions/activation-groups/submit')).toHaveLength(1)
    );
    const submitted = calls('post', '/api/total-definitions/activation-groups/submit')[0][1] as {
      definition_ids: string[];
      impact_fingerprint: string;
    };
    expect(submitted.definition_ids).toEqual(expect.arrayContaining(['draft', 'pinned-draft']));
    expect(submitted.impact_fingerprint).toBe('a'.repeat(64));
  });

  it('approves every member of a submitted activation group together', async () => {
    const salesPending = revision({
      ...DRAFT,
      submitted_by: 'editor',
      activation_group_id: 'activation-group-1',
    });
    const pinnedPending = revision({
      id: 'pinned-draft',
      name: 'Pinned',
      revision: 2,
      status: 'Pending Approval',
      updated_by: 'editor',
      submitted_by: 'editor',
      activation_group_id: 'activation-group-1',
      calculation_basis: 'Combined',
      combined_total_ids: [DRAFT.id, 'other'],
      combined_operator: '+',
    });
    const groupInfo = {
      id: 'activation-group-1',
      status: 'Pending Approval',
      member_definition_ids: [salesPending.id, pinnedPending.id],
      impact_fingerprint: 'a'.repeat(64),
      submitted_by: 'editor',
      definitions: [salesPending, pinnedPending],
    };
    const groupImpact = impact({
      definitions: [
        { definition_id: salesPending.id, name: 'Sales', revision: 2 },
        { definition_id: pinnedPending.id, name: 'Pinned', revision: 2 },
      ],
    });
    await renderAs(
      <TotalDefinitions
        revisions={[
          LIVE,
          salesPending,
          revision({ id: 'pinned-live', name: 'Pinned' }),
          pinnedPending,
        ]}
        onChanged={vi.fn()}
      />,
      ME('finance', 'approver'),
      {
        'GET /api/total-definitions/activation-groups/activation-group-1': groupInfo,
        'POST /api/total-definitions/activation-groups/preview-impact': groupImpact,
        'POST /api/total-definitions/activation-groups/activation-group-1/activate': {
          id: 'activation-group-1',
          status: 'Active',
        },
      }
    );

    await userEvent.click(await screen.findByText('Pinned'));
    const detailDrawer = await screen.findByRole('dialog', { name: 'Pinned' });
    await userEvent.click(
      within(detailDrawer).getByRole('button', { name: 'Review activation group' })
    );
    const reviewDrawer = await screen.findByRole('dialog', {
      name: 'Review total activation group',
    });
    await userEvent.click(
      within(reviewDrawer).getByRole('button', { name: 'Preview group impact' })
    );
    expect(
      await within(reviewDrawer).findByRole('heading', {
        name: 'Impact of activating 2 total revisions together',
      })
    ).toBeInTheDocument();
    await userEvent.click(
      within(reviewDrawer).getByRole('button', { name: 'Approve & activate group' })
    );

    await waitFor(() =>
      expect(
        calls('post', '/api/total-definitions/activation-groups/activation-group-1/activate')
      ).toHaveLength(1)
    );
    expect(
      calls('post', '/api/total-definitions/activation-groups/activation-group-1/activate')[0][1]
    ).toEqual({ impact_fingerprint: 'a'.repeat(64) });
  });

  it('will not submit a draft whose preview would fail to calculate', async () => {
    const bad = impact({ summary: { ...impact().summary, errors: 2 } });
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': bad,
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));

    expect(
      await within(drawer).findByText(/2 store days would fail to calculate/)
    ).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Submit r2 for approval' })).toBeDisabled();
  });

  it('guides the editor to group a base draft with a combined total pinned to its old revision', async () => {
    const blocked = impact({
      summary: { ...impact().summary, errors: 1 },
      rows: [
        {
          store_id: 'S1',
          business_date: '2026-10-01',
          store_day_status: 'Open',
          current: '15',
          proposed: null,
          change: '-15',
          changed_totals: [],
          current_over_short: null,
          proposed_over_short: null,
          current_error: null,
          proposed_error: 'Combined total Pinned references an inactive or ineffective revision',
          rule_changes: [],
          would_go_stale: false,
          closure_requests_superseded: 0,
        },
      ],
    });
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': blocked,
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    expect(
      await within(drawer).findByText(
        /Create a worksheet for that combined total, select this draft as its operand, then review both drafts together/
      )
    ).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Submit r2 for approval' })).toBeDisabled();
  });

  it('warns when audit rules would newly fail', async () => {
    const risky = impact({ summary: { ...impact().summary, rules_newly_breached: 3 } });
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': risky,
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    expect(
      await within(drawer).findByText(/3 audit rule results would newly fail/)
    ).toBeInTheDocument();
  });

  it('shows combined rule effects and warns when the affected store-day list is truncated', async () => {
    const broadImpact = impact({
      limit: 1,
      truncated: true,
      summary: {
        ...impact().summary,
        store_days: 520,
        changed: 8,
        closed: 4,
        would_go_stale: 8,
        rules_newly_breached: 2,
        rules_cleared: 1,
        over_short_changed: 1,
      },
      rows: [
        {
          store_id: 'S101',
          business_date: '2026-10-01',
          store_day_status: 'Closed',
          current: '50',
          proposed: '55',
          change: '5',
          current_over_short: {
            accountable: '100',
            accounted: '90',
            variance: '10',
            missing_accounted_for: false,
          },
          proposed_over_short: {
            accountable: '105',
            accounted: '90',
            variance: '15',
            missing_accounted_for: false,
          },
          changed_totals: [
            { name: 'Sales', current: '100', proposed: '105' },
            { name: 'Tax', current: '10', proposed: '11' },
          ],
          current_error: null,
          proposed_error: null,
          rule_changes: [
            {
              rule_id: 'sales-max',
              rule: 'Sales maximum',
              total: 'SALES',
              threshold: '102',
              current: '100',
              proposed: '105',
              effect: 'Newly breaches',
            },
            {
              rule_id: 'tax-min',
              rule: 'Tax minimum',
              total: 'TAX',
              threshold: '10.5',
              current: '10',
              proposed: '11',
              effect: 'Clears',
            },
          ],
          would_go_stale: true,
          closure_requests_superseded: 1,
        },
      ],
    });
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': broadImpact,
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));

    expect(
      await within(drawer).findByText(/Only the first 1 store days are shown/)
    ).toBeInTheDocument();
    expect(within(drawer).getByText('8 of 520')).toBeInTheDocument();
    expect(within(drawer).getByText('Closed days hit').nextElementSibling).toHaveTextContent('4');
    expect(within(drawer).getByText('Rules newly breached').nextElementSibling).toHaveTextContent(
      '2'
    );
    expect(within(drawer).getByText('Rules cleared').nextElementSibling).toHaveTextContent('1');
    expect(within(drawer).getByText('Over/Short changed').nextElementSibling).toHaveTextContent(
      '1'
    );
    const storeDay = within(drawer).getByText(/S101 · 2026-10-01/);
    await userEvent.click(storeDay);
    expect(within(drawer).getByText('Fails: Sales maximum')).toBeInTheDocument();
    expect(within(drawer).getByText('Clears: Tax minimum')).toBeInTheDocument();
    expect(within(drawer).getByText(/Sales maximum newly breaches/)).toBeInTheDocument();
    expect(within(drawer).getByText(/Tax minimum clears/)).toBeInTheDocument();
    expect(within(drawer).getByText(/Also changes Sales:/)).toBeInTheDocument();
    expect(within(drawer).getByText(/Also changes Tax:/)).toBeInTheDocument();
    expect(within(drawer).getByText(/Over\/Short variance: 10 → 15/)).toBeInTheDocument();
    expect(
      within(drawer).getByText(/Draft balance: accountable 105 − accounted 90 = 15/)
    ).toBeInTheDocument();
  });

  it('warns when the projected Over/Short has no Accounted For total', async () => {
    const incompleteImpact = impact({
      summary: { ...impact().summary, changed: 1, over_short_changed: 1 },
      rows: [
        {
          store_id: 'S1',
          business_date: '2026-10-01',
          store_day_status: 'Open',
          current: '15',
          proposed: '2',
          change: '-13',
          changed_totals: [],
          current_over_short: {
            accountable: '15',
            accounted: '0',
            variance: '15',
            missing_accounted_for: true,
          },
          proposed_over_short: {
            accountable: '2',
            accounted: '0',
            variance: '2',
            missing_accounted_for: true,
          },
          current_error: null,
          proposed_error: null,
          rule_changes: [],
          would_go_stale: false,
          closure_requests_superseded: 0,
        },
      ],
    });
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': incompleteImpact,
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    await userEvent.click(await within(drawer).findByText(/S1 · 2026-10-01/));

    expect(
      within(drawer).getByText(
        /No Accounted For total is configured.*must not be treated as a balanced result/
      )
    ).toBeInTheDocument();
  });

  it('discards the preview and shows the reason when the impact moved', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': impact(),
      'POST /api/total-definitions/draft/submit': apiFailure(
        'The impact has changed since it was reviewed; preview it again',
        409
      ),
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    await userEvent.click(
      await within(drawer).findByRole('button', { name: 'Submit r2 for approval' })
    );

    expect(await within(drawer).findByText(/preview it again/)).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Submit r2 for approval' })).toBeDisabled();
  });
});

describe('TotalDefinitions: a second approver', () => {
  it('lets IT review a draft impact without offering Finance editing or approval actions', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT], ME('it', 'it-reviewer'), {
      'POST /api/total-definitions/draft/impact': impact(),
    });

    expect(screen.queryByRole('button', { name: 'New total' })).not.toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Preview impact' })).toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: 'Edit draft' })).not.toBeInTheDocument();
    expect(
      within(drawer).queryByRole('button', { name: 'Submit r2 for approval' })
    ).not.toBeInTheDocument();

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    expect(await within(drawer).findByText('Impact of activating r2')).toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: 'Return' })).not.toBeInTheDocument();
    expect(
      within(drawer).queryByRole('button', { name: 'Approve & activate r2' })
    ).not.toBeInTheDocument();
  });

  it('gives the editor no way to approve their own submission', async () => {
    const { drawer } = await openTotal([LIVE, PENDING], ME('finance', 'editor'), {
      'POST /api/total-definitions/draft/impact': impact(),
    });

    expect(
      within(drawer).getByText(/Another Finance user must review the impact/)
    ).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Preview impact' })).toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: 'Return' })).not.toBeInTheDocument();

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    expect(await within(drawer).findByText('Impact of activating r2')).toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
  });

  it('keeps the submitter out even when someone else edited it last', async () => {
    const edited = { ...PENDING, updated_by: 'someone-else', submitted_by: 'submitter' };
    const { drawer } = await openTotal([LIVE, edited], ME('finance', 'submitter'));
    expect(within(drawer).queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
  });

  it('lets a different user approve once the impact matches what was submitted', async () => {
    const { drawer, onChanged } = await openTotal([LIVE, PENDING], ME('finance', 'approver'), {
      'POST /api/total-definitions/draft/impact': impact(),
      'POST /api/total-definitions/draft/activate': {},
    });
    const approve = within(drawer).getByRole('button', { name: 'Approve & activate r2' });
    expect(approve).toBeDisabled();

    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));
    await waitFor(() => expect(approve).toBeEnabled());
    await userEvent.click(approve);

    await waitFor(() =>
      expect(calls('post', '/api/total-definitions/draft/activate')).toHaveLength(1)
    );
    expect(calls('post', '/api/total-definitions/draft/activate')[0][1]).toEqual({
      impact_fingerprint: 'a'.repeat(64),
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it('blocks approval when the impact differs from the one submitted', async () => {
    const { drawer } = await openTotal([LIVE, PENDING], ME('finance', 'approver'), {
      'POST /api/total-definitions/draft/impact': impact({ fingerprint: 'b'.repeat(64) }),
    });
    await userEvent.click(within(drawer).getByRole('button', { name: 'Preview impact' }));

    expect(
      await within(drawer).findByText(/The impact has changed since this was submitted/)
    ).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: 'Approve & activate r2' })).toBeDisabled();
  });

  it('returns a submission to draft only with a reason', async () => {
    const { drawer, onChanged } = await openTotal([LIVE, PENDING], ME('finance', 'approver'), {
      'POST /api/total-definitions/draft/return': {},
    });
    const send = within(drawer).getByRole('button', { name: 'Return' });
    expect(send).toBeDisabled();

    await userEvent.type(within(drawer).getByLabelText('Return to draft'), 'Count is wrong');
    await userEvent.click(send);
    await waitFor(() =>
      expect(calls('post', '/api/total-definitions/draft/return')).toHaveLength(1)
    );
    expect(calls('post', '/api/total-definitions/draft/return')[0][1]).toEqual({
      rationale: 'Count is wrong',
    });
    expect(onChanged).toHaveBeenCalled();
  });
});

describe('searching, deleting and retiring totals', () => {
  const CASH = revision({ id: 'cash', name: 'Cash', total_id: 'CASH', level: 'Register' });

  it('filters the list by text, status and level', async () => {
    await renderAs(
      <TotalDefinitions revisions={[LIVE, DRAFT, CASH]} onChanged={vi.fn()} />,
      ME('finance', 'editor')
    );
    expect(screen.getByText('2 of 2 totals')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Search totals'), 'cas');
    expect(screen.getByText('1 of 2 totals')).toBeInTheDocument();
    expect(screen.queryByText('Sales')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await userEvent.selectOptions(screen.getByLabelText('Filter by status'), 'worksheet');
    expect(screen.getByText('1 of 2 totals')).toBeInTheDocument();
    expect(screen.getByText('Sales')).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText('Filter by status'), '');
    await userEvent.selectOptions(screen.getByLabelText('Filter by balancing level'), 'Register');
    expect(screen.getByText('1 of 2 totals')).toBeInTheDocument();
    expect(screen.getByText('Cash')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Search totals'), 'nothing');
    expect(screen.getByText('No totals match this search.')).toBeInTheDocument();
  });

  it('deletes a worksheet after confirmation', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { onChanged, drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'), {
      'DELETE /api/total-definitions/draft': { id: 'draft', status: 'Deleted' },
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Delete worksheet' }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(calls('delete', '/api/total-definitions/draft')).toHaveLength(1);
  });

  it('does not delete when the confirmation is declined', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { drawer } = await openTotal([LIVE, DRAFT], ME('finance', 'editor'));
    await userEvent.click(within(drawer).getByRole('button', { name: 'Delete worksheet' }));
    expect(calls('delete', '/api/total-definitions/draft')).toHaveLength(0);
  });

  it('starts a retire draft for a live total instead of changing it directly', async () => {
    const { onChanged, drawer } = await openTotal([LIVE], ME('finance', 'editor'), {
      'PUT /api/total-definitions/live': revision({
        id: 'retire',
        revision: 2,
        status: 'Worksheet',
      }),
    });

    await userEvent.click(within(drawer).getByRole('button', { name: 'Retire this total' }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const [sent] = calls('put', '/api/total-definitions/live');
    expect(sent[1]).toMatchObject({ active: false, status: 'Worksheet', name: 'Sales' });
  });

  it('hides retire for system-required totals', async () => {
    const required = revision({ required_by_system: true });
    const { drawer } = await openTotal([required], ME('finance', 'editor'));
    expect(within(drawer).queryByRole('button', { name: 'Retire this total' })).toBeNull();
  });

  it('hides the delete and retire actions from users who cannot edit', async () => {
    const { drawer } = await openTotal([LIVE, DRAFT], ME('it', 'viewer'));
    expect(within(drawer).queryByRole('button', { name: 'Delete worksheet' })).toBeNull();
    expect(within(drawer).queryByRole('button', { name: 'Retire this total' })).toBeNull();
  });
});
