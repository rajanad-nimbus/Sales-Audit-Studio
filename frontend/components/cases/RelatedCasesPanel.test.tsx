import { describe, expect, it, vi } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ME, renderAs } from '@/test/utils';
import { RelatedCasesPanel } from './RelatedCasesPanel';

const labels = {
  labelCaseType: (value: string) => value,
  labelException: (value: string) => value,
};

describe('RelatedCasesPanel', () => {
  it('shows loading while exact transaction lineage is checked', async () => {
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={null}
        loading
        error={false}
        showTenderPaymentNote={false}
        onRetry={vi.fn()}
      />,
      ME('finance')
    );

    expect(screen.getByText('Checking shared transaction records…')).toBeVisible();
  });

  it('identifies incomplete lineage and offers retry when lookup fails', async () => {
    const onRetry = vi.fn();
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={null}
        loading={false}
        error
        showTenderPaymentNote={false}
        onRetry={onRetry}
      />,
      ME('finance')
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Lineage may be incomplete');
    await userEvent.click(screen.getByRole('button', { name: 'Retry related cases' }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it('does not present missing lineage as proof that no related cases exist', async () => {
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={{ linked: false, items: [], has_more: false, next_cursor: null }}
        loading={false}
        error={false}
        showTenderPaymentNote={false}
        onRetry={vi.fn()}
      />,
      ME('finance')
    );

    expect(screen.getByText('Transaction lineage is unavailable.')).toBeVisible();
    expect(screen.queryByText('No other cases share these transactions.')).not.toBeInTheDocument();
  });

  it('shows an explicit empty result only when exact lineage was checked', async () => {
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={{ linked: true, items: [], has_more: false, next_cursor: null }}
        loading={false}
        error={false}
        showTenderPaymentNote={false}
        onRetry={vi.fn()}
      />,
      ME('finance')
    );

    expect(screen.getByText('No other cases share these transactions.')).toBeVisible();
    expect(
      screen.queryByText(/Cases appear here only when exact transaction records are shared/)
    ).not.toBeInTheDocument();
  });

  it('shows related findings in a table and keeps tender and payment reviews distinct', async () => {
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={{
          linked: true,
          items: [
            {
              case_id: 'case-tender',
              case_number: 'CASE-TENDER-1',
              case_type: 'Missing Tender',
              status: 'Open',
              shared_transaction_count: 1,
              exception_types: ['TENDER_MISSING'],
            },
          ],
          has_more: false,
          next_cursor: null,
        }}
        loading={false}
        error={false}
        showTenderPaymentNote
        onRetry={vi.fn()}
      />,
      ME('finance')
    );

    expect(screen.getByRole('columnheader', { name: 'Shared transactions' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'CASE-TENDER-1' })).toHaveAttribute(
      'href',
      '/cases/case-tender'
    );
    expect(screen.getByText(/does not prove a processor capture/)).toBeVisible();
  });

  it('offers the next related-case page while more exact matches are available', async () => {
    const onLoadMore = vi.fn();
    await renderAs(
      <RelatedCasesPanel
        {...labels}
        result={{
          linked: true,
          items: [
            {
              case_id: 'case-tender',
              case_number: 'CASE-TENDER-1',
              case_type: 'Missing Tender',
              status: 'Open',
              shared_transaction_count: 1,
              exception_types: ['TENDER_MISSING'],
            },
          ],
          has_more: true,
          next_cursor: { case_number: 'CASE-TENDER-1', case_id: 'case-tender' },
        }}
        loading={false}
        error={false}
        showTenderPaymentNote={false}
        onRetry={vi.fn()}
        onLoadMore={onLoadMore}
      />,
      ME('finance')
    );

    expect(screen.getByText('Showing 1 related cases.')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Load more related cases' }));
    expect(onLoadMore).toHaveBeenCalledOnce();
  });
});
