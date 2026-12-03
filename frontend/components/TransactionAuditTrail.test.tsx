import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import TransactionAuditTrail from '@/components/TransactionAuditTrail';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';
import { downloadBlob } from '@/lib/csv';

vi.mock('@/lib/csv', () => ({ downloadBlob: vi.fn() }));

const PATH = '/api/transactions/tx-1/audit-trail';
const base = { items: [], total: 0, page: 1, page_size: 25, pages: 1 };

describe('transaction export revision history', () => {
  it('pages through all transaction change events in the audit trail', async () => {
    const event = (id: string, description: string, seq: number) => ({
      id,
      seq,
      event_type: 'TRANSACTION_CORRECTED',
      actor: 'finance.user',
      object_type: 'Transaction',
      object_id: 'tx-1',
      case_id: null,
      description,
      before: { amount: '10.00' },
      after: { amount: '12.00' },
      created_at: '2026-10-01T10:00:00Z',
    });
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: ({ params } = {}) => {
        const page = Number(params?.page ?? 1);
        return {
          items: [
            event(
              page === 1 ? 'event-first' : 'event-last',
              page === 1 ? 'First correction' : 'Last correction',
              page
            ),
          ],
          total: 26,
          page,
          page_size: 25,
          pages: 2,
        };
      },
    });

    expect(await screen.findByText('First correction')).toBeVisible();
    expect(screen.getByText('Page 1 of 2 · 26 events')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Last correction')).toBeVisible();
    expect(screen.queryByText('First correction')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByText('First correction')).toBeVisible();
    expect(calls('get', PATH)).toHaveLength(3);
    expect(calls('get', PATH)[1][1]).toMatchObject({ params: { page: 2, page_size: 25 } });
  });

  it('shows recorded before and after values inline in the audit trail', async () => {
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: {
        items: [
          {
            id: 'event-change',
            seq: 2,
            event_type: 'TRANSACTION_CORRECTED',
            actor: 'finance.user',
            object_type: 'Transaction',
            object_id: 'tx-1',
            case_id: null,
            description: 'Transaction corrected',
            before: { amount: '10.00' },
            after: { amount: '12.00' },
            created_at: '2026-10-01T10:00:00Z',
          },
        ],
        total: 1,
        page: 1,
        page_size: 25,
        pages: 1,
      },
    });

    expect(await screen.findByRole('region', { name: 'Recorded change' })).toBeInTheDocument();
    expect(screen.getByText('10.00')).toBeInTheDocument();
    expect(screen.getByText('12.00')).toBeInTheDocument();
    expect(screen.queryByText('View recorded change')).not.toBeInTheDocument();
  });

  it('retries loading a transaction audit trail after a temporary failure', async () => {
    let attempts = 0;
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: () =>
        attempts++ === 0 ? apiFailure('Temporary audit trail outage', 503) : base,
    });

    expect(await screen.findByText('Temporary audit trail outage')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(
      await screen.findByText('No actions or changes are recorded for this transaction yet.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Export CSV' })).not.toBeInTheDocument();
    await waitFor(() => expect(attempts).toBe(2));
    expect(calls('get', PATH)).toHaveLength(2);
  });

  it('exports the full audit trail when events are available', async () => {
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: ({ params } = {}) =>
        params?.format === 'csv'
          ? new Blob(['event log'], { type: 'text/csv' })
          : {
              items: [
                {
                  id: 'event-1',
                  seq: 1,
                  event_type: 'TRANSACTION_RECEIVED',
                  actor: 'ingestion-service',
                  object_type: 'Transaction',
                  object_id: 'tx-1',
                  case_id: null,
                  description: 'Transaction received',
                  before: null,
                  after: null,
                  created_at: '2026-10-01T10:00:00Z',
                },
              ],
              total: 1,
              page: 1,
              page_size: 25,
              pages: 1,
            },
    });

    await screen.findAllByText('Transaction received');
    await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() => expect(calls('get', PATH)).toHaveLength(2));
    expect(calls('get', PATH)[1][1]).toMatchObject({
      params: { format: 'csv' },
      responseType: 'blob',
    });
    expect(downloadBlob).toHaveBeenCalledWith('transaction-tx-1-audit-trail.csv', expect.any(Blob));
  });

  it('shows delivery, acknowledgement, revision, retry and response details', async () => {
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: {
        ...base,
        export_revisions: [
          {
            id: 'item-1',
            batch_id: 'batch-1',
            destination: 'SalesAudit',
            dataset: 'oracle_poslog',
            object_version: 'content-v1',
            item_status: 'Delivered',
            batch_status: 'Acknowledged',
            created_at: '2026-10-01T09:00:00Z',
            sent_at: '2026-10-01T09:01:00Z',
            acknowledged_at: '2026-10-01T09:02:00Z',
            delivered_at: '2026-10-01T09:02:00Z',
            retries: 1,
            response_code: 200,
          },
        ],
        export_revisions_truncated: false,
      },
    });

    expect(await screen.findByRole('region', { name: 'Export revisions' })).toBeInTheDocument();
    expect(screen.getByText('Delivered · Acknowledged')).toBeInTheDocument();
    expect(screen.getByText(/revision content-v1/)).toBeInTheDocument();
    expect(screen.getByText(/1 retry attempt/)).toBeInTheDocument();
    expect(screen.getByText(/response 200/)).toBeInTheDocument();
    expect(screen.queryByText('No audit history yet.')).toBeNull();
  });

  it('shows failed deliveries with a warning status and continuation controls', async () => {
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: {
        ...base,
        export_revisions: [
          {
            id: 'item-failed',
            batch_id: 'batch-failed',
            destination: 'SalesAudit',
            dataset: 'rms_posu',
            object_version: 'content-v2',
            item_status: 'Failed',
            batch_status: 'Failed',
            created_at: '2026-10-01T09:00:00Z',
            sent_at: null,
            acknowledged_at: null,
            delivered_at: null,
            retries: 0,
            response_code: 500,
          },
        ],
        export_revisions_truncated: true,
      },
    });

    expect(await screen.findByText('Failed · Failed')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Older deliveries' })).toBeEnabled();
    expect(screen.getByText(/response 500/)).toBeInTheDocument();
  });

  it('pages through older transaction delivery records', async () => {
    await renderAs(<TransactionAuditTrail transactionId="tx-1" />, ME('finance'), {
      [`GET ${PATH}`]: ({ params } = {}) => ({
        ...base,
        export_revisions: [
          {
            id: `delivery-${params?.export_page ?? 1}`,
            batch_id: `batch-${params?.export_page ?? 1}`,
            destination: 'Finance',
            dataset: 'audited_transactions',
            object_version: `revision-${params?.export_page ?? 1}`,
            item_status: 'Delivered',
            batch_status: 'Acknowledged',
            created_at: '2026-10-01T09:00:00Z',
            sent_at: '2026-10-01T09:00:00Z',
            acknowledged_at: '2026-10-01T09:00:00Z',
            delivered_at: '2026-10-01T09:00:00Z',
            retries: 0,
            response_code: 200,
          },
        ],
        export_revisions_truncated: Number(params?.export_page ?? 1) === 1,
        export_revisions_page: Number(params?.export_page ?? 1),
        export_revisions_page_size: 50,
      }),
    });

    expect(await screen.findByText(/revision revision-1/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Older deliveries' }));
    expect(await screen.findByText(/revision revision-2/)).toBeInTheDocument();
    expect(calls('get', PATH)[1][1]).toMatchObject({
      params: { page: 1, page_size: 25, export_page: 2, export_page_size: 50 },
    });
  });
});
