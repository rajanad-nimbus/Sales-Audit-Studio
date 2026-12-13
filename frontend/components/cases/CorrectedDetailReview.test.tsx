import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CorrectedDetailReview, canReviewCorrectedDetail } from './CorrectedDetailReview';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';

const exceptions = [{ exception_type: 'SKU_NOT_FOUND', status: 'Open' }];
describe('Corrected detail review', () => {
  it('limits the action to Finance after amount review with complete supported findings', () => {
    expect(canReviewCorrectedDetail('finance', 'Open', false, false, exceptions)).toBe(true);
    for (const code of [
      'TENDER_MISSING',
      'TENDER_NOT_FOUND',
      'TENDER_REF_REQ',
      'TENDER_OVER_LIMIT',
      'REGISTER_NOT_FOUND',
      'CASHIER_NOT_FOUND',
      'STORE_NOT_FOUND',
    ]) {
      expect(
        canReviewCorrectedDetail('finance', 'Open', false, false, [
          { exception_type: code, status: 'Open' },
        ])
      ).toBe(true);
    }
    expect(
      canReviewCorrectedDetail('finance', 'Pending Validation', false, false, [
        { exception_type: 'REGISTER_NOT_FOUND', status: 'Open' },
      ])
    ).toBe(true);
    expect(canReviewCorrectedDetail('analyst', 'Open', false, false, exceptions)).toBe(false);
    expect(canReviewCorrectedDetail('finance', 'Open', true, false, exceptions)).toBe(false);
    expect(canReviewCorrectedDetail('finance', 'Open', false, true, exceptions)).toBe(false);
    expect(
      canReviewCorrectedDetail('finance', 'Open', false, false, [
        ...exceptions,
        { exception_type: 'TAX_MISMATCH', status: 'Open' },
      ])
    ).toBe(false);
  });

  it('requires rationale and submits it for a fresh check', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(
      <CorrectedDetailReview caseId="case1" lineageReady onReviewed={reload} />,
      ME('finance'),
      {
        'POST /api/cases/case1/review-corrected-detail': { status: 'Closed' },
      }
    );
    expect(screen.getByRole('heading', { name: 'Recheck linked transactions' })).toBeVisible();
    expect(
      screen.getByText(
        'Finance rechecks every linked transaction and confirms current Store Day totals before closing.'
      )
    ).toBeVisible();
    const button = screen.getByRole('button', { name: 'Recheck and close case' });
    expect(button).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Reviewed receipt detail'
    );
    await userEvent.click(button);
    await waitFor(() => expect(reload).toHaveBeenCalledOnce());
    expect(calls('post', '/api/cases/case1/review-corrected-detail')[0][1]).toEqual({
      rationale: 'Reviewed receipt detail',
    });
  });

  it('shows a failed recheck and keeps the rationale for another review', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(
      <CorrectedDetailReview caseId="case1" lineageReady onReviewed={reload} />,
      ME('finance'),
      {
        'POST /api/cases/case1/review-corrected-detail': apiFailure('The audit error remains', 409),
      }
    );
    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Reviewed receipt detail'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Recheck and close case' }));
    expect(await screen.findByText('The audit error remains')).toBeInTheDocument();
    expect(screen.getByLabelText('Finance review rationale')).toHaveValue(
      'Reviewed receipt detail'
    );
    expect(reload).not.toHaveBeenCalled();
  });

  it('offers a direct refresh when the parent lineage has changed', async () => {
    const reload = vi.fn(async () => {});
    await renderAs(
      <CorrectedDetailReview caseId="case1" lineageReady onReviewed={reload} />,
      ME('finance'),
      {
        'POST /api/cases/case1/review-corrected-detail': apiFailure(
          'Follow-up parent lineage changed; refresh the follow-up',
          409
        ),
        'POST /api/cases/case1/refresh-follow-up-lineage': { amount_needs_review: true },
      }
    );
    await userEvent.type(
      screen.getByLabelText('Finance review rationale'),
      'Reviewed receipt detail'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Recheck and close case' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Refresh transaction links' }));
    await waitFor(() => expect(reload).toHaveBeenCalledOnce());
    expect(calls('post', '/api/cases/case1/refresh-follow-up-lineage')).toHaveLength(1);
  });

  it('does not offer closure while transaction lineage is missing', async () => {
    await renderAs(
      <CorrectedDetailReview
        caseId="case1"
        lineageReady={false}
        onReviewed={vi.fn(async () => {})}
      />,
      ME('finance')
    );
    expect(screen.getByRole('heading', { name: 'Recheck linked transactions' })).toBeVisible();
    expect(
      screen.getByText(
        'Recheck is unavailable until complete linked transaction records are loaded. Context-only records cannot support case closure.'
      )
    ).toBeVisible();
    expect(screen.queryByLabelText('Finance review rationale')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Recheck and close case' })).toBeNull();
  });
});
