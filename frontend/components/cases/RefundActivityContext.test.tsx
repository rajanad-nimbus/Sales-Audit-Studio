import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RefundActivityContext } from './RefundActivityContext';

describe('RefundActivityContext', () => {
  it('shows the approved rule, cashier count, threshold, and observed-record limit', () => {
    render(
      <RefundActivityContext
        context={{
          policy_status: 'active',
          release_id: 12,
          scope: 'canonical Return/Refund transactions currently stored for this Store Day',
          counts: [
            {
              rule_id: 'refund-cashier-count',
              rule_name: 'Cashier return count',
              transaction_types: ['Return', 'Refund'],
              balance_level: 'Cashier',
              dimension_value: 'C1',
              count: 5,
              comparison: 'GTE',
              limit: 5,
              over_limit: true,
              effective_start_date: '2026-12-01',
            },
          ],
        }}
      />
    );

    expect(screen.getByText('Approved refund count check')).toBeInTheDocument();
    expect(screen.getByText('Cashier return count')).toBeInTheDocument();
    expect(screen.getByText('Cashier · C1')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('≥ 5')).toBeInTheDocument();
    expect(screen.getByText('Over threshold · review')).toBeInTheDocument();
    expect(screen.getByText(/feed completeness is checked separately/)).toBeInTheDocument();
  });

  it('does not invent a limit when no active approved rule is available', () => {
    render(<RefundActivityContext context={{ policy_status: 'no_active_rule' }} />);

    expect(
      screen.getByText('No active approved refund count rule applies to this Store Day.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).toBeNull();
  });

  it('labels a bounded scope sample when the agent trace is truncated', () => {
    render(
      <RefundActivityContext context={{ policy_status: 'active', counts: [], truncated: true }} />
    );

    expect(screen.getByText('Only the first 100 rule scopes are shown.')).toBeInTheDocument();
  });
});
