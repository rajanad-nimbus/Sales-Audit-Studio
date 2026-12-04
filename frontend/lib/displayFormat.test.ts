import { describe, expect, it } from 'vitest';
import { displayTotalName, formatMdy, totalLabel, totalReference } from './displayFormat';

describe('displayFormat', () => {
  it('hides the Configured prefix and leaves other names alone', () => {
    expect(displayTotalName('Configured: CASHO')).toBe('CASHO');
    expect(displayTotalName('POS Net')).toBe('POS Net');
  });
  it('formats business dates as MM/DD/YYYY', () => {
    expect(formatMdy('2026-11-20')).toBe('11/20/2026');
    expect(formatMdy('last 7 days')).toBe('last 7 days');
    expect(formatMdy(null)).toBe('');
  });
});

describe('total labels', () => {
  it('leads with the readable label and keeps the description and code underneath', () => {
    const naming = {
      code: 'CASHO',
      short_code: 'CASH_OVER_SHORT',
      label: 'Cash over/short',
      display_description: 'Over/Short for Cash tender',
    };
    expect(totalLabel('Configured: CASHO', naming)).toBe('Cash over/short');
    expect(totalReference('Configured: CASHO', naming)).toBe(
      'Over/Short for Cash tender (CASH_OVER_SHORT)'
    );
  });

  it('falls back to the code, and leaves built-in totals as they are', () => {
    expect(totalLabel('Configured: CASHO')).toBe('CASHO');
    expect(totalReference('Configured: CASHO')).toBe('');
    expect(totalLabel('POS Net', { label: 'POS Net' })).toBe('POS Net');
    expect(totalReference('POS Net', { label: 'POS Net' })).toBe('');
  });
});
