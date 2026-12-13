import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import ImportsPage from './page';
import { apiFailure, calls, ME, renderAs, WithHeaders } from '@/test/utils';
import type { Routes } from '@/test/utils';

const source = {
  source_system: 'POS',
  enabled: true,
  in_daily_batch: true,
  manual_sync: true,
  require_day_close: false,
  expected_delivery_count: null,
  pulled: false,
  configured: true,
  last_received_at: null,
  quarantined: 0,
  sync_frequency: null,
  sync_time: null,
  sync_weekday: null,
  sync_timezone: null,
  store_day_cutoff_time: null,
  store_day_cutoff_timezone: null,
  schedule: null,
  last_scheduled_run_at: null,
  last_scheduled_status: null,
  last_scheduled_message: null,
  next_run_at: null,
};

const baseRoutes: Routes = {
  'GET /api/me/preferences': {},
  'GET /api/ingest/stats': { source_records: {}, transactions: {} },
  'GET /api/batch/status': { freshness: 'never', data_as_of: null, last_failed: false },
  'GET /api/ingest/feed-health': [],
  'GET /api/ingest/sources': [source],
};

describe('Imports manual upload', () => {
  it('lets IT Admin configure POS close cutoffs and keeps them read-only for Sales Auditors', async () => {
    const routes = {
      ...baseRoutes,
      'GET /api/ingest/pos-cutoffs': [],
      'GET /api/stores': ['S1'],
    };
    const itView = await renderAs(<ImportsPage />, ME('it'), routes);

    expect(await screen.findByText('Stores whose POS does not send Day Close')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Add store' }));
    expect(screen.getByRole('dialog', { name: 'Add a store without POS Day Close' })).toBeVisible();
    itView.unmount();

    await renderAs(<ImportsPage />, ME('analyst'), routes);
    expect(await screen.findByText('Stores whose POS does not send Day Close')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Add store' })).not.toBeInTheDocument();
    expect(screen.getByText(/Only an IT Admin can change this list/)).toBeVisible();
    expect(calls('put', '/api/ingest/pos-cutoffs/S1')).toHaveLength(0);
  });

  it('does not claim current data when batch status has no successful run or business date', async () => {
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/batch/status': {
        freshness: 'fresh',
        data_as_of: null,
        last_success: null,
        last_failed: false,
      },
    });

    expect(await screen.findByText('Freshness not confirmed')).toBeVisible();
    expect(
      screen.getByText(
        'No successful batch or business date is available. Review Batch runs, then run the nightly batch when ready.'
      )
    ).toBeVisible();
    expect(screen.queryByText('Data is current')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run nightly batch' })).toBeVisible();
  });

  it('reports a partial nightly batch as a failure after loading source records', async () => {
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'POST /api/batch/run': {
        id: 'partial-import-run',
        business_date: '2026-10-01',
        status: 'Partial',
        transactions_loaded: 12,
        cases_created: 0,
      },
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Run nightly batch' }));

    expect(calls('post', '/api/batch/run')).toHaveLength(1);
    const outcome = await screen.findByText(
      'Batch for 2026-10-01: Partial. 12 transactions loaded, 0 cases raised. Ingest succeeded; at least one store-day audit failed.'
    );
    expect(outcome.closest('.toast')).toHaveClass('error');
  });

  it('offers a retry instead of an empty-history message when batch history fails', async () => {
    let historyRequests = 0;
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/batch/runs/history': () =>
        historyRequests++ === 0
          ? apiFailure('Could not load batch run history.')
          : { items: [], page: 1, page_size: 50, has_more: false },
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Batch runs' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load batch run history.');
    expect(screen.queryByText('No batch runs yet')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Retry loading batch history' }));

    expect(await screen.findByText('No batch runs yet')).toBeVisible();
    expect(calls('get', '/api/batch/runs/history')).toHaveLength(2);
  });

  it('keeps already loaded batch rows visible if a later history refresh fails', async () => {
    const run = {
      id: 'run-1',
      business_date: '2026-10-01',
      status: 'Failed',
      trigger: 'api',
      started_at: '2026-10-02T01:00:00Z',
      finished_at: '2026-10-02T01:01:00Z',
      transactions_loaded: 4,
      matched_pairs: 0,
      cases_created: 1,
      error: 'Batch failed (RuntimeError)',
      store_day_open_status: null,
      store_days_opened: 0,
      store_days_already_open: 0,
      store_day_open_error: null,
      source_counts: { POS: 4 },
    };
    let historyRequests = 0;
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/batch/runs/history': () =>
        historyRequests++ === 0
          ? { items: [run], page: 1, page_size: 50, has_more: false }
          : apiFailure('Could not load batch run history.'),
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Batch runs' }));
    const openRun = /Open batch run 2026-10-01/;
    expect(await screen.findByRole('button', { name: openRun })).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: /Manual upload/ }));
    await userEvent.click(screen.getByRole('tab', { name: 'Batch runs' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load batch run history.');
    expect(screen.getByRole('button', { name: openRun })).toBeVisible();
    expect(screen.queryByText('No batch runs yet')).toBeNull();
  });

  it('lets IT retry a failed batch for its exact business date', async () => {
    const failedRun = {
      id: 'failed-run',
      business_date: '2026-10-01',
      status: 'Failed',
      trigger: 'api',
      started_at: '2026-10-02T01:00:00Z',
      finished_at: '2026-10-02T01:01:00Z',
      transactions_loaded: 12,
      matched_pairs: 0,
      cases_created: 0,
      error: 'Batch failed (RuntimeError)',
      store_day_open_status: null,
      store_days_opened: 0,
      store_days_already_open: 0,
      store_day_open_error: null,
      source_counts: { POS: 12 },
      heartbeat_at: '2026-10-02T01:01:00Z',
    };
    const retriedRun = {
      ...failedRun,
      id: 'retry-run',
      status: 'Succeeded',
      finished_at: '2026-10-02T01:05:00Z',
      transactions_loaded: 14,
      cases_created: 2,
      error: null,
      source_counts: { POS: 14 },
    };
    const failedRetry = {
      ...failedRun,
      id: 'failed-retry',
      finished_at: '2026-10-02T01:06:00Z',
      error: 'Batch failed (RuntimeError)',
    };
    let retries = 0;
    const routes: Routes = {
      ...baseRoutes,
      'GET /api/batch/runs/history': {
        items: [failedRun],
        page: 1,
        page_size: 50,
        has_more: false,
      },
      'GET /api/batch/runs/failed-run': failedRun,
      'POST /api/batch/run': (config) => {
        expect(config?.data).toEqual({ business_date: '2026-10-01' });
        return retries++ === 0 ? retriedRun : failedRetry;
      },
      'GET /api/batch/runs/retry-run': retriedRun,
      'GET /api/batch/runs/failed-retry': failedRetry,
    };
    const originalScroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView');
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: vi.fn(),
    });
    await renderAs(<ImportsPage />, ME('it'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: 'Batch runs' }));
    expect(
      screen.getByText(/Batches load configured source records and reconcile transactions/)
    ).toBeVisible();
    expect(screen.queryByText(/PYTHONPATH|POST \/api\/batch\/run/)).toBeNull();
    await userEvent.click(await screen.findByRole('button', { name: /Open batch run 2026-10-01/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Batch failed (RuntimeError)');
    expect(screen.getByRole('button', { name: 'Retry batch for 2026-10-01' })).toBeEnabled();

    await userEvent.click(screen.getByRole('button', { name: 'Retry batch for 2026-10-01' }));

    await waitFor(() => expect(calls('post', '/api/batch/run')).toHaveLength(1));
    expect(await screen.findByText('Run ID: retry-run')).toBeVisible();
    expect(screen.getAllByText('Succeeded').length).toBeGreaterThan(0);
    expect(
      screen.getByText('Retry for 2026-10-01: Succeeded. 14 transactions loaded, 2 cases raised.')
    ).toBeVisible();
    expect(
      screen
        .getByText('Retry for 2026-10-01: Succeeded. 14 transactions loaded, 2 cases raised.')
        .closest('.toast')
    ).toHaveClass('success');

    await userEvent.click(screen.getByRole('button', { name: /Open batch run 2026-10-01/ }));
    await screen.findByRole('button', { name: 'Retry batch for 2026-10-01' });
    await userEvent.click(screen.getByRole('button', { name: 'Retry batch for 2026-10-01' }));
    expect(await screen.findByText('Run ID: failed-retry')).toBeVisible();
    expect(
      screen
        .getByText('Retry for 2026-10-01: Failed. 12 transactions loaded, 0 cases raised.')
        .closest('.toast')
    ).toHaveClass('error');
    expect(calls('post', '/api/batch/run')).toHaveLength(2);
    if (originalScroll)
      Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', originalScroll);
    else delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it('shows a Partial batch as its own status and offers it as a filter', async () => {
    const partialRun = {
      id: 'partial-run',
      business_date: '2026-10-01',
      status: 'Partial',
      trigger: 'schedule',
      started_at: '2026-10-02T01:00:00Z',
      finished_at: '2026-10-02T01:40:00Z',
      transactions_loaded: 12,
      matched_pairs: 0,
      cases_created: 0,
      error: null,
      store_day_open_status: null,
      store_days_opened: 0,
      store_days_already_open: 0,
      store_day_open_error: null,
      source_counts: { POS: 12 },
      heartbeat_at: null,
    };
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/batch/runs/history': {
        items: [partialRun],
        page: 1,
        page_size: 50,
        has_more: false,
      },
      'GET /api/batch/runs/partial-run': partialRun,
    });

    await userEvent.click(await screen.findByRole('tab', { name: 'Batch runs' }));

    expect((await screen.findAllByText('Partial')).length).toBeGreaterThan(0);
    expect(screen.getByRole('option', { name: 'Partial' })).toBeInTheDocument();
  });

  it('shows a post-close reconciliation deferral instead of a false success', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/reconcile?business_date=2026-10-01': {
        store_days: { opened: 0, totaled: 1, closed: 0, needs_review: 1, failed: 0 },
        reconciliation: {
          deferred: true,
          reason: 'Source day is not operationally closed',
          closed_stores: 0,
        },
      },
    };
    await renderAs(<ImportsPage />, ME('finance'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    expect(
      screen.getByText(
        /Run after POS transactions and control totals arrive\. Covers accessible stores for this date, including payment and settlement exceptions\./
      )
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText('Business date'), { target: { value: '2026-10-01' } });
    await userEvent.click(screen.getByRole('button', { name: 'Run reconciliation' }));

    expect(
      await screen.findByText(/Sales\/source reconciliation deferred until operational close/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Reconciliation completed for 2026-10-01/)).not.toBeInTheDocument();
    expect(calls('post', '/api/reconcile?business_date=2026-10-01')).toHaveLength(1);
  });

  it('displays nested reconciliation results returned by the manual handoff', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/reconcile?business_date=2026-10-01': {
        store_days: { opened: 0, totaled: 1, closed: 1, needs_review: 0, failed: 0 },
        reconciliation_scope: { closed_stores: 1, deferred_stores: 0 },
        reconciliation: {
          transactions_examined: 4,
          matched_pairs: 2,
          exceptions: { BALANCING_VARIANCE: 1 },
          cases_created: 1,
        },
      },
    };
    await renderAs(<ImportsPage />, ME('finance'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    fireEvent.change(screen.getByLabelText('Business date'), { target: { value: '2026-10-01' } });
    await userEvent.click(screen.getByRole('button', { name: 'Run reconciliation' }));

    expect(
      await screen.findByText(/4 transactions examined · 2 matched pairs/)
    ).toBeInTheDocument();
    expect(screen.getByText('1 case raised')).toBeInTheDocument();
    expect(screen.getByText('Reconciliation completed for 2026-10-01.')).toBeInTheDocument();
  });

  it('lets an auditor retry a failed manual reconciliation and shows the successful result', async () => {
    let attempts = 0;
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/reconcile?business_date=2026-10-01': () => {
        attempts += 1;
        if (attempts === 1) return apiFailure('Temporary audit service failure.', 503);
        return {
          store_days: { opened: 0, totaled: 1, closed: 1, needs_review: 0, failed: 0 },
          reconciliation_scope: { closed_stores: 1, deferred_stores: 0 },
          reconciliation: {
            transactions_examined: 3,
            cases_created: 0,
          },
        };
      },
    };
    await renderAs(<ImportsPage />, ME('finance'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    fireEvent.change(screen.getByLabelText('Business date'), { target: { value: '2026-10-01' } });
    await userEvent.click(screen.getByRole('button', { name: 'Run reconciliation' }));
    expect(await screen.findByText('Temporary audit service failure.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run reconciliation' })).toBeEnabled();

    await userEvent.click(screen.getByRole('button', { name: 'Run reconciliation' }));
    await waitFor(() =>
      expect(document.querySelector('.cc-run')).toHaveTextContent(
        /3 transactions examined.*0 matched pairs/
      )
    );
    expect(screen.getByText('Reconciliation completed for 2026-10-01.')).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it('lets IT configure an expected POS delivery count for Day Close', async () => {
    const closeRequired = { ...source, require_day_close: true };
    const updated = { ...closeRequired, expected_delivery_count: 3 };
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/ingest/sources': [closeRequired],
      'PUT /api/ingest/sources/POS': updated,
    });
    const input = await screen.findByRole('spinbutton', { name: 'Expected POS delivery count' });
    await userEvent.type(input, '3');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(calls('put', '/api/ingest/sources/POS').at(-1)?.[1]).toEqual({
      expected_delivery_count: 3,
    });
  });

  it('lets IT switch a pulled source to trickle polling and set its interval', async () => {
    const shopify = {
      ...source,
      source_system: 'Shopify',
      pulled: true,
      configured: true,
      delivery_mode: 'end-of-day',
      poll_interval_minutes: 15,
    };
    let current = shopify;
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/ingest/sources': () => [current],
      'PUT /api/ingest/sources/Shopify': (config) => {
        current = { ...current, ...(config?.data as object) };
        return current;
      },
    });

    const mode = await screen.findByRole('combobox', { name: 'Shopify delivery mode' });
    expect(screen.queryByRole('spinbutton', { name: /polling interval/ })).toBeNull();
    await userEvent.selectOptions(mode, 'trickle');
    expect(calls('put', '/api/ingest/sources/Shopify').at(-1)?.[1]).toEqual({
      delivery_mode: 'trickle',
    });

    const interval = await screen.findByRole('spinbutton', {
      name: 'Shopify polling interval in minutes',
    });
    expect(interval).toHaveValue(15);
    await userEvent.clear(interval);
    await userEvent.type(interval, '3');
    await userEvent.click(screen.getByRole('button', { name: 'Save interval' }));
    expect(calls('put', '/api/ingest/sources/Shopify')).toHaveLength(1); // under 5: refused here
    await userEvent.clear(interval);
    await userEvent.type(interval, '10');
    await userEvent.click(screen.getByRole('button', { name: 'Save interval' }));
    expect(calls('put', '/api/ingest/sources/Shopify').at(-1)?.[1]).toEqual({
      poll_interval_minutes: 10,
    });
  });

  it('lets IT upload total adjustments and displays staged versus unmapped outcomes', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/total-adjustment-imports/saimpadj': {
        import_id: 'import-1',
        status: 'Partially Rejected',
        record_count: 2,
        staged_count: 1,
        rejected_count: 1,
        reject_download_url: '/api/total-adjustment-imports/saimpadj/import-1/rejects',
        rejects: [{ line_id: 3, reason: 'Store Day not found' }],
        total_rows_status: 'Unmapped',
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: 'Store Day total updates' }));
    expect(screen.getByText('Unmapped')).toBeInTheDocument();
    const file = new File(['oracle records'], 'external-values.dat', { type: 'text/plain' });
    await userEvent.upload(screen.getByLabelText('Total adjustment file'), file);
    await userEvent.click(screen.getByRole('button', { name: 'Import adjustments' }));

    expect(await screen.findByText('Import Partially Rejected')).toBeInTheDocument();
    const result = screen.getByRole('status', { name: 'Total adjustment import result' });
    expect(result).toHaveTextContent(/2 records.*1 staged.*1 rejected/);
    expect(result).toHaveTextContent('Line 3: Store Day not found');
    expect(calls('post', '/api/total-adjustment-imports/saimpadj')).toHaveLength(1);
    expect(calls('post', '/api/total-adjustment-imports/saimpadj')[0][1]).toBe(file);
  });

  it('keeps total adjustment import tools unavailable to non-IT reviewers', async () => {
    await renderAs(<ImportsPage />, ME('finance'), baseRoutes);
    expect(await screen.findByRole('tab', { name: /Manual upload/ })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Store Day total updates' })).not.toBeInTheDocument();
  });

  it('lets IT import voucher lifecycle rows and displays rejects', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/voucher-imports/savo': {
        import_id: 'savo-1',
        status: 'Partially Applied',
        record_count: 2,
        applied_count: 1,
        rejected_count: 1,
        reject_download_url: '/api/voucher-imports/savo/savo-1/rejects',
        rejects: [{ line_id: 3, reason: 'Store currency is missing' }],
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);
    await userEvent.click(await screen.findByRole('tab', { name: 'Voucher lifecycle' }));
    const file = new File(['voucher event records'], 'voucher-events.dat', { type: 'text/plain' });
    await userEvent.upload(screen.getByLabelText('Voucher event file'), file);
    await userEvent.click(screen.getByRole('button', { name: 'Import vouchers' }));
    expect(await screen.findByText('Import Partially Applied')).toBeInTheDocument();
    const result = screen.getByRole('status', { name: 'Voucher event import result' });
    expect(result).toHaveTextContent(/2 records · 1 applied · 1 rejected/);
    expect(result).toHaveTextContent('Line 3: Store currency is missing');
    expect(calls('post', '/api/voucher-imports/savo')).toHaveLength(1);
    expect(calls('post', '/api/voucher-imports/savo')[0][1]).toBe(file);
  });

  it('keeps voucher import unavailable to non-IT reviewers', async () => {
    await renderAs(<ImportsPage />, ME('finance'), baseRoutes);
    expect(screen.queryByRole('tab', { name: 'Voucher lifecycle' })).not.toBeInTheDocument();
  });

  it('lets IT prepare a promotion snapshot and download mapped references', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'POST /api/reference-imports/rpm-promotions/transform': new WithHeaders(
        new Blob(['55|301\n']),
        { 'x-input-records': '1', 'x-output-records': '1' }
      ),
    };
    await renderAs(<ImportsPage />, ME('it'), routes);
    await userEvent.click(await screen.findByRole('tab', { name: 'Promotions' }));
    const file = new File(['301|55|-2|1|RPM|1|1|20261130|Deal|Regular|Simple|'], 'prmdtldm.txt');
    await userEvent.upload(screen.getByLabelText('Promotion snapshot file'), file);
    await userEvent.click(screen.getByRole('button', { name: 'Transform promotion file' }));

    const result = await screen.findByRole('status', {
      name: 'Promotion reference preparation result',
    });
    expect(result).toHaveTextContent('1 source records · 1 promotion records');
    expect(
      screen.getByRole('button', { name: 'Download prepared promotion file' })
    ).toBeInTheDocument();
    expect(calls('post', '/api/reference-imports/rpm-promotions/transform')[0][1]).toBe(file);
  });

  it('keeps promotion reference preparation unavailable to non-IT reviewers', async () => {
    await renderAs(<ImportsPage />, ME('finance'), baseRoutes);
    expect(screen.queryByRole('tab', { name: 'Promotions' })).not.toBeInTheDocument();
  });

  it('uses generic import names and exposes every IT import section', async () => {
    await renderAs(<ImportsPage />, ME('it'), baseRoutes);
    const tabs = await screen.findByRole('tablist', { name: 'Import sections' });
    expect(tabs).toHaveClass('imports-tabs');
    expect(screen.queryByText(/Oracle|RMS|SAIMPADJ|SAVO|RTLOG|RPM/i)).not.toBeInTheDocument();
    for (const label of ['Voucher lifecycle', 'Promotions', 'Demo tools']) {
      expect(within(tabs).getByRole('tab', { name: label })).toBeVisible();
    }

    await userEvent.click(screen.getByRole('tab', { name: 'Store Day total updates' }));
    expect(
      screen.getByRole('heading', { name: 'Import Store Day total adjustments' })
    ).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: 'Voucher lifecycle' }));
    expect(screen.getByRole('heading', { name: 'Import voucher events' })).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: 'Promotions' }));
    expect(screen.getByRole('heading', { name: 'Prepare promotion references' })).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: 'Manual upload' }));
    expect(screen.getByRole('heading', { name: 'Manual source upload' })).toBeVisible();
    expect(screen.getByText('POS event log')).toBeInTheDocument();
  });

  it('previews CSV first, ingests only after confirmation, then shows the upload result', async () => {
    let uploadCompleted = false;
    const routes: Routes = {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': {
        transaction_columns: [
          'record_type',
          'source_record_id',
          'event_time',
          'amount',
          'store_id',
        ],
        pos_control_columns: ['store_id', 'business_date', 'register_id'],
      },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'GET /api/ingest/stats': () =>
        uploadCompleted
          ? { source_records: { Processed: 2 }, transactions: { Exception: 1 } }
          : { source_records: {}, transactions: {} },
      'POST /api/ingest/csv/preview': {
        source_system: 'POS',
        records_received: 2,
        valid: 2,
        quarantined: 0,
        errors: [],
        errors_truncated: false,
        stores: ['S1', 'S2'],
        business_dates: ['2026-10-01', '2026-10-02'],
      },
      'POST /api/ingest/csv': () => {
        uploadCompleted = true;
        return {
          source_system: 'POS',
          delivery_id: 'MANUAL-TEST-1',
          received: 2,
          archived: 2,
          duplicates_skipped: 0,
          quarantined: 0,
          canonical_created: 2,
          automatic_audit: {
            enabled: true,
            runs: [
              {
                business_date: '2026-10-01',
                stores: 1,
                store_ids: ['S1'],
                transactions_examined: 1,
                cases_created: 1,
                store_days: {
                  opened: 0,
                  totaled: 1,
                  closed: 1,
                  needs_review: 0,
                  failed: 0,
                },
                case_investigation: {
                  enabled: true,
                  new_cases_investigated: 1,
                  new_cases_failed: 1,
                  waiting_cases_resumed: 2,
                },
              },
              {
                business_date: '2026-10-02',
                stores: 1,
                store_ids: ['S2'],
                transactions_examined: 1,
                cases_created: 0,
                case_investigation: {
                  enabled: true,
                  new_cases_investigated: 0,
                  waiting_cases_resumed: 1,
                },
              },
              {
                business_date: '2026-10-03',
                stores: 1,
                store_ids: ['S3'],
                transactions_examined: 1,
                cases_created: 0,
                case_investigation: {
                  enabled: true,
                  new_cases_investigated: 0,
                  new_cases_failed: 0,
                  waiting_cases_resumed: 0,
                  waiting_cases_failed: 1,
                },
              },
            ],
          },
        };
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    expect(await screen.findByText(/Expected canonical columns for POS/)).toBeInTheDocument();
    const file = new File(
      [
        'record_type,source_record_id,event_time,amount,store_id\nSale,POS-1,2026-10-01T10:00:00Z,12.00,S1\nSale,POS-2,2026-10-02T10:00:00Z,15.00,S2',
      ],
      'pos-sales.csv',
      { type: 'text/csv' }
    );
    const fileInput = screen.getByLabelText('CSV file') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [file] } });
    fireEvent.submit(fileInput.closest('form')!);
    expect(fileInput.files).toHaveLength(1);
    expect(fileInput.files?.[0]?.name).toBe('pos-sales.csv');
    expect(calls('post', '/api/ingest/csv/preview')).toHaveLength(0);

    await waitFor(() =>
      expect(
        calls('post', '/api/ingest/csv/preview'),
        JSON.stringify(screen.queryByRole('alert')?.textContent ?? 'no error alert')
      ).toHaveLength(1)
    );
    expect(await screen.findByText('Review before ingesting')).toBeInTheDocument();
    expect(
      screen.getByText(/2 records; 2 valid and 0 expected to be quarantined/)
    ).toBeInTheDocument();
    expect(screen.getByText('Stores: S1, S2')).toBeInTheDocument();
    expect(screen.getByText('Business dates: 2026-10-01, 2026-10-02')).toBeInTheDocument();
    expect(calls('post', '/api/ingest/csv')).toHaveLength(0);

    fireEvent.submit(screen.getByRole('button', { name: 'Confirm and ingest' }).closest('form')!);
    await waitFor(() => expect(calls('post', '/api/ingest/csv')).toHaveLength(1));
    expect(await screen.findByText('Upload result')).toBeInTheDocument();
    expect(
      screen.getByText(/2 records · 2 archived · 0 duplicates skipped · 0 quarantined/)
    ).toBeInTheDocument();
    expect(screen.getByText(/MANUAL-TEST-1/)).toBeInTheDocument();
    expect(screen.getByText(/Automatic audit after import/)).toBeInTheDocument();
    const importStages = within(screen.getByRole('list', { name: 'Import stages' })).getAllByRole(
      'listitem'
    );
    expect(importStages).toHaveLength(4);
    expect(importStages[0]).toHaveTextContent(/2\s*Source records/);
    expect(importStages[1]).toHaveTextContent(/2\s*Normalized/);
    expect(importStages[2]).toHaveTextContent(/0\s*Matched/);
    expect(importStages[3]).toHaveTextContent(/1\s*Exceptions/);
    const auditRows = within(
      screen.getByRole('table', { name: 'Automatic audit outcomes' })
    ).getAllByRole('row');
    expect(auditRows).toHaveLength(4);
    expect(auditRows[1]).toHaveTextContent('1 store');
    expect(auditRows[1]).toHaveTextContent('1 transaction checked · 1 case raised');
    expect(auditRows[1]).toHaveTextContent(
      '0 opened · 1 totaled · 1 closed · 0 needs review · 0 failed'
    );
    expect(auditRows[2]).toHaveTextContent('1 transaction checked · 0 cases raised');
    expect(auditRows[1]).toHaveTextContent(
      '1 new case investigated · 1 failed · 2 waiting cases resumed'
    );
    expect(auditRows[2]).toHaveTextContent('0 new cases investigated · 1 waiting case resumed');
    expect(auditRows[3]).toHaveTextContent(
      '0 new cases investigated · 0 waiting cases resumed · 1 waiting recheck failed'
    );
    expect(screen.getByText('Data loaded; batch has not run')).toBeInTheDocument();
    expect(screen.queryByText('No data loaded yet')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Review cases' })).not.toBeInTheDocument();
    expect(screen.getAllByText('Sales Auditor or Finance must review these cases.')).toHaveLength(
      3
    );
    expect(calls('post', '/api/ingest/csv')).toHaveLength(1);
    expect(calls('post', '/api/ingest/csv')[0][1]).toMatchObject({
      source_system: 'POS',
      csv_data: file instanceof File ? await file.text() : '',
      profile_id: null,
    });
  });

  it('shows queued automatic audit work when the import pipeline is asynchronous', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': {
        transaction_columns: [
          'record_type',
          'source_record_id',
          'event_time',
          'amount',
          'store_id',
        ],
        pos_control_columns: ['store_id', 'business_date', 'register_id'],
      },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'POST /api/ingest/csv/preview': {
        source_system: 'POS',
        records_received: 1,
        valid: 1,
        quarantined: 0,
        errors: [],
        errors_truncated: false,
        stores: ['S1'],
        business_dates: ['2026-10-01'],
      },
      'POST /api/ingest/csv': {
        source_system: 'POS',
        delivery_id: 'MANUAL-QUEUED-1',
        received: 1,
        archived: 1,
        duplicates_skipped: 0,
        quarantined: 0,
        canonical_created: 1,
        automatic_audit: {
          enabled: true,
          pipeline: 'jobs',
          settle_jobs_enqueued: 2,
          audit_jobs_enqueued: 0,
          bank_settlement_jobs_enqueued: 1,
          runs: [],
        },
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);
    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    const file = new File(
      [
        'record_type,source_record_id,event_time,amount,store_id\nSale,POS-1,2026-10-01T10:00:00Z,12.00,S1',
      ],
      'queued.csv',
      { type: 'text/csv' }
    );
    fireEvent.change(screen.getByLabelText('CSV file'), { target: { files: [file] } });
    fireEvent.submit(screen.getByLabelText('CSV file').closest('form')!);
    await screen.findByText('Review before ingesting');
    fireEvent.submit(screen.getByRole('button', { name: 'Confirm and ingest' }).closest('form')!);

    const queuedStatus = (await screen.findByText(/2 Store Day jobs queued/)).closest<HTMLElement>(
      '[role="status"]'
    );
    if (!queuedStatus) throw new Error('Queued audit status was not rendered.');
    expect(queuedStatus).toHaveTextContent('2 Store Day jobs queued');
    expect(queuedStatus).toHaveTextContent('1 bank settlement job queued');
    expect(within(queuedStatus).getByRole('link', { name: 'System Health' })).toHaveAttribute(
      'href',
      '/diagnostics/health'
    );
    expect(
      screen.queryByRole('table', { name: 'Automatic audit outcomes' })
    ).not.toBeInTheDocument();
  });

  it('groups same-date multi-store audit outcomes and scopes case review to both stores', async () => {
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': {
        transaction_columns: [
          'record_type',
          'source_record_id',
          'event_time',
          'amount',
          'store_id',
        ],
        pos_control_columns: ['store_id', 'business_date', 'register_id'],
      },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'POST /api/ingest/csv/preview': {
        source_system: 'POS',
        records_received: 2,
        valid: 2,
        quarantined: 0,
        errors: [],
        errors_truncated: false,
        stores: ['S1', 'S2'],
        business_dates: ['2026-10-01'],
      },
      'POST /api/ingest/csv': {
        source_system: 'POS',
        delivery_id: 'MULTI-STORE-1',
        records_received: 2,
        records_archived: 2,
        duplicates_skipped: 0,
        quarantined: 0,
        transactions_created: 2,
        register_events_created: 0,
        register_events_quarantined: 0,
        not_mapped: 0,
        problems: [],
        automatic_audit: {
          enabled: true,
          runs: [
            {
              business_date: '2026-10-01',
              stores: 2,
              store_ids: ['S1', 'S2'],
              transactions_examined: 2,
              cases_created: 1,
              store_days: {
                opened: 2,
                totaled: 2,
                closed: 1,
                needs_review: 1,
                failed: 0,
              },
              case_investigation: {
                enabled: true,
                new_cases_investigated: 1,
                new_cases_failed: 0,
                waiting_cases_resumed: 0,
              },
            },
          ],
        },
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    const fileInput = screen.getByLabelText('CSV file') as HTMLInputElement;
    const file = new File(
      [
        'record_type,source_record_id,event_time,amount,store_id\nSale,POS-1,2026-10-01T10:00:00Z,12.00,S1\nSale,POS-2,2026-10-01T10:05:00Z,15.00,S2',
      ],
      'multi-store-pos.csv',
      { type: 'text/csv' }
    );
    fireEvent.change(fileInput, { target: { files: [file] } });
    fireEvent.submit(fileInput.closest('form')!);
    expect(await screen.findByText('Review before ingesting')).toBeVisible();
    fireEvent.submit(screen.getByRole('button', { name: 'Confirm and ingest' }).closest('form')!);

    const outcomes = await screen.findByRole('table', { name: 'Automatic audit outcomes' });
    const run = within(outcomes).getByRole('row', { name: /2 stores/ });
    expect(run).toHaveTextContent('2 transactions checked · 1 case raised');
    expect(run).toHaveTextContent('2 opened · 2 totaled · 1 closed · 1 needs review · 0 failed');
    expect(within(run).queryByRole('link', { name: 'Review cases' })).not.toBeInTheDocument();
    expect(
      within(run).getByText('Sales Auditor or Finance must review these cases.')
    ).toBeInTheDocument();
  });

  it('locks upload inputs during requests and requires a fresh preview after replacing the file', async () => {
    let finishPreview!: (value: object) => void;
    let finishIngest!: (value: object) => void;
    let previewRequests = 0;
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': { transaction_columns: [], pos_control_columns: [] },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'POST /api/ingest/csv/preview': () => {
        previewRequests += 1;
        if (previewRequests === 1) {
          return new Promise((resolve) => {
            finishPreview = resolve;
          });
        }
        return {
          source_system: 'POS',
          records_received: 1,
          valid: 1,
          quarantined: 0,
          errors: [],
          errors_truncated: false,
          stores: ['S1'],
          business_dates: ['2026-10-01'],
        };
      },
      'POST /api/ingest/csv': () =>
        new Promise((resolve) => {
          finishIngest = resolve;
        }),
    });
    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    const format = screen.getByLabelText('File format');
    const sourceSystem = screen.getByLabelText('Source system');
    const profile = screen.getByLabelText('Feed profile (optional)');
    const fileInput = screen.getByLabelText('CSV file') as HTMLInputElement;
    await userEvent.upload(
      fileInput,
      new File(['record_type,source_record_id\nSale,OLD'], 'first.csv', { type: 'text/csv' })
    );
    fireEvent.submit(fileInput.closest('form')!);
    await waitFor(() => expect(calls('post', '/api/ingest/csv/preview')).toHaveLength(1));

    expect(format).toBeDisabled();
    expect(sourceSystem).toBeDisabled();
    expect(profile).toBeDisabled();
    expect(fileInput).toBeDisabled();
    finishPreview({
      source_system: 'POS',
      records_received: 1,
      valid: 1,
      quarantined: 0,
      errors: [],
      errors_truncated: false,
      stores: ['S1'],
      business_dates: ['2026-10-01'],
    });
    expect(await screen.findByText('Review before ingesting')).toBeInTheDocument();
    expect(fileInput).toBeEnabled();

    await userEvent.upload(
      fileInput,
      new File(['record_type,source_record_id\nSale,NEW'], 'replacement.csv', { type: 'text/csv' })
    );
    expect(screen.queryByText('Review before ingesting')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review file' })).toBeEnabled();

    fireEvent.submit(fileInput.closest('form')!);
    expect(await screen.findByText('Review before ingesting')).toBeInTheDocument();
    fireEvent.submit(screen.getByRole('button', { name: 'Confirm and ingest' }).closest('form')!);
    await waitFor(() => expect(calls('post', '/api/ingest/csv')).toHaveLength(1));
    expect(fileInput).toBeDisabled();
    expect(format).toBeDisabled();
    expect(sourceSystem).toBeDisabled();
    finishIngest({
      source_system: 'POS',
      delivery_id: 'MANUAL-REPLACEMENT',
      received: 1,
      archived: 1,
      duplicates_skipped: 0,
      quarantined: 0,
      canonical_created: 1,
      automatic_audit: null,
    });
    expect(await screen.findByText(/MANUAL-REPLACEMENT/)).toBeInTheDocument();
    expect(calls('post', '/api/ingest/csv')[0][1]).toMatchObject({
      csv_data: 'record_type,source_record_id\nSale,NEW',
    });
  });

  it('explains that non-IT reviewers can inspect imports but cannot upload files', async () => {
    await renderAs(<ImportsPage />, ME('finance'), baseRoutes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    expect(
      await screen.findByText('Only an IT administrator can upload source files.')
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('CSV file')).not.toBeInTheDocument();
    expect(calls('get', '/api/ingest/profiles')).toHaveLength(0);
  });

  it('previews a POS event log and ingests only after operator confirmation', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': { transaction_columns: [], pos_control_columns: [] },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'POST /api/ingest/pos-log/profile': {
        transactions: 2,
        valid_records: 2,
        quarantined_records: 0,
        store_id: 'S1',
        business_date: '2026-10-01',
        ingestable_records: 2,
        register_events: 1,
        validation_errors: [],
        validation_errors_truncated: false,
        ingest_blockers: [],
      },
      'POST /api/ingest/pos-log': {
        source_system: 'POS',
        delivery_id: 'MANUAL-RTLOG-1',
        business_date: '2026-10-01',
        transactions: 2,
        sales_and_returns: {
          archived: 2,
          duplicates_skipped: 0,
          quarantined: 0,
          canonical_created: 2,
        },
        register_events: { created: 1, quarantined: 0 },
        not_mapped: [],
        problems: [],
        automatic_audit: null,
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    await userEvent.selectOptions(screen.getByLabelText('File format'), 'rtlog');
    expect(screen.getByLabelText('Source system')).toBeDisabled();
    const file = new File(['RTLOG sample records'], 'pos-day.rtlog', { type: 'text/plain' });
    const fileInput = screen.getByLabelText('POS event log file') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [file] } });
    fireEvent.submit(fileInput.closest('form')!);

    await waitFor(() => expect(calls('post', '/api/ingest/pos-log/profile')).toHaveLength(1));
    expect(await screen.findByText(/POS event log preview for/)).toBeInTheDocument();
    expect(screen.getByText(/2 sale\/return records · 1 register events/)).toBeInTheDocument();
    expect(screen.getByText('Stores: S1')).toBeInTheDocument();
    expect(calls('post', '/api/ingest/pos-log')).toHaveLength(0);
    expect(calls('post', '/api/ingest/pos-log/profile')[0][1]).toMatchObject({
      format: 'rtlog',
      content: 'RTLOG sample records',
      currency: 'USD',
    });

    fireEvent.submit(screen.getByRole('button', { name: 'Confirm and ingest' }).closest('form')!);
    await waitFor(() => expect(calls('post', '/api/ingest/pos-log')).toHaveLength(1));
    expect(await screen.findByText('Upload result')).toBeInTheDocument();
    expect(calls('post', '/api/ingest/pos-log')[0][1]).toMatchObject({
      format: 'rtlog',
      content: 'RTLOG sample records',
      currency: 'USD',
    });
  });

  it('blocks POS event log ingest when preview reports unresolved mapping blockers', async () => {
    const routes: Routes = {
      ...baseRoutes,
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': { transaction_columns: [], pos_control_columns: [] },
      'GET /api/ingest/quarantine': { deliveries: [], total: 0, offset: 0, limit: 25 },
      'POST /api/ingest/pos-log/profile': {
        transactions: 1,
        valid_records: 0,
        quarantined_records: 0,
        store_id: 'S1',
        business_date: '2026-10-01',
        ingestable_records: 0,
        register_events: 0,
        validation_errors: [],
        validation_errors_truncated: false,
        ingest_blockers: ['No supported sales or return records were mapped.'],
      },
    };
    await renderAs(<ImportsPage />, ME('it'), routes);

    await userEvent.click(await screen.findByRole('tab', { name: /Manual upload/ }));
    await userEvent.selectOptions(screen.getByLabelText('File format'), 'rtlog');
    const file = new File(['unsupported record'], 'pos-day.rtlog', { type: 'text/plain' });
    const fileInput = screen.getByLabelText('POS event log file') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [file] } });
    fireEvent.submit(fileInput.closest('form')!);

    expect(await screen.findByText(/This event log cannot be ingested yet/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fix file before ingesting' })).toBeDisabled();
    expect(calls('post', '/api/ingest/pos-log')).toHaveLength(0);
  });
});

describe('Imports quarantine recovery', () => {
  it('opens a corrected-file upload for the selected source and delivery', async () => {
    await renderAs(<ImportsPage />, ME('it'), {
      ...baseRoutes,
      'GET /api/ingest/stats': { source_records: { Quarantined: 99 }, transactions: {} },
      'GET /api/ingest/deliveries/history': {
        items: [
          {
            source_system: 'POS',
            delivery_id: 'delivery-1',
            received_at: '2026-12-02T10:00:00Z',
            records: 1,
            processed: 0,
            quarantined: 1,
            last_error: 'Unknown product code',
          },
        ],
        has_more: true,
      },
      'GET /api/ingest/quarantine': {
        items: [
          {
            id: 'q-1',
            source_system: 'POS',
            delivery_id: 'delivery-1',
            source_record_id: 'record-1',
            reason: 'Unknown product code',
            received_at: '2026-12-02T10:00:00Z',
          },
        ],
        has_more: true,
      },
      'GET /api/ingest/profiles': [],
      'GET /api/ingest/contracts': { transaction_columns: [], pos_control_columns: [] },
    });

    await userEvent.click(await screen.findByRole('tab', { name: /Source feeds/ }));
    await userEvent.click(
      await screen.findByRole('button', {
        name: 'Review 1 quarantined records from delivery-1',
      })
    );
    expect(await screen.findByText('Unknown product code')).toBeInTheDocument();
    expect(screen.getByText('Page 1 · 1 quarantined record shown · more available')).toBeVisible();
    expect(screen.getByLabelText('Quarantine source')).toHaveValue('POS');
    expect(screen.getByLabelText('Filter by delivery ID')).toHaveValue('delivery-1');
    await userEvent.click(screen.getByRole('button', { name: /Prepare corrected .* file/ }));

    expect(await screen.findByRole('heading', { name: 'Manual source upload' })).toBeVisible();
    expect(screen.getByLabelText('Source system')).toHaveValue('POS');
    expect(screen.getByLabelText('CSV file')).toBeInTheDocument();
    expect(screen.queryByText('Review before ingesting')).not.toBeInTheDocument();
  });

  it('tells reviewers without upload access to ask IT for a corrected delivery', async () => {
    await renderAs(<ImportsPage />, ME('finance'), {
      ...baseRoutes,
      'GET /api/ingest/quarantine': {
        items: [
          {
            id: 'q-1',
            source_system: 'POS',
            delivery_id: 'delivery-1',
            source_record_id: 'record-1',
            reason: 'Unknown product code',
            received_at: '2026-12-02T10:00:00Z',
          },
        ],
        has_more: false,
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: /Quarantine/ }));
    await userEvent.selectOptions(screen.getByLabelText('Quarantine source'), 'POS');
    await userEvent.type(screen.getByLabelText('Filter by delivery ID'), 'delivery-1');
    expect(await screen.findByText('Unknown product code')).toBeInTheDocument();
    expect(
      screen.getByText('Ask IT to correct the source and arrange a new delivery.')
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: /Prepare corrected/ })).not.toBeInTheDocument();
  });

  it('shows a retryable error instead of an empty result when quarantine fails to load', async () => {
    let attempts = 0;
    await renderAs(<ImportsPage />, ME('finance'), {
      ...baseRoutes,
      'GET /api/ingest/stats': {
        source_records: { Quarantined: 1 },
        transactions: {},
      },
      'GET /api/ingest/quarantine': () => {
        attempts += 1;
        if (attempts === 1) return apiFailure('Temporary quarantine outage', 503);
        if (attempts === 3) return apiFailure('Filtered quarantine request failed', 503);
        return {
          items: [
            {
              id: 'q-1',
              source_system: 'POS',
              delivery_id: 'delivery-1',
              source_record_id: 'record-1',
              reason: 'Unknown item SKU-404',
              received_at: '2026-12-02T10:00:00Z',
            },
          ],
          has_more: false,
        };
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: /Quarantine/ }));
    expect(await screen.findByText('Temporary quarantine outage')).toBeInTheDocument();
    expect(screen.queryByText('Nothing in quarantine')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry quarantine' }));
    expect(await screen.findByText('Unknown item SKU-404')).toBeInTheDocument();
    expect(attempts).toBe(2);

    fireEvent.change(screen.getByLabelText('Filter by delivery ID'), {
      target: { value: 'missing-delivery' },
    });
    expect(await screen.findByText('Filtered quarantine request failed')).toBeInTheDocument();
    expect(screen.queryByText('Unknown item SKU-404')).not.toBeInTheDocument();
    expect(screen.queryByText('Nothing in quarantine')).not.toBeInTheDocument();
  });

  it('keeps the latest quarantine filter results when an older request finishes late', async () => {
    let finishFirstFilter!: (value: unknown) => void;
    const record = (id: string, reason: string) => ({
      id,
      source_system: 'POS',
      delivery_id: id,
      source_record_id: id,
      reason,
      received_at: '2026-12-02T10:00:00Z',
    });
    await renderAs(<ImportsPage />, ME('finance'), {
      ...baseRoutes,
      'GET /api/ingest/quarantine': (config) => {
        const deliveryId = (config?.params as { delivery_id?: string } | undefined)?.delivery_id;
        if (deliveryId === 'first') {
          return new Promise((resolve) => {
            finishFirstFilter = resolve;
          });
        }
        return {
          items: [
            record(
              deliveryId === 'second' ? 'second' : 'initial',
              `${deliveryId ?? 'Initial'} result`
            ),
          ],
          has_more: false,
        };
      },
    });

    await userEvent.click(await screen.findByRole('tab', { name: /Quarantine/ }));
    expect(await screen.findByText('Initial result')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Filter by delivery ID'), {
      target: { value: 'first' },
    });
    await waitFor(() => expect(calls('get', '/api/ingest/quarantine')).toHaveLength(2));
    fireEvent.change(screen.getByLabelText('Filter by delivery ID'), {
      target: { value: 'second' },
    });
    expect(await screen.findByText('second result')).toBeInTheDocument();

    finishFirstFilter({ items: [record('first', 'first result')], has_more: false });
    await waitFor(() => expect(screen.getByText('second result')).toBeInTheDocument());
    expect(screen.queryByText('first result')).not.toBeInTheDocument();
  });
});
