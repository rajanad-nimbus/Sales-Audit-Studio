import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import ExportsPage from '@/app/exports/page';
import { ME, calls, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const destinations = [
  { id: 'erp-1', name: 'Finance ERP', kind: 'file', format: 'json', enabled: true, config: {} },
];

const batch = (status: 'Pending' | 'Failed' | 'Cancelled') => ({
  id: 'batch-12345678',
  destination: 'Finance ERP',
  dataset: 'resolutions',
  status,
  record_count: 2,
  payload_hash: 'abcdef0123456789',
  created_by: 'finance@example.test',
  created_at: '2026-10-01T12:00:00Z',
  sent_at: status === 'Failed' || status === 'Cancelled' ? '2026-10-01T12:01:00Z' : null,
  acked_at: null,
  response_code: status === 'Failed' ? 504 : null,
  response_ref: null,
  error: status === 'Failed' ? 'Receiver timed out before confirming receipt' : null,
  retries: 0,
  backposted_count: 0,
});

const showAll = () =>
  userEvent.click(screen.getByRole('button', { name: /^Show \d+ other datasets$/ }));

async function openExports(initialStatus: 'Pending' | 'Failed', postRoutes: Routes = {}) {
  let currentBatch = batch(initialStatus);
  const view = await renderAs(<ExportsPage />, ME('finance', 'finance@example.test'), {
    'GET /api/me/preferences': {},
    'GET /api/exports/destinations': destinations,
    'GET /api/exports/batches/history': () => ({ items: [currentBatch], has_more: false }),
    'GET /api/exports/tracking': {
      kind: 'records',
      summary: { delivered: 0, in_batch: 0, waiting: 2, not_eligible: 0 },
      items: [],
      total: 0,
      page: 1,
      pages: 1,
    },
    ...postRoutes,
  });
  if (initialStatus === 'Failed') {
    await screen.findByText('Receiver timed out before confirming receipt');
  } else {
    await screen.findByRole('button', { name: 'Recover interrupted attempt' });
  }
  await screen.findByRole('heading', { name: 'Export history' });
  return {
    ...view,
    setBatch: (nextStatus: 'Pending' | 'Failed' | 'Cancelled') => {
      currentBatch = { ...currentBatch, status: nextStatus };
    },
  };
}

describe('Exports workspace: uncertain delivery handling', () => {
  it('uses generic names for export options without exposing vendor product labels', async () => {
    await openExports('Failed');

    expect(screen.getByText('Dataset', { selector: 'p' })).toBeInTheDocument();
    expect(screen.getByText('Destination', { selector: 'p' })).toBeInTheDocument();
    expect(
      screen.getByText(
        'Back-posts resolve after their Store Day. Exports keep the original business date and reason.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByText(/Choose what to send|Choose where to send it/)).toBeNull();
    expect(
      screen.getByRole('radio', { name: /Audited, versioned Store Day totals for Finance/i })
    ).toBeInTheDocument();
    await showAll();
    expect(screen.getByRole('radio', { name: /Reference data: tenders/ })).toBeInTheDocument();
    expect(
      screen.getByRole('radio', { name: /Merchandising sales and returns/ })
    ).toBeInTheDocument();
    expect(screen.queryByText(/Oracle|ReIM|RMS|POSU|SAGETREF/)).toBeNull();
  });

  it('shows only audited transactions and totals until the other datasets are asked for', async () => {
    await openExports('Failed');

    const shown = screen
      .getAllByRole('radio', { name: /./ })
      .filter((r) => r.closest('[aria-label="Dataset"]'));
    expect(shown.map((r) => r.querySelector('b')?.textContent)).toEqual([
      'Audited transactions',
      'Audited totals',
    ]);
    expect(screen.getByRole('radio', { name: /Audited transactions/ })).toHaveAttribute(
      'aria-checked',
      'true'
    );

    await userEvent.click(screen.getByRole('button', { name: 'Show 23 other datasets' }));
    expect(screen.getByRole('radio', { name: /POS transaction file/ })).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('button', { name: 'Show only audited transactions and totals' })
    );
    expect(screen.queryByRole('radio', { name: /POS transaction file/ })).toBeNull();
  });

  it('previews ReIM escheatment invoices with the saved voucher recipient', async () => {
    await openExports('Failed', {
      'POST /api/exports/run': {
        dry_run: true,
        count: 1,
        sample: [
          {
            invoice_category: 'Escheatment',
            voucher_number: 'V-100',
            recipient: { destination_type: 'RetailerIncome', income_partner: 'INCOME-001' },
          },
        ],
        waiting: { current: 1, backposted: 0, business_dates: [] },
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Escheated voucher liabilities/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'erp-1',
      dataset: 'reim_escheatment_invoices',
      dry_run: true,
    });
    expect(await screen.findByText('V-100')).toBeInTheDocument();
  });

  it('previews audited sales totals for delivery to the financial system', async () => {
    window.history.replaceState(null, '', '/exports?dataset=audited_totals');
    await openExports('Failed', {
      'POST /api/exports/run': {
        dry_run: true,
        count: 2,
        sample: [
          { store_id: 'S1', business_date: '2026-10-01', total_name: 'Net Sales', amount: '12.00' },
        ],
        waiting: { current: 2, backposted: 0, business_dates: [] },
      },
    });

    expect(screen.getByRole('radio', { name: /Audited totals/ })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    expect(screen.queryByRole('radio', { name: /Adjustments/ })).not.toBeInTheDocument();
    const exportButton = screen.getByRole('button', { name: 'Export audited totals' });
    expect(exportButton).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'erp-1',
      dataset: 'audited_totals',
      dry_run: true,
    });
    expect(await screen.findByText('Net Sales')).toBeInTheDocument();
    expect(exportButton).toBeEnabled();
    await userEvent.click(screen.getByRole('radio', { name: 'Current day only' }));
    expect(exportButton).toBeDisabled();
    expect(calls('post', '/api/exports/run')).toHaveLength(1);
    window.history.replaceState(null, '', '/');
  });

  it('previews the next inventory reservation file', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        { id: 'orin-1', name: 'RMS Inventory', kind: 'file', format: 'flat', enabled: true },
      ],
      'POST /api/exports/run': {
        dry_run: true,
        count: 2,
        sample: [{ item: 'SKU-1', item_status: 'LIN' }],
        waiting: { current: 2, backposted: 0, business_dates: [] },
        file_unit: { store_id: '0000000123', business_date: '2026-11-01' },
        preview_note: 'Preview shows the next eligible store/day ORIN file.',
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Inventory reservations/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(await screen.findByText(/next eligible store\/day ORIN file/)).toBeInTheDocument();
    expect(screen.getByText(/Store 0000000123, business date 2026-11-01/)).toBeInTheDocument();
    expect(calls('post', '/api/exports/run')).toHaveLength(1);
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'orin-1',
      dataset: 'inventory_reservations',
      dry_run: true,
      scope: 'all',
    });
  });

  it('previews merchandising sales with a flat-file destination', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'rms-1',
          name: 'RMS Production',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'RMS',
          config: {},
        },
      ],
      'POST /api/exports/run': {
        dry_run: true,
        count: 1,
        sample: [{ item: 'SKU-1', transaction_type: 'S', quantity: '2.0000' }],
        waiting: { current: 1, backposted: 0, business_dates: [] },
        file_unit: { store_id: '0000000042', business_date: '2026-11-01' },
        preview_note: 'Preview shows the next eligible store/day RMS POSU file.',
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Merchandising sales and returns/ }));
    expect(screen.getByRole('button', { name: 'Preview' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(await screen.findByText(/next eligible store\/day RMS POSU file/)).toBeInTheDocument();
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'rms-1',
      dataset: 'rms_posu',
      dry_run: true,
      scope: 'all',
    });
    expect(await screen.findByText('SKU-1')).toBeInTheDocument();
  });

  it('previews the selected tender reference file for a Sales Audit destination', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sales-audit-1',
          name: 'Oracle',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SalesAudit',
          config: {},
        },
      ],
      'POST /api/exports/run': {
        dry_run: true,
        count: 2,
        sample: [{ non_merch_code: 'CASH' }, { non_merch_code: 'VISA01' }],
        waiting: { current: 2, backposted: 0, business_dates: [] },
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Reference data: tenders/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'sales-audit-1',
      dataset: 'sagetref_tenders',
      dry_run: true,
    });
    expect(await screen.findByText('VISA01')).toBeInTheDocument();
  });

  it('previews a selectable Oracle partner reference file for sales audit', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sales-audit-1',
          name: 'Oracle',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SalesAudit',
          config: {},
        },
      ],
      'POST /api/exports/run': {
        dry_run: true,
        count: 1,
        sample: [{ partner_type: 'VENDOR', partner_id: '1001' }],
        waiting: { current: 1, backposted: 0, business_dates: [] },
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Reference data: partners/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'sales-audit-1',
      dataset: 'sagetref_partners',
      dry_run: true,
    });
  });

  it('offers the Oracle SAGETREF code-type reference dataset', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sales-audit-1',
          name: 'Oracle',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SalesAudit',
          config: {},
        },
      ],
    });

    await showAll();
    expect(screen.getByRole('radio', { name: /Reference data: system codes/ })).toBeInTheDocument();
  });

  it('offers the Oracle SAGETREF currency reference dataset', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sales-audit-1',
          name: 'Oracle',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SalesAudit',
          config: {},
        },
      ],
    });

    await showAll();
    expect(screen.getByRole('radio', { name: /Reference data: currencies/ })).toBeInTheDocument();
  });

  it('offers the Oracle SAGETREF error information dataset', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sales-audit-1',
          name: 'Oracle',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SalesAudit',
          config: {},
        },
      ],
    });

    await showAll();
    expect(screen.getByRole('radio', { name: /Reference data: audit errors/ })).toBeInTheDocument();
  });

  it('previews inventory quantity revisions with a flat-file destination', async () => {
    await openExports('Failed', {
      'GET /api/exports/destinations': [
        {
          id: 'sim-1',
          name: 'Oracle SIM',
          kind: 'file',
          format: 'flat',
          enabled: true,
          target_application: 'SIM',
          config: {},
        },
      ],
      'POST /api/exports/run': {
        dry_run: true,
        count: 1,
        sample: [{ transaction_number: '1234', transaction_type: 'SALES', revision_number: 2 }],
        waiting: { current: 1, backposted: 0, business_dates: [] },
        file_unit: { store_id: '0000000042', business_date: '2026-11-01' },
        preview_note: 'Preview shows the next eligible store/day SIMT file.',
      },
    });

    await showAll();
    await userEvent.click(screen.getByRole('radio', { name: /Inventory quantity revisions/ }));
    expect(screen.getByRole('button', { name: 'Preview' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(calls('post', '/api/exports/run')).toHaveLength(1));
    expect(calls('post', '/api/exports/run')[0][1]).toMatchObject({
      destination_id: 'sim-1',
      dataset: 'sim_revisions',
      dry_run: true,
      scope: 'all',
    });
    expect(await screen.findByText('1234')).toBeInTheDocument();
  });

  it('requires worker-stop confirmation and evidence before recovering a Pending attempt', async () => {
    const page = await openExports('Pending', {
      'POST /api/exports/batches/batch-12345678/recover': (config) => {
        expect(config?.data).toEqual({
          worker_stopped: true,
          evidence: 'Worker process stopped and delivery log reviewed',
        });
        page.setBatch('Failed');
        return {};
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Recover interrupted attempt' }));
    const recover = screen.getByRole('button', { name: 'Recover interrupted attempt' });
    expect(recover).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Evidence worker stopped'),
      'Worker process stopped and delivery log reviewed'
    );
    expect(recover).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox', { name: /Worker stopped/ }));
    expect(recover).toBeEnabled();
    await userEvent.click(recover);

    await waitFor(() =>
      expect(calls('post', '/api/exports/batches/batch-12345678/recover')).toHaveLength(1)
    );
    expect(
      await screen.findByText(/Attempt recovered\. Reconcile the downstream outcome/)
    ).toBeInTheDocument();
  });

  it('requires receiver evidence before releasing a failed batch as not received', async () => {
    const page = await openExports('Failed', {
      'POST /api/exports/batches/batch-12345678/reconcile': (config) => {
        expect(config?.data).toEqual({
          outcome: 'not_received',
          evidence: 'Receiver confirmed batch was not ingested',
        });
        page.setBatch('Cancelled');
        return { released: 2 };
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Reconcile outcome' }));
    const release = screen.getByRole('button', { name: 'Not received: release' });
    expect(release).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Evidence of downstream outcome'),
      'Receiver confirmed batch was not ingested'
    );
    expect(release).toBeEnabled();
    await userEvent.click(release);

    await waitFor(() =>
      expect(calls('post', '/api/exports/batches/batch-12345678/reconcile')).toHaveLength(1)
    );
    expect(calls('post', '/api/exports/batches/batch-12345678/reconcile')[0][1]).toEqual({
      outcome: 'not_received',
      evidence: 'Receiver confirmed batch was not ingested',
    });
    expect(await screen.findByText(/Batch cancelled\. 2 record\(s\) released/)).toBeInTheDocument();
  });

  it('requires receiver evidence before marking a failed batch as received', async () => {
    const page = await openExports('Failed', {
      'POST /api/exports/batches/batch-12345678/reconcile': (config) => {
        expect(config?.data).toEqual({
          outcome: 'received',
          evidence: 'Receiver located reference ERP-7781',
        });
        page.setBatch('Cancelled');
        return {};
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Reconcile outcome' }));
    const received = screen.getByRole('button', { name: 'Received: mark delivered' });
    expect(received).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Evidence of downstream outcome'),
      'Receiver located reference ERP-7781'
    );
    expect(received).toBeEnabled();
    await userEvent.click(received);

    await waitFor(() =>
      expect(calls('post', '/api/exports/batches/batch-12345678/reconcile')).toHaveLength(1)
    );
    expect(calls('post', '/api/exports/batches/batch-12345678/reconcile')[0][1]).toEqual({
      outcome: 'received',
      evidence: 'Receiver located reference ERP-7781',
    });
    expect(await screen.findByText('Batch marked received.')).toBeInTheDocument();
  });
});
