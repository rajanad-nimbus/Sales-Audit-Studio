import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { TenderTypes } from '@/components/settings/TenderTypes';
import { ME, renderAs } from '@/test/utils';

const LISTING = {
  known_codes: ['Card', 'Cash', 'Voucher'],
  groups: ['Cash', 'Card', 'Voucher', 'Other'],
  items: [
    {
      id: 't1',
      code: 'Cash',
      name: 'Physical cash',
      active: true,
      tender_group: 'Cash',
      requires_reference: false,
      max_amount: '500.00',
      oracle_non_merch_code: 'CASH',
      tender_lines: 42,
    },
  ],
};

describe('TenderTypes', () => {
  it('lists each tender with its group, reference rule, limit and use', async () => {
    await renderAs(<TenderTypes />, ME('analyst'), { 'GET /api/tender-types': LISTING });

    expect(screen.getByText(/Tender records are ERP-owned/)).toBeVisible();
    const row = (await screen.findByText('Cash · Physical cash')).closest('tr') as HTMLElement;
    expect(within(row).getByText('CASH')).toBeInTheDocument();
    expect(screen.getByText('External code')).toBeInTheDocument();
    expect(screen.queryByText(/Oracle|ReSA|RMS|Item Master/i)).not.toBeInTheDocument();
    expect(within(row).getByText('Optional')).toBeInTheDocument();
    expect(within(row).getByText('$500.00')).toBeInTheDocument();
    expect(within(row).getByText('42')).toBeInTheDocument();
    expect(within(row).getByText('Active')).toBeInTheDocument();
  });

  it('keeps tender records read-only for Finance and provides the ERP sync path', async () => {
    await renderAs(<TenderTypes />, ME('finance'), { 'GET /api/tender-types': LISTING });
    await screen.findByText('Cash · Physical cash');
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
    expect(screen.queryByText('Add a tender type')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload ERP batch' })).toHaveAttribute(
      'href', '/imports?tab=foundation&foundation_tab=tenders'
    );
    expect(screen.queryByRole('button', { name: /package/i })).not.toBeInTheDocument();
  });

  it('explains which tender checks wait for the first ERP sync', async () => {
    await renderAs(
      <TenderTypes />,
      ME('analyst'),
      { 'GET /api/tender-types': { known_codes: ['Card', 'Cash'], groups: [], items: [] } }
    );

    expect(await screen.findByText('No tender types defined')).toBeVisible();
    expect(
      screen.getByText(
        'Tender-type reference checks are inactive until ERP tender data is synchronized. Missing tender detail checks still run.'
      )
    ).toBeVisible();
    expect(screen.queryByText(/Every tender is accepted until you define the first one/)).toBeNull();
    expect(screen.queryByRole('link', { name: 'Upload ERP batch' })).toBeNull();
  });
});
