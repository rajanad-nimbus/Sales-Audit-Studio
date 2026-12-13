import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CaseSequenceGapStatus } from './CaseSequenceGapStatus';

const base = {
  storeId: 'STORE/7',
  businessDate: '2026-12-01',
  loading: false,
  failed: false,
  onRefresh: vi.fn(),
  onReviewRecords: vi.fn(),
};
const checkedSequence = {
  observed_registers: 1,
  observed_numbers: 2,
  checked_registers: 1,
  uncheckable_registers: 0,
};

describe('CaseSequenceGapStatus', () => {
  it('shows current unresolved gaps and links to the Store Day gap list', () => {
    render(
      <CaseSequenceGapStatus
        {...base}
        summary={{ ...checkedSequence, active_gaps: 2, dismissed_gaps: 0, total_gaps: 2 }}
      />
    );

    expect(screen.getByText(/2 transaction-number gaps remain/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'View Store Day gaps' })).toHaveAttribute(
      'href',
      '/store-days/STORE%2F7/2026-12-01?tab=missing'
    );
    expect(screen.queryByRole('button', { name: 'Review case records' })).not.toBeInTheDocument();
  });

  it('keeps a filled sequence open for source-record review and revalidation', () => {
    const onReviewRecords = vi.fn();
    render(
      <CaseSequenceGapStatus
        {...base}
        onReviewRecords={onReviewRecords}
        summary={{ ...checkedSequence, active_gaps: 0, dismissed_gaps: 0, total_gaps: 0 }}
      />
    );

    expect(screen.getByText(/No transaction-number gaps remain/)).toBeVisible();
    expect(screen.getByText(/then revalidate; the case stays open/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Review case records' }));
    expect(onReviewRecords).toHaveBeenCalledOnce();
  });

  it('requires Finance review when gaps were dismissed as non-transactions', () => {
    render(
      <CaseSequenceGapStatus
        {...base}
        summary={{ ...checkedSequence, active_gaps: 0, dismissed_gaps: 1, total_gaps: 1 }}
      />
    );

    expect(screen.getByText(/1 gap was marked as non-transactions/)).toBeVisible();
    expect(screen.getByText(/Finance must review a waiver/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Review case records' })).not.toBeInTheDocument();
  });

  it('shows a retryable-safe status when the current sequence could not be checked', () => {
    const onRefresh = vi.fn();
    render(<CaseSequenceGapStatus {...base} summary={null} failed onRefresh={onRefresh} />);

    expect(screen.getByText(/Current sequence status is unavailable/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh sequence status' }));
    expect(onRefresh).toHaveBeenCalledOnce();
  });

  it('does not claim the gap cleared when no sequence records are available', () => {
    render(
      <CaseSequenceGapStatus
        {...base}
        summary={{
          active_gaps: 0,
          dismissed_gaps: 0,
          total_gaps: 0,
          observed_registers: 0,
          observed_numbers: 0,
          checked_registers: 0,
          uncheckable_registers: 0,
        }}
      />
    );

    expect(screen.getByText(/No numbered POS or register records are available/)).toBeVisible();
    expect(screen.queryByText(/No transaction-number gaps remain/)).not.toBeInTheDocument();
  });

  it('requires feed completeness when a register has only one observed number', () => {
    render(
      <CaseSequenceGapStatus
        {...base}
        summary={{
          active_gaps: 0,
          dismissed_gaps: 0,
          total_gaps: 0,
          observed_registers: 1,
          observed_numbers: 1,
          checked_registers: 0,
          uncheckable_registers: 1,
        }}
      />
    );

    expect(screen.getByText(/fewer than two numbered records/)).toBeVisible();
    expect(screen.queryByText(/No transaction-number gaps remain/)).not.toBeInTheDocument();
  });
});
