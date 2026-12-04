import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import TransactionComments from '@/components/TransactionComments';
import { ME, calls, renderAs } from '@/test/utils';

const PATH = '/api/transactions/tx-1/comments';
const routes = {
  [`GET ${PATH}`]: { items: [], has_more: false },
  [`POST ${PATH}`]: {
    id: 'comment-1',
    text: 'Reviewed with the store team.',
    actor: 'audit.manager',
    created_at: '2026-10-02T10:00:00Z',
  },
};

describe('Transaction comments role access', () => {
  it('lets a Sales Auditor add an audited transaction comment', async () => {
    await renderAs(
      <TransactionComments transactionId="tx-1" />,
      ME('analyst', 'audit.manager'),
      routes
    );
    await screen.findByText('No comments yet.');
    expect(screen.getByText('Comments are permanent audit records.')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Add a comment'), 'Reviewed with the store team.');
    await userEvent.click(screen.getByRole('button', { name: 'Add comment' }));

    await waitFor(() => expect(calls('post', PATH)).toHaveLength(1));
    expect(calls('post', PATH)[0][1]).toEqual({ text: 'Reviewed with the store team.' });
  });

  it('keeps comment creation read-only for Viewer users', async () => {
    await renderAs(
      <TransactionComments transactionId="tx-1" />,
      ME('viewer', 'internal.auditor'),
      routes
    );
    await screen.findByText('No comments yet.');

    expect(screen.queryByLabelText('Add a comment')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add comment' })).not.toBeInTheDocument();
    expect(calls('post', PATH)).toHaveLength(0);
  });
});
