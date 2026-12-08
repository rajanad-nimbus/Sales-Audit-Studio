import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Suspense } from 'react';
import { describe, expect, it } from 'vitest';
import CaseDetailPage from '@/app/cases/[id]/page';
import { ME, calls, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const id = 'case-1';
const path = `/api/audit-errors/SKU_NOT_FOUND/exceptions/error-1/override`;

const exception = (over: Record<string, unknown> = {}) => ({
  id: 'error-1',
  case_id: id,
  exception_type: 'SKU_NOT_FOUND',
  exception_family: 'Item',
  source_system: 'POS',
  detection_rule_id: 'ITEM-001',
  detection_rule_name: 'Unknown item',
  balance_level: null,
  balance_dimension: null,
  exception_amount: '5.00',
  estimated_exposure: '5.00',
  severity: 'High',
  close_impact: 'Yes',
  status: 'Open',
  override_authority: 'Store',
  override_reason: null,
  override_requested_by: null,
  override_requested_at: null,
  override_approved_by: null,
  override_approved_at: null,
  ...over,
});

const detail = (exceptions = [exception()]) => ({
  case: {
    id,
    case_number: 'C-1001',
    status: 'Open',
    case_type: 'Unknown Item',
    business_date: '2026-10-01',
    store_id: 'S1',
    currency: 'USD',
    amount_needs_review: false,
    total_exception_amount: '5.00',
    total_exposure: '5.00',
    investigation_status: 'Not investigated',
    evidence_completeness: 0,
    assigned_to: null,
    priority: 'High',
    sla_due_at: null,
    snoozed_until: null,
    created_at: '2026-10-01T10:00:00Z',
  },
  exceptions,
  findings: [],
  recommendations: [],
  decisions: [],
  truncated: { exceptions: false, findings: false, recommendations: false, decisions: false },
  next_cursor: { exceptions: null, findings: null, recommendations: null, decisions: null },
});

async function openCase(role: string, getDetail: () => object, extra: Routes = {}) {
  const params = Object.assign(Promise.resolve({ id }), {
    status: 'fulfilled' as const,
    value: { id },
  });
  const view = await renderAs(
    <Suspense fallback="loading">
      <CaseDetailPage params={params} />
    </Suspense>,
    ME(role, `${role}.user@example.test`),
    {
      [`GET /api/cases/${id}`]: getDetail,
      [`GET /api/workflows?case_id=${id}`]: [],
      [`GET /api/validations?case_id=${id}`]: [],
      [`GET /api/policy-evaluations?case_id=${id}`]: [],
      [`GET /api/cases/${id}/evidence`]: [],
      [`GET /api/cases/${id}/timeline`]: [],
      [`GET /api/cases/${id}/collaboration`]: { notes: [], evidence_requests: [] },
      [`GET /api/cases/${id}/reconciliation`]: {
        records: [],
        sources: [],
        linked: false,
        message: 'No linked records',
        has_more: false,
        next_cursor: null,
      },
      'GET /api/agent/config': {
        settings: { investigator_enabled: false },
        llm_key_configured: false,
      },
      'GET /api/me/preferences': {},
      'GET /api/reconciliation/matches?status=Proposed': [],
      ...extra,
    }
  );
  expect(await screen.findByRole('link', { name: 'View Store Day' })).toHaveAttribute(
    'href',
    '/store-days/S1/2026-10-01'
  );
  return view;
}

describe('Case Detail audit error override workflow', () => {
  it.each([
    { role: 'analyst', expectedAuthorities: ['Store', 'HQ', 'Both'] },
    { role: 'finance', expectedAuthorities: [] },
  ])(
    '$role sees only override requests allowed by each error authority',
    async ({ role, expectedAuthorities }) => {
      const view = await openCase(role, () =>
        detail([
          exception({ id: 'store-error', override_authority: 'Store' }),
          exception({ id: 'hq-error', override_authority: 'HQ' }),
          exception({ id: 'both-error', override_authority: 'Both' }),
        ])
      );

      const buttons = screen.queryAllByRole('button', { name: 'Request override' });
      const visibleAuthorities = buttons.map(
        (button) =>
          button
            .closest('.check-row')
            ?.textContent?.match(/Override authority: (Store|HQ|Both)/)?.[1]
      );
      expect(visibleAuthorities).toEqual(expectedAuthorities);
      if (expectedAuthorities.length === 0) {
        expect(screen.queryByRole('heading', { name: 'Override review' })).not.toBeInTheDocument();
      } else {
        const overrideRows = [...view.container.querySelectorAll('.case-subsection .check-row')];
        expect(
          overrideRows.map(
            (row) => row.textContent?.match(/Override authority: (Store|HQ|Both)/)?.[1]
          )
        ).toEqual(expectedAuthorities);
      }
    }
  );

  it('requires a meaningful rationale and shows the request awaiting Finance after submission', async () => {
    let current = exception();
    await openCase('analyst', () => detail([current]), {
      [`POST ${path}`]: (config) => {
        current = exception({
          override_reason: (config?.data as { reason: string }).reason,
          override_requested_by: 'analyst.user@example.test',
          override_requested_at: '2026-10-01T11:00:00Z',
        });
        return current;
      },
    });

    const submit = screen.getByRole('button', { name: 'Request override' });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Override rationale'), 'too short');
    expect(submit).toBeDisabled();
    await userEvent.clear(screen.getByLabelText('Override rationale'));
    await userEvent.type(
      screen.getByLabelText('Override rationale'),
      'Item is a verified local substitute'
    );
    await userEvent.click(submit);

    await waitFor(() => expect(calls('post', path)).toHaveLength(1));
    expect(calls('post', path)[0][1]).toEqual({ reason: 'Item is a verified local substitute' });
    expect(await screen.findByText(/Finance approval pending/)).toBeInTheDocument();
    expect(screen.getByText(/Item is a verified local substitute/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request override' })).not.toBeInTheDocument();
  });

  it('lets Finance approve a pending request and displays the reviewer', async () => {
    let current = exception({
      override_reason: 'Item is a verified local substitute',
      override_requested_by: 'analyst.user@example.test',
      override_requested_at: '2026-10-01T11:00:00Z',
    });
    await openCase('finance', () => detail([current]), {
      [`POST ${path}/approve`]: () => {
        current = exception({
          override_reason: 'Item is a verified local substitute',
          override_requested_by: 'analyst.user@example.test',
          override_requested_at: '2026-10-01T11:00:00Z',
          override_approved_by: 'finance.user@example.test',
          override_approved_at: '2026-10-01T12:00:00Z',
        });
        return current;
      },
    });

    expect(screen.queryByRole('button', { name: 'Request override' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Approve override' }));

    await waitFor(() => expect(calls('post', `${path}/approve`)).toHaveLength(1));
    expect(await screen.findByText(/Approved by finance.user@example.test/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve override' })).not.toBeInTheDocument();
  });

  it('requires Finance to explain a rejection and returns the error for review', async () => {
    let current = exception({
      override_reason: 'Item is a verified local substitute',
      override_requested_by: 'analyst.user@example.test',
      override_requested_at: '2026-10-01T11:00:00Z',
    });
    await openCase('finance', () => detail([current]), {
      [`POST ${path}/reject`]: (config) => {
        current = exception();
        expect(config?.data).toEqual({ reason: 'No approved item mapping exists' });
        return current;
      },
    });

    const reject = screen.getByRole('button', { name: 'Reject with reason' });
    expect(reject).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText('Reason for rejection'),
      'No approved item mapping exists'
    );
    await userEvent.click(reject);

    await waitFor(() => expect(calls('post', `${path}/reject`)).toHaveLength(1));
    expect(
      await screen.findByText(/Override rejected; the exception can be reviewed again/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Finance approval pending/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reject with reason' })).not.toBeInTheDocument();
  });
});
