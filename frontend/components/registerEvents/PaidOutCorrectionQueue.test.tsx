import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { RegisterEventCorrectionQueue } from '@/components/registerEvents/PaidOutCorrectionQueue';
import { apiFailure, renderAs } from '@/test/utils';

it('retries a failed register-event correction queue request', async () => {
  let attempts = 0;
  await renderAs(<RegisterEventCorrectionQueue />, undefined, {
    'GET /api/register-events/detail-corrections': () =>
      attempts++ === 0
        ? apiFailure('Temporary failure', 503)
        : {
            items: [
              {
                id: 'retry-adjustment',
                event_id: 'event-retry',
                proposed_values: {
                  before: { reason_code: null },
                  after: { reason_code: 'SAFE_DROP' },
                },
                rationale: 'Verified against register journal',
                status: 'Proposed',
                proposed_by: 'finance.maker',
                reviewed_by: null,
                reviewed_at: null,
                created_at: '2026-10-01T09:00:00Z',
                store_id: 'S1',
                business_date: '2026-10-01',
                register_id: 'R1',
                transaction_number: '1001',
                event_type: 'paid_in',
                amount: '20.00',
                currency: 'USD',
              },
            ],
            total: 1,
            pages: 1,
            page: 1,
            page_size: 25,
            status_counts: { Proposed: 1 },
          },
  });

  expect(await screen.findByRole('alert')).toHaveTextContent('Temporary failure');
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText(/S1 · 2026-10-01 · R1/)).toBeInTheDocument();
  expect(attempts).toBe(2);
});

it('keeps an empty register-event queue compact and links to its source workflow', async () => {
  await renderAs(<RegisterEventCorrectionQueue />, undefined, {
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      page: 1,
      page_size: 25,
      status_counts: { Proposed: 0, Approved: 0, Rejected: 0 },
    },
  });

  expect(await screen.findByText(/No corrections yet\./)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Review register events' })).toHaveAttribute(
    'href',
    '/register-events'
  );
  expect(
    screen.queryByRole('searchbox', { name: 'Search register-event correction queue' })
  ).toBeNull();
  expect(screen.queryByRole('button', { name: /Awaiting review/ })).toBeNull();
});

it('shows who reviewed a completed register-event correction in the queue', async () => {
  await renderAs(<RegisterEventCorrectionQueue />, undefined, {
    'GET /api/register-events/detail-corrections': {
      items: [
        {
          id: 'adj-1',
          event_id: 'event-1',
          proposed_values: {
            before: { reason_code: null },
            after: { reason_code: 'SAFE_DROP' },
          },
          rationale: 'Verified against register journal',
          status: 'Approved',
          proposed_by: 'finance.maker',
          reviewed_by: 'finance.checker',
          reviewed_at: '2026-10-01T10:00:00Z',
          created_at: '2026-10-01T09:00:00Z',
          store_id: 'S1',
          business_date: '2026-10-01',
          register_id: 'R1',
          transaction_number: '1001',
          event_type: 'paid_in',
          amount: '20.00',
          currency: 'USD',
        },
      ],
      total: 1,
      pages: 1,
      page: 1,
      page_size: 25,
      status_counts: { Approved: 1 },
    },
  });

  const row = (await screen.findByText('Approved', { selector: '.badge' })).closest('tr');
  expect(row).not.toBeNull();
  expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
  expect(within(row!).getByText(/Reviewed by finance\.checker/)).toBeInTheDocument();
});
