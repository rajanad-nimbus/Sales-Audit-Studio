import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { OverShortTotals } from '@/components/totals/OverShortTotals';
import type { Total } from '@/lib/storeDays';

const total = (over: Partial<Total>): Total => ({
  id: over.name ?? 'x',
  name: 'X',
  level: 'Store',
  dimension: null,
  calculated_amount: '0',
  declared_amount: null,
  variance_amount: null,
  currency: 'USD',
  category: 'Over/Short',
  ...over,
});

const RESULT = total({
  id: 'r',
  name: 'Over/Short',
  category: null,
  calculated_amount: '1000.00',
  declared_amount: '990.00',
  variance_amount: '10.00',
});
const SALES = total({
  name: 'SALES',
  over_short_group: 'Accountable For',
  over_short_operator: '+',
  calculated_amount: '1200.00',
  display_group: 2,
});
const RETURNS = total({
  name: 'RETURNS',
  over_short_group: 'Accountable For',
  over_short_operator: '-',
  calculated_amount: '200.00',
  display_group: 3,
});
const CASH = total({
  name: 'CASH',
  over_short_group: 'Accounted For',
  over_short_operator: '+',
  calculated_amount: '990.00',
});

describe('Over/Short totals', () => {
  it('shows each side, its operators and the short or over result', () => {
    render(<OverShortTotals totals={[RESULT, SALES, RETURNS, CASH]} />);

    expect(screen.getByText('Short')).toBeInTheDocument();
    const returns = screen.getByRole('row', { name: /RETURNS/ });
    expect(within(returns).getByText('Subtracts')).toBeInTheDocument();
    expect(within(returns).getByText('-$200.00')).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /SALES/ })).getByText('Adds')
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /CASH/ })).getByText('$990.00')
    ).toBeInTheDocument();
  });

  it('labels a negative variance as over', () => {
    render(<OverShortTotals totals={[{ ...RESULT, variance_amount: '-5.00' }, SALES, CASH]} />);
    expect(screen.getByText('Over')).toBeInTheDocument();
  });

  it('says so when nothing is accounted for or nothing is defined', () => {
    const { rerender } = render(<OverShortTotals totals={[RESULT, SALES]} />);
    expect(screen.getByText(/No Accounted For total is configured/)).toBeInTheDocument();

    rerender(<OverShortTotals totals={[]} />);
    expect(screen.getByText(/No Over\/Short totals are defined/)).toBeInTheDocument();
  });
});
