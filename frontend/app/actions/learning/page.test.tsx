import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/actions/learning',
  useSearchParams: () => new URLSearchParams(),
}));
import LearningPage from '@/app/actions/learning/page';
import { calls, ME, renderAs } from '@/test/utils';

const policy = (extra = {}) => ({
  id: 'p1',
  exception_type: 'TENDER_MISMATCH',
  mode: 'needs_approval',
  pending_request: true,
  requested_by: 'auditor.one',
  approved_by: null,
  max_amount: '10.00',
  daily_cap: 5,
  ...extra,
});
const rule = {
  id: 'r1',
  exception_type: 'TRAN_OUT_BAL',
  state: 'Candidate',
  origin: 'learned',
  version: 1,
  text: 'Small variances are usually approved.',
  supports: 9,
  contradicts: 0,
};
const routes = (policies = [policy()]) => ({
  'GET /api/agent/judgment-rules': {
    totals: { Candidate: 1, Active: 0, Review: 0, Retired: 0 },
    rules: [rule],
  },
  'GET /api/agent/approval-policies': { bypass_enabled: true, policies, offers: [] },
  'GET /api/agent/approval-policies/auto-handled': { uses: [] },
  'POST /api/agent/approval-policies': {},
  'POST /api/agent/approval-policies/p1/approve': {},
  'POST /api/agent/judgment-rules/r1/promote': {},
});

describe('Learned rules page', () => {
  it('lists the learned candidate and lets a Sales Auditor promote it', async () => {
    await renderAs(<LearningPage />, ME('analyst'), routes());
    expect(await screen.findByText('Small variances are usually approved.')).toBeTruthy();
    expect(calls('get', '/api/agent/judgment-rules')[0][1]).toEqual({
      params: { state: 'Candidate' },
    });
    await userEvent.click(screen.getByRole('button', { name: 'Promote' }));
    await waitFor(() =>
      expect(calls('post', '/api/agent/judgment-rules/r1/promote')).toHaveLength(1)
    );
  });

  it('lets a second person approve a pending automatic request', async () => {
    await renderAs(<LearningPage />, ME('analyst'), routes());
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    await waitFor(() =>
      expect(calls('post', '/api/agent/approval-policies/p1/approve')).toHaveLength(1)
    );
  });

  it('requests automatic handling for a scenario with limits', async () => {
    await renderAs(<LearningPage />, ME('analyst'), routes([]));
    await userEvent.type(await screen.findByLabelText('Scenario code'), 'DUPLICATE_SALE');
    await userEvent.click(screen.getByRole('button', { name: 'Request automatic handling' }));
    await waitFor(() =>
      expect(calls('post', '/api/agent/approval-policies')[0][1]).toMatchObject({
        exception_type: 'DUPLICATE_SALE',
        mode: 'auto',
        max_amount: 10,
        daily_cap: 20,
      })
    );
  });
});
