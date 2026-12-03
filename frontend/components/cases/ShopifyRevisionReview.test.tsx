import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShopifyRevisionReview } from './ShopifyRevisionReview';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';

describe('Shopify revision review', () => {
  it('requires rationale and submits a current evidence review', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(<ShopifyRevisionReview caseId="case1" onReviewed={reload} />, ME('finance'), {
      'POST /api/cases/case1/review-shopify-revisions': { status: 'Closed', verified: true },
    });
    const button = screen.getByRole('button', { name: 'Recheck and close case' });
    expect(button).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Verified corrected order'
    );
    await userEvent.click(button);
    await waitFor(() => expect(reload).toHaveBeenCalledOnce());
    expect(calls('post', '/api/cases/case1/review-shopify-revisions')[0][1]).toEqual({
      rationale: 'Verified corrected order',
    });
  });

  it('keeps the case open and rationale intact when reconciliation still has a discrepancy', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(<ShopifyRevisionReview caseId="case1" onReviewed={reload} />, ME('finance'), {
      'POST /api/cases/case1/review-shopify-revisions': apiFailure(
        'Bank settlement reconciliation still reports BANK_VARIANCE',
        409
      ),
    });
    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Verified corrected order'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Recheck and close case' }));
    expect(
      await screen.findByText('Bank settlement reconciliation still reports BANK_VARIANCE')
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Finance review rationale')).toHaveValue(
      'Verified corrected order'
    );
    expect(reload).not.toHaveBeenCalled();
  });

  it('uses a refund-specific verifier for a cancellation instead of generic close', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(
      <ShopifyRevisionReview caseId="case1" onReviewed={reload} cancellationNeedsRefund />,
      ME('finance')
    );
    expect(screen.getByText(/Cancellation does not prove that money moved/)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Verify refund lifecycle and close case' })
    ).toBeDisabled();
    expect(screen.getByLabelText('Finance review rationale')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Recheck and close case' })
    ).not.toBeInTheDocument();
  });
});
