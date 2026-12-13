import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TotalHistoryView as TotalHistoryPage } from '@/components/totals/TotalHistory';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const result = (totalName: string, amount: string) => ({
  items: [
    {
      store_id: 'S1',
      business_date: '2026-10-01',
      store_day_status: 'Auditing',
      current_version: 2,
      version: 2,
      total_name: totalName,
      level: 'Store',
      dimension: null,
      rollup_key: null,
      currency: 'USD',
      calculated_amount: amount,
      declared_amount: '100.00',
      variance_amount: '0.00',
      previous_amount: '90.00',
      change_amount: '10.00',
      definition_revision: 3,
      previous_definition_revision: 2,
      created_at: '2026-10-01T10:00:00Z',
      recalculated_by: 'finance-user',
      recalculated_at: '2026-10-01T10:00:01Z',
      recalculation_event: 'STORE_DAY_RETOTALED',
      recalculation_description: 'Store day S1/2026-10-01 re-totaled (version 2)',
      recalculation_reason: 'Late source feed was applied',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  pages: 1,
});

const missingResult = () => ({
  ...result('POS Control Declared', '0.00'),
  items: result('POS Control Declared', '0.00').items.map((row) => ({
    ...row,
    declared_amount: '0.00',
    variance_amount: null,
    comparison_status: 'MISSING_BOTH',
    change_amount: null,
  })),
});

describe('Total audit trail', () => {
  it('keeps total history identity and version columns readable at desktop widths', async () => {
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': result('POS Control Declared', '100.00'),
    });

    expect(await screen.findByRole('heading', { name: 'Total audit trail' })).toBeVisible();
    await screen.findByText('POS Control Declared');
    expect(screen.queryByRole('button', { name: /Download.*CSV/ })).not.toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(table.closest('.total-history-table')).toBeInTheDocument();
    const headers = Array.from(table.querySelectorAll('th'));
    expect(headers.map((header) => header.style.width)).toEqual([
      '17%',
      '19%',
      '22%',
      '8%',
      '8%',
      '14%',
      '12%',
    ]);
    const historyRow = within(table).getByRole('row', { name: /POS Control Declared/ });
    const storeDayLink = within(historyRow).getByRole('link');
    expect(storeDayLink).toHaveAttribute('href', '/store-days/S1/2026-10-01');
    expect(storeDayLink.querySelector('small')).toHaveTextContent('Oct 1, 2026');
  });

  it('keeps a long Store identifier fully visible in the audit-trail filter', async () => {
    const storeId = 'DEMO-1CA96C593B78A06F';
    window.history.replaceState(null, '', `/totals?tab=trail&store_id=${storeId}`);
    const storeResult = {
      ...result('CASH', '100.00'),
      items: result('CASH', '100.00').items.map((row) => ({ ...row, store_id: storeId })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': [storeId],
      'GET /api/total-history': storeResult,
    });

    await screen.findByText('CASH');
    const storeFilter = screen.getByRole('combobox', { name: 'Store' });
    expect(storeFilter).toHaveValue(storeId);
    expect(storeFilter.closest('form')).toHaveClass('total-history-filters');
    expect(calls('get', '/api/total-history')[0][1]).toMatchObject({
      params: { store_id: storeId },
    });
  });

  it('copies the current filtered audit trail link', async () => {
    window.history.replaceState(
      null,
      '',
      '/total-history?store_id=S1&date_from=2026-10-01&total_name=CASH'
    );
    const originalClipboard = navigator.clipboard;
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });
    try {
      await renderAs(<TotalHistoryPage />, ME('finance'), {
        'GET /api/stores': ['S1'],
        'GET /api/total-history': result('CASH', '100.00'),
      });

      await screen.findByText('CASH');
      await userEvent.click(screen.getByRole('button', { name: 'Copy link' }));
      expect(writeText).toHaveBeenCalledWith(window.location.href);
      expect(await screen.findByRole('button', { name: 'Link copied' })).toBeVisible();
    } finally {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: originalClipboard,
      });
      window.history.replaceState(null, '', '/');
    }
  });

  it('shows who ran each re-total and when', async () => {
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': result('CASH', '100.00'),
    });

    expect(await screen.findByText(/Re-totaled by Finance User/)).toBeInTheDocument();
    expect(screen.getByText('Reason: Late source feed was applied')).toBeInTheDocument();
    expect(
      screen.queryByText(/Prior declared and calculated values, re-total date and actor/)
    ).not.toBeInTheDocument();
    const row = within(screen.getByRole('table')).getByRole('row', { name: /CASH/ });
    expect(within(row).getByText('Oct 1, 2026', { exact: true })).toBeInTheDocument();
    expect(within(row).getByText('Prior: $90.00')).toBeInTheDocument();
  });

  it('flags a later total version when its re-total event is missing', async () => {
    const withoutProvenance = {
      ...result('CASH', '100.00'),
      items: result('CASH', '100.00').items.map((row) => ({
        ...row,
        recalculated_by: null,
        recalculated_at: null,
        recalculation_event: null,
        recalculation_description: null,
        recalculation_reason: null,
      })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': withoutProvenance,
    });

    const row = within(await screen.findByRole('table')).getByRole('row', { name: /CASH/ });
    expect(within(row).getByText('Re-total event not linked')).toBeInTheDocument();
    expect(within(row).getByText('Re-total reason unavailable')).toBeInTheDocument();
  });

  it('identifies the first total version as an initial calculation without a re-total reason', async () => {
    const initialVersion = {
      ...result('CASH', '100.00'),
      items: result('CASH', '100.00').items.map((row) => ({
        ...row,
        current_version: 1,
        version: 1,
        previous_amount: null,
        change_amount: null,
        previous_definition_revision: null,
        recalculated_by: null,
        recalculated_at: null,
        recalculation_event: null,
        recalculation_description: null,
        recalculation_reason: null,
      })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': initialVersion,
    });

    const row = within(await screen.findByRole('table')).getByRole('row', { name: /CASH/ });
    expect(within(row).getByText(/Initial calculation/)).toBeInTheDocument();
    expect(within(row).queryByText(/Reason:/)).not.toBeInTheDocument();
    expect(within(row).queryByText(/event not linked/i)).not.toBeInTheDocument();
  });

  it('shows the current and previous total-definition revisions in the version column', async () => {
    const versionedDefinition = {
      ...result('POS Control Declared', '100.00'),
      items: result('POS Control Declared', '100.00').items.map((row) => ({
        ...row,
        definition_revision: 3,
        previous_definition_revision: 2,
      })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': versionedDefinition,
    });

    const row = within(await screen.findByRole('table')).getByRole('row', {
      name: /POS Control Declared/,
    });
    expect(row).toHaveTextContent('Definition r3 · previously r2');
  });

  it('says when a total has no recorded definition revision', async () => {
    const unversioned = {
      ...result('Over/Short', '0.00'),
      items: result('Over/Short', '0.00').items.map((row) => ({
        ...row,
        definition_revision: null,
        previous_definition_revision: null,
      })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': unversioned,
    });

    const row = within(await screen.findByRole('table')).getByRole('row', {
      name: /Over\/Short/,
    });
    expect(row).toHaveTextContent('Definition revision not recorded');
    expect(row).not.toHaveTextContent('Definition unavailable');
  });

  it('retries a failed history search with the same applied filters', async () => {
    window.history.replaceState(
      null,
      '',
      '/total-history?store_id=S1&date_from=2026-10-01&total_name=CASH&level=Store&min_version=2'
    );
    let attempts = 0;
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': () =>
        attempts++ === 0 ? apiFailure('Temporary failure', 503) : result('CASH', '100.00'),
    });

    expect(await screen.findByRole('alert')).toHaveTextContent('Temporary failure');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('CASH')).toBeInTheDocument();
    expect(calls('get', '/api/total-history')[1][1]).toMatchObject({
      params: {
        store_id: 'S1',
        date_from: '2026-10-01',
        total_name: 'CASH',
        level: 'Store',
        min_version: '2',
        page: 1,
        page_size: 50,
      },
    });
  });

  it('preserves applied filters when moving to another revision-history page', async () => {
    window.history.replaceState(
      null,
      '',
      '/total-history?store_id=S1&date_from=2026-10-01&date_to=2026-10-02&total_name=CASH&level=Store&dimension=All&min_version=2'
    );
    const routes: Routes = {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': (config) => {
        const params = config?.params as { page?: number };
        return {
          ...result('CASH', params.page === 2 ? '110.00' : '100.00'),
          pages: 2,
          page: params.page ?? 1,
        };
      },
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), routes);

    expect(await screen.findByText('CASH')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(calls('get', '/api/total-history')).toHaveLength(2));
    expect(calls('get', '/api/total-history')[1][1]).toMatchObject({
      params: {
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-02',
        total_name: 'CASH',
        level: 'Store',
        dimension: 'All',
        min_version: '2',
        page: 2,
        page_size: 50,
      },
    });
    expect(new URLSearchParams(window.location.search).get('page')).toBe('2');
  });

  it('distinguishes the first total version from a version with no adjacent prior value', async () => {
    const currentWithoutPrior = {
      ...result('CASH', '112.50'),
      items: result('CASH', '112.50').items.map((row) => ({
        ...row,
        version: 5,
        current_version: 5,
        previous_amount: null,
        change_amount: null,
      })),
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': currentWithoutPrior,
    });

    expect(await screen.findByText('No prior value')).toBeInTheDocument();
    expect(screen.queryByText('First version')).not.toBeInTheDocument();
  });

  it('shows unavailable comparison sources in historical totals', async () => {
    await renderAs(<TotalHistoryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': missingResult(),
    });

    expect(
      screen.queryByText(/Prior declared and calculated values, re-total date and actor/)
    ).not.toBeInTheDocument();
    expect(await screen.findByText('POS Control Declared')).toBeInTheDocument();
    expect(screen.getAllByText('Missing')).toHaveLength(2);
    expect(screen.getByText('Both sources unavailable')).toBeInTheDocument();
    expect(screen.getByText('Current amount unavailable')).toBeInTheDocument();
    expect(screen.getByText('Prior: $90.00')).toBeInTheDocument();
  });

  it.each([
    {
      status: 'MISSING_CALCULATED',
      missingValue: 'calculated',
      availableValue: 'declared',
      expectedAmount: '$100.00',
      expectedComparison: 'Calculated source unavailable',
      expectedChange: 'Current amount unavailable',
    },
    {
      status: 'MISSING_DECLARED',
      missingValue: 'declared',
      availableValue: 'calculated',
      expectedAmount: '$100.00',
      expectedComparison: 'Declared source unavailable',
      expectedChange: '$10.00',
    },
  ])(
    'shows a missing $missingValue source without hiding the available $availableValue amount',
    async ({ status, expectedAmount, expectedComparison, expectedChange }) => {
      const oneSourceMissing = {
        ...result('POS Control Declared', '100.00'),
        items: result('POS Control Declared', '100.00').items.map((row) => ({
          ...row,
          comparison_status: status,
          declared_amount: status === 'MISSING_DECLARED' ? null : '100.00',
          variance_amount: null,
          change_amount: status === 'MISSING_CALCULATED' ? null : '10.00',
        })),
      };
      await renderAs(<TotalHistoryPage />, ME('finance'), {
        'GET /api/stores': ['S1'],
        'GET /api/total-history': oneSourceMissing,
      });

      const row = within(await screen.findByRole('table')).getByRole('row', {
        name: /POS Control Declared/,
      });
      expect(within(row).getByText('Missing')).toBeInTheDocument();
      expect(within(row).getByText(expectedAmount)).toBeInTheDocument();
      expect(within(row).getByText(expectedComparison)).toBeInTheDocument();
      expect(within(row).getByText(expectedChange)).toBeInTheDocument();
    }
  );

  it('restores filters, compares a revision, and replaces stale rows while searching', async () => {
    window.history.replaceState(
      null,
      '',
      '/total-history?store_id=S1&date_from=2026-10-01&date_to=2026-10-02&total_name=CASH&level=Store&dimension=All&min_version=2'
    );
    let finishSearch: ((value: unknown) => void) | undefined;
    const routes: Routes = {
      'GET /api/stores': ['S1'],
      'GET /api/total-history': (config) => {
        const params = config?.params as { total_name?: string };
        return params.total_name === 'CASHCHECK'
          ? new Promise((resolve) => {
              finishSearch = resolve;
            })
          : result(params.total_name ?? 'CASH', '100.00');
      },
    };
    await renderAs(<TotalHistoryPage />, ME('finance'), routes);

    expect(await screen.findByText('CASH')).toBeInTheDocument();
    expect(screen.getByText('v2 · current')).toBeInTheDocument();
    expect(screen.getByText('$10.00')).toBeInTheDocument();
    expect(screen.getByLabelText('Business date from')).toHaveAttribute('max', '2026-10-02');
    expect(screen.getByLabelText('Business date to')).toHaveAttribute('min', '2026-10-01');
    expect(screen.getByText('Minimum version')).toBeInTheDocument();
    expect(calls('get', '/api/total-history')[0][1]).toMatchObject({
      params: {
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-02',
        total_name: 'CASH',
        level: 'Store',
        dimension: 'All',
        min_version: '2',
        page: 1,
        page_size: 50,
      },
    });

    const totalName = screen.getByLabelText('Total name');
    await userEvent.clear(totalName);
    await userEvent.type(totalName, 'CASHCHECK');
    await userEvent.click(screen.getByRole('button', { name: 'Search trail' }));
    await waitFor(() => expect(calls('get', '/api/total-history')).toHaveLength(2));
    expect(screen.queryByText('CASH')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeDisabled();

    finishSearch?.(result('CASHCHECK', '110.00'));
    expect(await screen.findByText('CASHCHECK')).toBeInTheDocument();
    expect(screen.getByText('$110.00')).toBeInTheDocument();
    const params = new URLSearchParams(window.location.search);
    expect(params.get('store_id')).toBe('S1');
    expect(params.get('date_from')).toBe('2026-10-01');
    expect(params.get('date_to')).toBe('2026-10-02');
    expect(params.get('total_name')).toBe('CASHCHECK');
    expect(params.get('level')).toBe('Store');
    expect(params.get('dimension')).toBe('All');
    expect(params.get('min_version')).toBe('2');
  });
});
