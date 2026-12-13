import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { CloseControls } from '@/components/settings/CloseControls';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';

const RULE = {
  id: 'r1',
  total_name: 'POS Control Declared',
  location_trait: 'Outlet',
  within_amount: '1.00',
  case_amount: '10.00',
  updated_by: 'finance',
  updated_at: '2026-10-01T00:00:00Z',
};
const PERIOD = {
  id: 'p1',
  period_end: '2026-09-30',
  status: 'Closed',
  reason: 'September month-end',
  closed_by: 'finance',
  closed_at: '2026-10-02T09:00:00Z',
  reopened_by: null,
  reopened_reason: null,
};
const routes = (extra = {}) => ({
  'GET /api/variance-tolerances': [RULE],
  'GET /api/total-definitions': [{ name: 'Sales' }],
  'GET /api/periods': { closed_through: '2026-09-30', periods: [PERIOD] },
  'GET /api/periods/readiness': { ready: true, blockers: [] },
  ...extra,
});

describe('CloseControls: tolerances', () => {
  it('lists internal source-control rules with their two thresholds', async () => {
    await renderAs(<CloseControls />, ME('viewer'), routes());

    const row = (await screen.findByText('POS Control Declared')).closest('tr') as HTMLElement;
    expect(screen.queryByText(/POS to GL Variance/)).not.toBeInTheDocument();
    expect(within(row).getByText('Outlet')).toBeInTheDocument();
    expect(within(row).getByText('up to $1.00')).toBeInTheDocument();
    expect(within(row).getByText('above $10.00')).toBeInTheDocument();
  });

  it('hides every editing control from a role that cannot change them', async () => {
    await renderAs(<CloseControls />, ME('viewer'), routes());
    await screen.findByText('POS Control Declared');

    expect(screen.queryByText('Add a tolerance')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Close period' })).not.toBeInTheDocument();
  });

  it('refuses a case threshold below the tolerance before anything is sent', async () => {
    await renderAs(<CloseControls />, ME('finance'), routes());
    await screen.findByText('Add a tolerance');

    await userEvent.clear(screen.getByLabelText('Tolerance'));
    await userEvent.type(screen.getByLabelText('Tolerance'), '5');
    await userEvent.clear(screen.getByLabelText('Case threshold'));
    await userEvent.type(screen.getByLabelText('Case threshold'), '2');

    expect(screen.getByRole('button', { name: 'Add tolerance' })).toBeDisabled();
    expect(
      screen.getByText('The case threshold cannot be below the tolerance.')
    ).toBeInTheDocument();
  });

  it('adds a rule, treating blank scopes as "everything"', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({ 'POST /api/variance-tolerances': {} })
    );
    await screen.findByText('Add a tolerance');

    await userEvent.clear(screen.getByLabelText('Tolerance'));
    await userEvent.type(screen.getByLabelText('Tolerance'), '2');
    await userEvent.clear(screen.getByLabelText('Case threshold'));
    await userEvent.type(screen.getByLabelText('Case threshold'), '20');
    await userEvent.click(screen.getByRole('button', { name: 'Add tolerance' }));

    await waitFor(() => expect(calls('post', '/api/variance-tolerances')).toHaveLength(1));
    expect(calls('post', '/api/variance-tolerances')[0][1]).toEqual({
      total_name: null,
      location_trait: null,
      within_amount: '2',
      case_amount: '20',
    });
  });

  it('edits a rule by loading it into the form and saving over it', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({ 'PUT /api/variance-tolerances/r1': {} })
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }));

    expect(screen.getByLabelText(/^Total/)).toHaveValue('POS Control Declared');
    await userEvent.click(screen.getByRole('button', { name: 'Save tolerance' }));
    await waitFor(() => expect(calls('put', '/api/variance-tolerances/r1')).toHaveLength(1));
    expect(calls('put', '/api/variance-tolerances/r1')[0][1]).toMatchObject({
      total_name: 'POS Control Declared',
      location_trait: 'Outlet',
    });
  });

  it('removes a rule and shows a server refusal when adding a duplicate', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({
        'DELETE /api/variance-tolerances/r1': {},
        'POST /api/variance-tolerances': apiFailure(
          'A tolerance rule for that total and store group exists',
          409
        ),
      })
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(calls('delete', '/api/variance-tolerances/r1')).toHaveLength(1));

    await userEvent.click(screen.getByRole('button', { name: 'Add tolerance' }));
    expect(
      await screen.findByText('A tolerance rule for that total and store group exists')
    ).toBeInTheDocument();
  });
});

describe('CloseControls: period close', () => {
  it('shows how far the books are closed and the history', async () => {
    await renderAs(<CloseControls />, ME('viewer'), routes());

    const row = (await screen.findByText('September month-end')).closest('tr') as HTMLElement;
    expect(within(row).getByText('Closed')).toBeInTheDocument();
    expect(screen.getAllByText('2026-09-30').length).toBeGreaterThan(0);
  });

  it('closes a period through a date with a note', async () => {
    await renderAs(<CloseControls />, ME('finance'), routes({ 'POST /api/periods': {} }));
    await screen.findByText('September month-end');

    await userEvent.type(screen.getByLabelText('Close through'), '2026-10-31');
    await userEvent.type(screen.getByLabelText('Note'), 'October month-end');
    await userEvent.click(screen.getByRole('button', { name: 'Close period' }));

    await waitFor(() => expect(calls('post', '/api/periods')).toHaveLength(1));
    expect(calls('post', '/api/periods')[0][1]).toEqual({
      period_end: '2026-10-31',
      reason: 'October month-end',
    });
  });

  it('shows close blockers before submission and disables the close action', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({
        'GET /api/periods/readiness': {
          ready: false,
          blockers: ['S1 2026-10-01 needs a current audit sign-off'],
        },
      })
    );
    await userEvent.type(screen.getByLabelText('Close through'), '2026-10-31');

    expect(await screen.findByText(/needs a current audit sign-off/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Close period' })).toBeDisabled();
    expect(calls('get', '/api/periods/readiness')[0][1]).toEqual({
      params: { period_end: '2026-10-31' },
    });
  });

  it('needs a reason to reopen the latest period, and shows why a close is refused', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({
        'POST /api/periods/p1/reopen': {},
        'POST /api/periods': apiFailure(
          'Close every store day in the period first: 2 still open',
          422
        ),
      })
    );
    await screen.findByText('September month-end');

    const reopen = screen.getByRole('button', { name: 'Reopen period' });
    expect(reopen).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText(/Reopen the period through 2026-09-30/),
      'Audit fix'
    );
    await userEvent.click(reopen);
    await waitFor(() => expect(calls('post', '/api/periods/p1/reopen')).toHaveLength(1));
    expect(calls('post', '/api/periods/p1/reopen')[0][1]).toEqual({ rationale: 'Audit fix' });

    await userEvent.type(screen.getByLabelText('Close through'), '2026-10-31');
    await userEvent.click(screen.getByRole('button', { name: 'Close period' }));
    expect(await screen.findByText(/2 still open/)).toBeInTheDocument();
  });
});

describe('CloseControls: automatic close', () => {
  const POLICY = { enabled: true, updated_by: null, updated_at: null };

  it('lets IT turn automatic store-day close off', async () => {
    await renderAs(
      <CloseControls />,
      ME('it'),
      routes({
        'GET /api/system-options/automatic-store-day-close': POLICY,
        'PUT /api/system-options/automatic-store-day-close': { ...POLICY, enabled: false },
      })
    );
    const choice = await screen.findByLabelText('Automatically close operational Store Days');
    await waitFor(() => expect(choice).toBeEnabled());

    await userEvent.selectOptions(choice, 'false');
    await userEvent.click(screen.getByRole('button', { name: 'Save setting' }));

    await waitFor(() =>
      expect(calls('put', '/api/system-options/automatic-store-day-close')).toHaveLength(1)
    );
    expect(calls('put', '/api/system-options/automatic-store-day-close')[0][1]).toEqual({
      enabled: false,
    });
    expect(calls('get', '/api/periods/readiness')).toHaveLength(0);
    expect(screen.queryByLabelText('Close through')).not.toBeInTheDocument();
  });

  it('shows the setting read-only to Finance', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({ 'GET /api/system-options/automatic-store-day-close': POLICY })
    );
    expect(
      await screen.findByLabelText('Automatically close operational Store Days')
    ).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Save setting' })).not.toBeInTheDocument();
  });

  it('keeps automatic-close settings read-only to Sales Auditors', async () => {
    await renderAs(
      <CloseControls />,
      ME('analyst'),
      routes({
        'GET /api/system-options/automatic-store-day-close': POLICY,
        'GET /api/system-options/store-days-worked-in-order': {
          enabled: false,
          updated_by: null,
          updated_at: null,
        },
      })
    );

    expect(
      await screen.findByLabelText('Automatically close operational Store Days')
    ).toBeDisabled();
    expect(await screen.findByLabelText('Require date order')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Save setting' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save policy' })).not.toBeInTheDocument();
    expect(calls('put', '/api/system-options/automatic-store-day-close')).toHaveLength(0);
    expect(calls('put', '/api/system-options/store-days-worked-in-order')).toHaveLength(0);
  });
});

describe('CloseControls: store-day order', () => {
  const POLICY = { enabled: false, updated_by: null, updated_at: null };

  it('explains and saves the option that orders opening, data arrival, and closure', async () => {
    await renderAs(
      <CloseControls />,
      ME('it'),
      routes({
        'GET /api/system-options/store-days-worked-in-order': POLICY,
        'PUT /api/system-options/store-days-worked-in-order': { ...POLICY, enabled: true },
      })
    );

    expect(
      await screen.findByText(
        /date order applies to manual and scheduled opening, data-arrival processing, and Finance closure/
      )
    ).toBeInTheDocument();
    const choice = screen.getByLabelText('Require date order');
    await waitFor(() => expect(choice).toBeEnabled());
    await userEvent.selectOptions(choice, 'true');
    await userEvent.click(screen.getByRole('button', { name: 'Save policy' }));

    await waitFor(() =>
      expect(calls('put', '/api/system-options/store-days-worked-in-order')).toHaveLength(1)
    );
    expect(calls('put', '/api/system-options/store-days-worked-in-order')[0][1]).toEqual({
      enabled: true,
    });
  });

  it('keeps date-order configuration read-only for Finance', async () => {
    await renderAs(
      <CloseControls />,
      ME('finance'),
      routes({ 'GET /api/system-options/store-days-worked-in-order': { ...POLICY, enabled: true } })
    );

    expect(await screen.findByLabelText('Require date order')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Save policy' })).not.toBeInTheDocument();
  });
});
