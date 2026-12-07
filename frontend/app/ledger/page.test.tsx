import { describe, expect, it, vi } from 'vitest';

const navigation = vi.hoisted(() => ({ redirect: vi.fn() }));
vi.mock('next/navigation', () => ({ redirect: navigation.redirect }));

import LedgerPage from '@/app/ledger/page';

describe('legacy ledger route', () => {
  it('sends users to the audited-totals delivery workflow', async () => {
    LedgerPage();
    expect(navigation.redirect).toHaveBeenCalledWith('/exports?dataset=audited_totals');
  });
});
