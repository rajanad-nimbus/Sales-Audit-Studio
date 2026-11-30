import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { TransactionRuleContext } from './TransactionRuleContext';

describe('TransactionRuleContext', () => {
  it('shows recorded detection beside current approved conditions and historical caveat', () => {
    render(
      <TransactionRuleContext
        context={{
          release_id: 'release-21',
          case_scope: { store_id: 'S1', business_date: '2026-10-01' },
          historical_revision_warning:
            'The current definition does not establish which rule revision was applied at detection.',
          findings: [
            {
              exception_type: 'EXCESSIVE_DISCOUNTS',
              detected_rule_id: 'rule-1',
              detected_rule_name: 'Discount amount review',
              current_rule_status: 'matching_rule_id_and_error_code',
              current_rules: [
                {
                  rule_id: 'rule-1',
                  name: 'Discount amount review',
                  revision: 3,
                  status: 'active',
                  conditions: [{ field: 'discount_amount', operator: 'gt', value: 50 }],
                },
              ],
            },
          ],
        }}
      />
    );

    expect(screen.getByText('Current approved transaction-rule context')).toBeInTheDocument();
    expect(screen.getByText('Release release-21 · Store S1 · 2026-10-01')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getByText('EXCESSIVE_DISCOUNTS')).toBeInTheDocument();
    expect(within(table).getByText('Discount amount is greater than 50')).toBeInTheDocument();
    expect(within(table).queryByText('discount_amount > 50')).not.toBeInTheDocument();
    expect(
      within(table).getByText(/does not establish which rule revision was applied/)
    ).toBeInTheDocument();
  });

  it('keeps an unmatched detection visible when no current rule definition exists', () => {
    render(
      <TransactionRuleContext
        context={{
          status: 'current_release_available',
          findings: [
            {
              exception_type: 'CUSTOM_CONFIGURED_ERROR',
              current_rule_status: 'no_current_rule_for_error_code',
              current_rules: [],
            },
          ],
        }}
      />
    );

    expect(screen.getByText('CUSTOM_CONFIGURED_ERROR')).toBeInTheDocument();
    expect(screen.getByText('No current rule for this code')).toBeInTheDocument();
    expect(screen.getByText('No matching current rule definition')).toBeInTheDocument();
    expect(screen.getByText(/current definition does not establish/)).toBeInTheDocument();
  });

  it('shows a discount-to-transaction comparison as a readable current rule', () => {
    render(
      <TransactionRuleContext
        context={{
          release_id: 'release-22',
          findings: [
            {
              exception_type: 'DISCOUNT_EXCEEDS_TRANSACTION',
              detected_rule_id: 'discount-total',
              current_rule_status: 'matching_rule_id_and_error_code',
              current_rules: [
                {
                  rule_id: 'discount-total',
                  name: 'Discount exceeds transaction amount',
                  record_type: 'Sale',
                  evaluation_scope: 'Transaction',
                  conditions: [
                    {
                      field: 'discount_total',
                      operator: 'gt_transaction_amount',
                      value: null,
                    },
                  ],
                },
              ],
            },
          ],
        }}
      />
    );

    const table = screen.getByRole('table');
    expect(
      within(table).getByText('Total discounts is greater than the transaction amount')
    ).toBeVisible();
    expect(within(table).getByText('Sale · Transaction · Any date')).toBeVisible();
    expect(within(table).queryByText(/discount_total|gt_transaction_amount/)).toBeNull();
  });
});
