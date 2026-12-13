import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import ControlsPage from '@/app/settings/controls/page';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';

const rule = {
  id: 'rule-1',
  name: 'Net sales variance',
  total_name: 'Configured: Net Sales',
  start_date: '2026-11-01',
  end_date: null,
  location_traits: [],
  execution_order: 100,
  stop_processing: false,
  balance_level: 'Store',
  comparison: 'ABS_GT',
  threshold: '10.00',
  threshold_currency: 'USD',
  severity: 'High',
  owner: null,
  status: 'Active',
  revision: 3,
  submitted_by: null,
  approved_by: null,
};

const baseRoutes = {
  'GET /api/total-definitions': [],
  'GET /api/audit-rules': [rule],
  'GET /api/foundation/location-traits': { items: [] },
};

it('keeps financial account mappings out of Sales Audit controls', async () => {
  await renderAs(<ControlsPage />, ME('finance'), baseRoutes);
  expect(await screen.findByRole('tab', { name: 'Totals & rules' })).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'GL mapping' })).not.toBeInTheDocument();
  expect(calls('get', '/api/gl/cross-references')).toHaveLength(0);
});

it('shows each approved audit-rule field in a compact labeled table', async () => {
  await renderAs(<ControlsPage />, ME('finance'), baseRoutes);

  expect(screen.getByRole('columnheader', { name: 'Target and threshold' })).toBeInTheDocument();
  expect(screen.getByRole('columnheader', { name: 'Balance and scope' })).toBeInTheDocument();
  const row = screen.getByRole('row', { name: /Net sales variance/ });
  const text = row.textContent ?? '';
  for (const value of [
    'Configured: Net Sales',
    'absolute value > $10.00',
    'Store',
    '2026-11-01 – Ongoing',
    'All stores',
    'Order 100',
    'Continue after breach',
    'High',
    'Unassigned',
    'Active',
    'Revision 3',
    'Ontology Studio',
  ]) {
    expect(text).toContain(value);
  }
});

it('keeps approved rule changes in Ontology Studio instead of offering local mutations', async () => {
  await renderAs(<ControlsPage />, ME('finance'), baseRoutes);

  const ontologyStudioLink = await screen.findByRole('link', { name: 'Open Ontology Studio' });
  const ownershipNotice = ontologyStudioLink.closest('.alert');
  expect(ownershipNotice).not.toBeNull();
  expect(ownershipNotice).toHaveTextContent(
    'Audit rules are authored, reviewed, and published in Ontology Studio.'
  );
  expect(ownershipNotice).toHaveTextContent(
    'This screen displays the approved release used by Sales Audit.'
  );
  expect(ontologyStudioLink).toHaveAttribute('href', expect.stringContaining('view=rules'));
  for (const action of [
    'Create worksheet',
    'Save worksheet changes',
    'Submit for approval',
    'Approve rule',
    'Disable rule',
  ]) {
    expect(screen.queryByRole('button', { name: action })).not.toBeInTheDocument();
  }
  expect(calls('post', '/api/audit-rules')).toHaveLength(0);
  expect(calls('put', `/api/audit-rules/${rule.id}`)).toHaveLength(0);
});

it('explains an unavailable approved release without exposing integration exception details', async () => {
  await renderAs(<ControlsPage />, ME('finance'), {
    'GET /api/total-definitions': [],
    'GET /api/audit-rules': apiFailure(
      'Sales Audit configuration is unavailable: Ontology context refresh failed: HTTPStatusError',
      503
    ),
    'GET /api/foundation/location-traits': { items: [] },
  });

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Sales Audit rules are unavailable.');
  expect(alert).not.toHaveTextContent('HTTPStatusError');
  expect(within(alert).getByRole('link', { name: 'Open System Health' })).toHaveAttribute(
    'href',
    '/diagnostics/health'
  );
});

describe('approved total rule preview', () => {
  it('lets Finance preview a published rule against current totals without editing it', async () => {
    await renderAs(<ControlsPage />, ME('finance'), {
      ...baseRoutes,
      'GET /api/stores': ['S1'],
      'GET /api/audit-rules/rule-1/preview': {
        rule_name: rule.name,
        total_name: rule.total_name,
        comparison: rule.comparison,
        threshold: rule.threshold,
        threshold_currency: rule.threshold_currency,
        date_from: '2026-11-01',
        date_to: '2026-11-30',
        effective_start_date: '2026-11-01',
        effective_end_date: null,
        location_traits: [],
        execution_order: 100,
        stop_processing: false,
        balance_level: 'Store',
        evaluated: 1,
        would_breach: 1,
        sample_limit: 50,
        samples: [
          {
            store_id: 'S1',
            business_date: '2026-11-10',
            currency: 'USD',
            dimension: null,
            observed: '15.00',
            would_breach: true,
          },
        ],
      },
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/Preview approved rule · Net sales variance/)
    ).toBeInTheDocument();
    const previewFrom = screen.getByLabelText('From business date') as HTMLInputElement;
    const previewTo = screen.getByLabelText('Through business date') as HTMLInputElement;
    const shiftDate = (value: string, days: number) => {
      const date = new Date(`${value}T00:00:00Z`);
      date.setUTCDate(date.getUTCDate() + days);
      return date.toISOString().slice(0, 10);
    };
    expect(previewFrom).toHaveAttribute('max', previewTo.value);
    expect(previewFrom).toHaveAttribute('min', shiftDate(previewTo.value, -365));
    expect(previewTo).toHaveAttribute('min', previewFrom.value);
    expect(previewTo).toHaveAttribute('max', shiftDate(previewFrom.value, 365));
    await userEvent.click(screen.getByRole('button', { name: 'Run preview' }));
    await waitFor(() => expect(calls('get', '/api/audit-rules/rule-1/preview')).toHaveLength(1));
    expect(calls('get', '/api/audit-rules/rule-1/preview')[0][1]).toMatchObject({
      params: {
        date_from: expect.any(String),
        date_to: expect.any(String),
      },
    });
    expect(await screen.findByText('Balances evaluated')).toBeInTheDocument();
    expect(screen.getAllByText('Would trigger')).toHaveLength(2);
    expect(
      screen.queryByRole('button', { name: 'Save worksheet changes' })
    ).not.toBeInTheDocument();
  });

  it('keeps rule previews unavailable to Sales Auditors', async () => {
    await renderAs(<ControlsPage />, ME('viewer'), baseRoutes);
    expect(await screen.findByText('Net sales variance')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument();
  });
});
