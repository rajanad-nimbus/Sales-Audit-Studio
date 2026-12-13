import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { AuditEventsView as AuditPage } from '@/components/audit/AuditEvents';
import { apiFailure, renderAs } from '@/test/utils';

const auditPage = '/api/audit/page?page=1&page_size=50';
const createdPage = '/api/audit/page?event_type=CASE_CREATED&page=1&page_size=50';
const resolvedPage = '/api/audit/page?event_type=CASE_RESOLVED&page=1&page_size=50';
const event = (id: string, event_type: string, description: string) => ({
  id,
  seq: Number(id),
  created_at: '2026-12-02T10:00:00Z',
  event_type,
  actor: 'auditor',
  object_type: 'Case',
  object_id: `case-${id}`,
  case_id: `case-${id}`,
  description,
  hash: `${id}`.repeat(64),
  prev_hash: null,
});

const intact = {
  checked: 12,
  intact: true,
  broken_events: 0,
  first_broken_seq: null,
  head_hash: 'a'.repeat(64),
  head_seq: 12,
};

it('does not report an empty audit trail as an intact hash chain', async () => {
  const { container } = await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: {
      items: [],
      total: 0,
      pages: 1,
      event_types: [],
    },
    'GET /api/audit/verify': {
      checked: 0,
      intact: true,
      broken_events: 0,
      first_broken_seq: null,
      head_hash: null,
      head_seq: 0,
    },
  });

  expect(await screen.findByText('Integrity not established.')).toBeInTheDocument();
  expect(await screen.findByText('No events recorded.')).toBeInTheDocument();
  expect(screen.queryByText('Chain intact.')).not.toBeInTheDocument();
  expect(container.querySelector('.ex-integrity')).not.toHaveClass('ok');
  expect(container.querySelector('.ex-integrity')).toHaveTextContent(
    'The trail has no events to check.'
  );
});

it('explains when the selected audit filters match no events', async () => {
  await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: {
      items: [],
      total: 0,
      pages: 1,
      event_types: ['CASE_CREATED'],
    },
    [`GET ${createdPage}`]: {
      items: [],
      total: 0,
      pages: 1,
      event_types: ['CASE_CREATED'],
    },
    'GET /api/audit/verify': intact,
  });

  expect(await screen.findByText('No events recorded.')).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('Event type'), 'CASE_CREATED');
  expect(await screen.findByText('No events match the filters.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Clear filters' })).toBeVisible();
});

it('clears prior events and ignores a late result after the audit filter changes', async () => {
  let finishCreated!: (value: unknown) => void;
  const { container } = await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: {
      items: [event('1', 'CASE_CREATED', 'Initial case event')],
      total: 1,
      pages: 1,
      event_types: ['CASE_CREATED', 'CASE_RESOLVED'],
    },
    [`GET ${createdPage}`]: () =>
      new Promise((resolve) => {
        finishCreated = resolve;
      }),
    [`GET ${resolvedPage}`]: {
      items: [event('3', 'CASE_RESOLVED', 'Current resolved event')],
      total: 1,
      pages: 1,
      event_types: ['CASE_CREATED', 'CASE_RESOLVED'],
    },
    'GET /api/audit/verify': intact,
  });

  expect(await screen.findByText('Initial case event')).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('Event type'), 'CASE_CREATED');
  expect(await screen.findByRole('status', { name: 'Loading audit trail' })).toBeInTheDocument();
  expect(screen.queryByText('Initial case event')).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText('Event type')).toHaveValue('CASE_CREATED'));

  await userEvent.selectOptions(screen.getByLabelText('Event type'), 'CASE_RESOLVED');
  expect(await screen.findByText('Current resolved event')).toBeInTheDocument();
  await act(async () => {
    finishCreated({
      items: [event('2', 'CASE_CREATED', 'Stale created event')],
      total: 1,
      pages: 1,
      event_types: ['CASE_CREATED', 'CASE_RESOLVED'],
    });
  });
  expect(screen.getByText('Current resolved event')).toBeInTheDocument();
  expect(screen.queryByText('Stale created event')).not.toBeInTheDocument();
  expect(container.querySelector('.ex-integrity')).toHaveTextContent(
    'events verified across the entire trail, regardless of current filters'
  );
});

it('retries a failed audit trail list', async () => {
  let attempts = 0;
  await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: () =>
      attempts++ === 0
        ? apiFailure('temporary outage', 503)
        : {
            items: [event('4', 'CASE_CREATED', 'Recovered audit event')],
            total: 1,
            pages: 1,
            event_types: ['CASE_CREATED'],
          },
    'GET /api/audit/verify': intact,
  });

  expect(await screen.findByText('Could not load the audit trail.')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Recovered audit event')).toBeInTheDocument();
  expect(attempts).toBe(2);
});

it('flags a broken hash chain and exposes the full event linkage for review', async () => {
  const currentEvent = {
    ...event('12', 'CASE_APPROVED', 'Approval recorded for case 12'),
    prev_hash: 'b'.repeat(64),
  };
  await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: {
      items: [currentEvent],
      total: 1,
      pages: 1,
      event_types: ['CASE_APPROVED'],
    },
    'GET /api/audit/verify': {
      checked: 12,
      intact: false,
      broken_events: 2,
      first_broken_seq: 11,
      head_hash: currentEvent.hash,
      head_seq: 12,
    },
  });

  expect(await screen.findByText('Full trail integrity problem.')).toBeInTheDocument();
  expect(
    screen.getByText(/2 event\(s\) do not match their recorded hash, starting at #11/)
  ).toBeInTheDocument();
  const row = screen.getByText('Approval recorded for case 12').closest('tr') as HTMLElement;
  await userEvent.click(row);
  const detail = screen.getByText(currentEvent.hash).closest('div')?.parentElement as HTMLElement;
  expect(within(detail).getByText(currentEvent.hash)).toBeInTheDocument();
  expect(within(detail).getByText(currentEvent.prev_hash)).toBeInTheDocument();
  expect(within(detail).getByTitle('case-12')).toBeInTheDocument();
});

it('shows a failed integrity check and lets the auditor retry it', async () => {
  const user = userEvent.setup();
  let attempts = 0;
  await renderAs(<AuditPage />, undefined, {
    [`GET ${auditPage}`]: {
      items: [],
      total: 0,
      pages: 1,
      event_types: [],
    },
    'GET /api/audit/verify': () => {
      attempts += 1;
      return attempts === 1
        ? apiFailure('Verification service unavailable', 503)
        : {
            ...intact,
          };
    },
  });

  expect(await screen.findByText('Integrity not verified.')).toBeInTheDocument();
  expect(screen.getByText('Verification could not be loaded.')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Retry verification' }));
  expect(await screen.findByText('Full audit chain intact.')).toBeInTheDocument();
  expect(attempts).toBe(2);
});
