import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { it, expect } from 'vitest';
import CorrectionsPage from '@/app/corrections/page';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';

it('retries the correction queue after a failed request without changing filters', async () => {
  let attempts = 0;
  const row = {
    id: 'retry-correction',
    transaction_id: 'tx-retry',
    adjustment_type: 'Item',
    proposed_values: { line_no: 2, before_item_code: 'OLD', item: 'NEW' },
    rationale: 'Receipt confirms the correction.',
    status: 'Proposed',
    proposed_by: 'auditor.one',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'reviewer'), {
    'GET /api/transaction-adjustments': () =>
      attempts++ === 0
        ? apiFailure('Temporary failure', 503)
        : { items: [row], total: 1, pages: 1, status_counts: { Proposed: 1 } },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });

  expect(await screen.findByRole('alert')).toHaveTextContent('Temporary failure');
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Product line 2 code becomes NEW')).toBeInTheDocument();
  expect(screen.getByText('retry-correction')).toBeVisible();
  expect(attempts).toBe(2);
});

it('lets Sales Auditors review corrections and open the proposal workflow', async () => {
  await renderAs(<CorrectionsPage />, ME('analyst', 'sales.auditor'), {
    'GET /api/transaction-adjustments': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });

  expect(await screen.findByRole('heading', { name: 'Corrections' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'New correction' })).toBeInTheDocument();
});

it('prevents a maker from approving their own detail addition or tender amount correction', async () => {
  const row = {
    id: 'a',
    transaction_id: 't',
    adjustment_type: 'ItemAddition',
    proposed_values: { item_code: 'SKU', quantity: '1', unit_price: '10' },
    rationale: 'Receipt',
    status: 'Proposed',
    proposed_by: 'maker',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  const tenderAmountRow = {
    ...row,
    id: 'tender-amount',
    adjustment_type: 'TenderAmount',
    proposed_values: { tender_id: 'card-row', before_amount: '2.00', amount: '8.00' },
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'maker'), {
    'GET /api/transaction-adjustments': {
      items: [row, tenderAmountRow],
      total: 2,
      pages: 1,
      status_counts: { Proposed: 2 },
    },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });
  expect(await screen.findByText('Item Addition')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('Item Addition'));
  expect(await screen.findByText('Receipt')).toBeInTheDocument();
  const approve = await screen.findByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAttribute(
    'title',
    'A different Finance user must approve this correction.'
  );
  expect(within(approve.closest('tr')!).getByRole('button', { name: 'Reject' })).toBeEnabled();

  await userEvent.click(screen.getByText('Tender Amount'));
  expect(screen.getByText('Tender amount $2.00 → $8.00')).toBeInTheDocument();
  const tenderAmountApprove = await screen.findByRole('button', { name: 'Approve' });
  expect(tenderAmountApprove).toBeDisabled();
  expect(tenderAmountApprove).toHaveAttribute(
    'title',
    'A different Finance user must approve this correction.'
  );
});

it('requires a different reviewer to approve a deletion', async () => {
  const row = {
    id: 'delete',
    transaction_id: 't',
    adjustment_type: 'DeleteTransaction',
    proposed_values: { confirmation: 'DELETE' },
    rationale: 'Duplicate',
    status: 'Proposed',
    proposed_by: 'maker',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'maker'), {
    'GET /api/transaction-adjustments': {
      items: [row],
      total: 1,
      pages: 1,
      status_counts: { Proposed: 1 },
    },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });
  expect(await screen.findByText('Delete Transaction')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('Delete Transaction'));
  expect(await screen.findByRole('button', { name: 'Approve' })).toBeDisabled();
  expect(
    screen.getByText('A different Finance user must approve this correction.')
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled();
});

it('allows a different Finance reviewer to approve a deletion', async () => {
  const row = {
    id: 'delete',
    transaction_id: 't',
    adjustment_type: 'DeleteTransaction',
    proposed_values: { confirmation: 'DELETE' },
    rationale: 'Duplicate',
    status: 'Proposed',
    proposed_by: 'maker',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'reviewer'), {
    'GET /api/transaction-adjustments': {
      items: [row],
      total: 1,
      pages: 1,
      status_counts: { Proposed: 1 },
    },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });
  expect(await screen.findByText('Delete Transaction')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('Delete Transaction'));
  expect(await screen.findByRole('button', { name: 'Approve' })).toBeEnabled();
});

it('lets Finance reject a proposed transaction correction and refreshes its recorded status', async () => {
  let status = 'Proposed';
  let rejectionBody: unknown;
  const row = {
    id: 'item-addition-1',
    transaction_id: 't1',
    adjustment_type: 'ItemAddition',
    proposed_values: { item_code: 'SKU-1', quantity: '1', unit_price: '10.00' },
    rationale: 'Verified against the receipt.',
    status,
    proposed_by: 'auditor@example.test',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'finance.reviewer'), {
    'GET /api/transaction-adjustments': () => ({
      items: [
        {
          ...row,
          status,
          reviewed_by: status === 'Rejected' ? 'finance.reviewer' : null,
          review_reason: status === 'Rejected' ? 'Receipt shows a different tender.' : null,
        },
      ],
      total: 1,
      pages: 1,
      status_counts: { [status]: 1 },
    }),
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
    'POST /api/transaction-adjustments/item-addition-1/reject': (config) => {
      rejectionBody = config?.data;
      status = 'Rejected';
      return { id: 'item-addition-1', status };
    },
  });

  await userEvent.click(await screen.findByText('Item Addition'));
  await userEvent.click(await screen.findByRole('button', { name: 'Reject' }));
  const reason = screen.getByRole('textbox', { name: 'Reason for rejection' });
  const submitRejection = screen.getByRole('button', { name: 'Submit rejection' });
  expect(submitRejection).toBeDisabled();
  await userEvent.type(reason, 'Receipt shows a different tender.');
  expect(submitRejection).toBeEnabled();
  await userEvent.click(submitRejection);

  expect(await screen.findByText('Correction rejected.')).toBeInTheDocument();
  expect(await screen.findByText('Rejected', { selector: '.badge' })).toBeInTheDocument();
  expect(
    await screen.findByText('Receipt shows a different tender.', { exact: true })
  ).toBeInTheDocument();
  expect((await screen.findAllByText('finance.reviewer')).length).toBeGreaterThan(0);
  expect(calls('post', '/api/transaction-adjustments/item-addition-1/reject')).toHaveLength(1);
  expect(rejectionBody).toEqual({ reason: 'Receipt shows a different tender.' });
});

it('requires a different Finance user to approve a Product code replacement', async () => {
  const row = {
    id: 'product-line-maker-checker',
    transaction_id: 'tx-404',
    adjustment_type: 'Item',
    proposed_values: {
      line_no: 3,
      before_item_code: 'UNKNOWN-SKU-17',
      item: 'SKU-REPLACEMENT-17',
    },
    rationale: 'Receipt evidence confirms the intended Product code.',
    status: 'Proposed',
    proposed_by: 'finance.maker',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'finance.maker'), {
    'GET /api/transaction-adjustments': {
      items: [row],
      total: 1,
      pages: 1,
      status_counts: { Proposed: 1 },
    },
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });

  await userEvent.click(await screen.findByText('Product code', { exact: true }));
  const approve = await screen.findByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAttribute(
    'title',
    'A different Finance user must approve this correction.'
  );
  expect(
    within(approve.closest('tr')!).getByText(
      'A different Finance user must approve this correction.'
    )
  ).toBeVisible();
  expect(
    calls('post', '/api/transaction-adjustments/product-line-maker-checker/approve')
  ).toHaveLength(0);
});

it('lets an independent Finance reviewer approve a Product line correction', async () => {
  let status = 'Proposed';
  const row = {
    id: 'product-line-correction-1',
    transaction_id: 'tx-404',
    adjustment_type: 'Item',
    proposed_values: {
      line_no: 3,
      before_item_code: 'UNKNOWN-SKU-17',
      item: 'SKU-REPLACEMENT-17',
    },
    rationale: 'Receipt evidence confirms the intended Product code.',
    status,
    proposed_by: 'auditor.one',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'finance.reviewer'), {
    'GET /api/transaction-adjustments': () => ({
      items: [
        {
          ...row,
          status,
          reviewed_by: status === 'Approved' ? 'finance.reviewer' : null,
        },
      ],
      total: 1,
      pages: 1,
      status_counts: { [status]: 1 },
    }),
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
    'POST /api/transaction-adjustments/product-line-correction-1/approve': () => {
      status = 'Approved';
      return { id: row.id, status };
    },
  });

  expect(await screen.findByText('Product line 3 code becomes SKU-REPLACEMENT-17')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('Product code', { exact: true }));
  expect(await screen.findByText(row.rationale)).toBeVisible();
  expect(screen.getByText('Previous Product code')).toBeVisible();
  expect(screen.getByText('UNKNOWN-SKU-17')).toBeVisible();
  expect(screen.getByText('Replacement Product')).toBeVisible();
  expect(screen.getByText('SKU-REPLACEMENT-17')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Open transaction' })).toHaveAttribute(
    'href',
    '/transactions/tx-404'
  );
  await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));

  expect(await screen.findByText('Correction approved.')).toBeVisible();
  expect(await screen.findByText('Approved', { selector: '.badge' })).toBeVisible();
  expect(
    screen.getByText(
      'Re-audit the affected transaction and re-total its Store Day. Review any linked cases against the updated evidence.'
    )
  ).toBeVisible();
  expect((await screen.findAllByText('finance.reviewer')).length).toBeGreaterThan(0);
  expect(
    calls('post', '/api/transaction-adjustments/product-line-correction-1/approve')
  ).toHaveLength(1);
});

it('shows audit and Store Day next steps after Finance approves an amount correction', async () => {
  let status = 'Proposed';
  const row = {
    id: 'amount-correction-1',
    transaction_id: 'tx-amount-1',
    adjustment_type: 'Amount',
    proposed_values: { amount_delta: '-5.00' },
    rationale: 'Receipt confirms a five dollar overstatement.',
    status,
    proposed_by: 'auditor.one',
    reviewed_by: null,
    created_at: '2026-10-01T10:00:00Z',
  };
  await renderAs(<CorrectionsPage />, ME('finance', 'finance.reviewer'), {
    'GET /api/transaction-adjustments': () => ({
      items: [
        {
          ...row,
          status,
          reviewed_by: status === 'Approved' ? 'finance.reviewer' : null,
        },
      ],
      total: 1,
      pages: 1,
      status_counts: { [status]: 1 },
    }),
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
    'POST /api/transaction-adjustments/amount-correction-1/approve': () => {
      status = 'Approved';
      return { id: row.id, status };
    },
  });

  await userEvent.click(await screen.findByText('Amount -$5.00'));
  await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));

  expect(await screen.findByText('Correction approved.')).toBeVisible();
  expect(
    await screen.findByText(
      'Re-audit the affected transaction and re-total its Store Day. Review any linked cases against the updated evidence.'
    )
  ).toBeVisible();
});

it('keeps the selected status when an earlier queue request finishes late', async () => {
  let finishFirst!: (value: unknown) => void;
  let calls = 0;
  const result = (name: string) => ({
    items: [
      {
        id: name,
        transaction_id: 't',
        adjustment_type: 'Amount',
        proposed_values: { amount_delta: 1 },
        rationale: name,
        status: name,
        proposed_by: 'reviewer',
        created_at: '2026-10-01T10:00:00Z',
      },
    ],
    total: 1,
    pages: 1,
    status_counts: { Proposed: 1, Approved: 1 },
  });
  await renderAs(<CorrectionsPage />, ME('finance'), {
    'GET /api/transaction-adjustments': () =>
      ++calls === 1
        ? new Promise((resolve) => {
            finishFirst = resolve;
          })
        : result('Approved'),
    'GET /api/register-events/detail-corrections': {
      items: [],
      total: 0,
      pages: 1,
      status_counts: {},
    },
  });
  await waitFor(() => expect(calls).toBe(1));
  await userEvent.click(screen.getAllByText('Approved 0').at(-1)!);
  await screen.findByText('Approved', { selector: '.badge' });
  finishFirst(result('Proposed'));
  await waitFor(() =>
    expect(screen.queryByText('Proposed', { selector: '.badge' })).not.toBeInTheDocument()
  );
});

it('shows the register-event review queue only to a Finance or IT reviewer who can open Register Events', async () => {
  const empty = { items: [], total: 0, pages: 1, status_counts: {} };
  const registerEvents = {
    key: 'register-events',
    path: '/register-events',
    label: 'Register Events',
    group: 'Store Day Audit',
    allowed: true,
    roles: [],
  };
  const routes = {
    'GET /api/transaction-adjustments': empty,
    'GET /api/register-events/detail-corrections': empty,
  };

  const auditor = await renderAs(
    <CorrectionsPage />,
    ME('analyst', 'sales.auditor', { screens: [registerEvents] }),
    routes
  );
  expect(await screen.findByRole('heading', { name: 'Corrections' })).toBeVisible();
  expect(screen.queryByText(/Register-event correction review/)).not.toBeInTheDocument();
  expect(calls('get', '/api/register-events/detail-corrections')).toHaveLength(0);
  auditor.unmount();

  await renderAs(
    <CorrectionsPage />,
    ME('finance', 'reviewer', { screens: [registerEvents] }),
    routes
  );
  expect(await screen.findByText(/Register-event correction review/)).toBeInTheDocument();
});
