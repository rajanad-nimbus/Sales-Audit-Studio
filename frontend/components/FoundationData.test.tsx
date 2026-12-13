import { useState } from 'react';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { FoundationData } from '@/components/FoundationData';
import { apiFailure, ME, calls, renderAs } from '@/test/utils';

const noRuns = { items: [], total: 0, offset: 0, limit: 30 };

describe('ERP-owned Foundation data', () => {
  it('documents Store timezone as ERP-synced data for future-date audit rules', async () => {
    await renderAs(<FoundationData view="import" />, ME('finance'), {
      'GET /api/foundation/import/runs': noRuns,
    });
    await userEvent.click(await screen.findByRole('tab', { name: /Stores/ }));

    const batchSearch = await screen.findByPlaceholderText('Batch, file, uploader or batch ID');
    expect(batchSearch).toBeVisible();
    expect(await screen.findByText('No sync batches yet')).toBeVisible();
    expect(screen.getByText('Preview an ERP batch to start a sync.')).toBeVisible();
    expect(screen.queryByText(/batch\(es\) match/)).not.toBeInTheDocument();
    await userEvent.type(batchSearch, 'missing');
    expect(await screen.findByText('No matching batches')).toBeVisible();
    expect(
      screen.getByText('Clear the filters or preview an ERP batch to start a sync.')
    ).toBeVisible();
    expect(screen.queryByText('No CSV imports yet')).not.toBeInTheDocument();
    expect(screen.getByText(/Upload an ERP source snapshot/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download CSV template' })).toBeVisible();
  });

  it('keeps every Foundation group read-only and routes sync through the reviewed upload flow', async () => {
    await renderAs(<FoundationData />, ME('finance'), {
      'GET /api/foundation': { items: [], total: 0, category_counts: {} },
      'GET /api/foundation/import/runs': noRuns,
    });

    const groups = [
      ['Stores', 'stores'],
      ['Products', 'products'],
      ['Calendar', 'calendar'],
      ['Tenders', 'tenders'],
      ['Registers & cashiers', 'registers'],
      ['Bank accounts & tax', 'accounts'],
      ['Source mappings', 'partner-inventory-maps'],
      ['Reference fields', 'reference-fields'],
    ];
    for (const [label, tab] of groups) {
      await userEvent.click(await screen.findByRole('tab', { name: new RegExp(`^${label}`) }));
      expect(await screen.findByText(new RegExp(`No ${label.toLowerCase()} yet`))).toBeVisible();
      expect(screen.getByText('Upload an ERP sync batch to populate these records.')).toBeVisible();
      expect(screen.getByRole('link', { name: 'Upload ERP batch' })).toHaveAttribute(
        'href',
        `/foundation?view=upload&foundation_tab=${tab}`
      );
      expect(screen.queryByRole('button', { name: /Add|Edit|Save/ })).toBeNull();
    }
    expect(calls('post', '/api/foundation')).toHaveLength(0);
    expect(calls('put', '/api/foundation')).toHaveLength(0);
  });

  it('switches to ERP sync when the same-page upload URL changes', async () => {
    const returnTo =
      '/foundation?tab=registers&category=Cashier&case_id=case-1&store_id=STORE-1&business_date=2026-12-01&transaction_id=TX-1&code=CASHIER-UNKNOWN';
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(null, '', returnTo);

    function RouteHarness() {
      const [, refresh] = useState(0);
      return (
        <>
          <button
            onClick={() => {
              const link = document.querySelector<HTMLAnchorElement>('a[href*="view=upload"]');
              if (!link) throw new Error('ERP batch link was not rendered');
              window.history.pushState(null, '', link.href);
              refresh((version) => version + 1);
            }}
          >
            Follow ERP batch link
          </button>
          <FoundationData />
        </>
      );
    }

    try {
      await renderAs(<RouteHarness />, ME('finance'), {
        'GET /api/foundation': { items: [], total: 0, category_counts: {} },
        'GET /api/foundation/import/runs': noRuns,
      });
      expect(await screen.findByLabelText('Search Cashier')).toHaveValue('CASHIER-UNKNOWN');
      await userEvent.click(screen.getByRole('button', { name: 'Follow ERP batch link' }));

      expect(await screen.findByRole('heading', { name: 'Foundation data sync' })).toBeVisible();
      expect(screen.getByRole('link', { name: 'Return to case' })).toHaveAttribute(
        'href',
        '/cases/case-1'
      );
      expect(screen.getByLabelText('Batch name')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Upload ERP batch' })).toBeInTheDocument();
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });

  it('includes the ERP timezone attribute in the Store sync template', async () => {
    let downloaded: Blob | undefined;
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: (blob: Blob) => {
        downloaded = blob;
        return 'blob:foundation-template';
      },
    });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: () => undefined });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    try {
      await renderAs(<FoundationData view="import" />, ME('finance'), {
        'GET /api/foundation/import/runs': noRuns,
      });
      await userEvent.click(await screen.findByRole('tab', { name: /Stores/ }));
      await userEvent.click(screen.getByRole('button', { name: 'Download CSV template' }));

      expect(await downloaded?.text()).toBe(
        'category,code,name,active,attr_iana_timezone,attributes_json\r\n'
      );
      expect(click).toHaveBeenCalledOnce();
    } finally {
      click.mockRestore();
      Object.defineProperty(URL, 'createObjectURL', {
        configurable: true,
        value: originalCreate,
      });
      Object.defineProperty(URL, 'revokeObjectURL', {
        configurable: true,
        value: originalRevoke,
      });
    }
  });

  it('shows Product records as read-only and links to the ERP batch flow', async () => {
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(null, '', '/foundation?tab=products');
    try {
      await renderAs(<FoundationData />, ME('finance'), {
        'GET /api/foundation': {
          items: [
            {
              id: 'product-shirt',
              category: 'Product',
              code: 'SHIRT-1',
              name: 'Cotton shirt',
              active: true,
              attributes: { effective_from: '2026-12-01' },
            },
          ],
          total: 1,
          category_counts: { Product: 1 },
        },
        'GET /api/foundation/import/runs': noRuns,
      });

      expect(await screen.findByText('SHIRT-1')).toBeInTheDocument();
      expect(screen.getByText('Cotton shirt')).toBeInTheDocument();
      expect(screen.getByText('2026-12-01 – No end date')).toBeInTheDocument();
      expect(screen.getByText(/ERP-owned reference data is read-only/)).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Upload ERP batch' })).toHaveAttribute(
        'href',
        '/foundation?view=upload&foundation_tab=products'
      );
      expect(screen.queryByRole('button', { name: /Add|Edit|Save/ })).toBeNull();
      expect(calls('get', '/api/foundation')[0][1]?.params).toMatchObject({
        categories: 'Product,Item',
      });
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });

  it('keeps the direct upload route read-only for auditors', async () => {
    await renderAs(<FoundationData view="import" />, ME('viewer'), {});

    expect(await screen.findByText(/ERP reference data is read-only for your role/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Upload ERP batch' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Batch name')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apply ERP batch' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'ERP sync batch history' })
    ).not.toBeInTheDocument();
    expect(calls('get', '/api/foundation/import/runs')).toHaveLength(0);
    expect(calls('post', '/api/foundation/import/preview')).toHaveLength(0);
    expect(calls('post', '/api/foundation/import')).toHaveLength(0);
  });

  it('lets admins use the ERP sync route, matching the backend role policy', async () => {
    await renderAs(<FoundationData view="import" />, ME('admin'), {
      'GET /api/foundation/import/runs': noRuns,
    });

    expect(await screen.findByRole('button', { name: 'Upload ERP batch' })).toBeVisible();
    expect(screen.getByLabelText('Batch name')).toBeVisible();
    expect(screen.queryByText(/read-only for your role/)).not.toBeInTheDocument();
  });

  it.each([
    { category: 'Cashier', code: 'C-9' },
    { category: 'Register', code: 'R-4' },
  ])(
    'filters a case-linked $category lookup and preserves context in the ERP batch handoff',
    async ({ category, code }) => {
      const originalPath = `${window.location.pathname}${window.location.search}`;
      window.history.replaceState(
        null,
        '',
        `/foundation?tab=registers&case_id=case-1&store_id=STORE-1&business_date=2026-12-01&transaction_id=TX-1&category=${category}&code=${code}`
      );
      try {
        await renderAs(<FoundationData />, ME('finance'), {
          'GET /api/foundation': {
            items: [],
            total: 0,
            category_counts: {},
          },
          'GET /api/foundation/import/runs': noRuns,
        });

        expect(
          await screen.findByText(`No ${category.toLowerCase()} references found`)
        ).toBeVisible();
        expect(
          screen.getByText(
            /Check the POS identifier against its source record.*upload a sync batch and rerun validation/i
          )
        ).toBeVisible();
        expect(screen.getByText(`Showing ${category} references`)).toBeVisible();
        expect(screen.getByLabelText(`Search ${category}`)).toHaveValue(code);
        await waitFor(() => {
          expect(calls('get', '/api/foundation').at(-1)?.[1]?.params).toMatchObject({
            categories: category,
            q: code,
          });
        });
        await userEvent.click(screen.getByRole('button', { name: 'Show registers and cashiers' }));
        expect(screen.queryByText(`Showing ${category} references`)).not.toBeInTheDocument();
        await waitFor(() => {
          expect(calls('get', '/api/foundation').at(-1)?.[1]?.params).toMatchObject({
            categories: 'Register,Cashier',
            q: code,
          });
        });

        const upload = await screen.findByRole('link', { name: 'Upload ERP batch' });
        expect(upload).toHaveAttribute(
          'href',
          `/foundation?view=upload&foundation_tab=registers&case_id=case-1&store_id=STORE-1&business_date=2026-12-01&transaction_id=TX-1&category=${category}&code=${code}`
        );
      } finally {
        window.history.replaceState(null, '', originalPath || '/');
      }
    }
  );

  it('gives a read-only auditor the Finance/IT handoff for an approved ERP reference sync', async () => {
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(
      null,
      '',
      '/foundation?tab=stores&category=Store&code=STORE-UNKNOWN'
    );
    try {
      await renderAs(<FoundationData />, ME('analyst'), {
        'GET /api/foundation': { items: [], total: 0, category_counts: {} },
      });

      expect(await screen.findByText('No store references found')).toBeVisible();
      expect(
        screen.getByText(
          'Check the POS identifier against its source record. If the reference is valid in ERP, Finance or IT can upload a sync batch; rerun validation after sync.'
        )
      ).toBeVisible();
      expect(screen.queryByRole('link', { name: 'Upload ERP batch' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Add|Edit|Save/ })).toBeNull();
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });

  it('keeps a return path to the case when the ERP batch upload is opened from case resolution', async () => {
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(
      null,
      '',
      '/foundation?view=upload&foundation_tab=products&case_id=123e4567-e89b-12d3-a456-426614174000&code=SKU-NEW'
    );
    try {
      await renderAs(<FoundationData />, ME('finance'), {
        'GET /api/foundation/import/runs': noRuns,
      });

      expect(await screen.findByRole('tab', { name: /Products/ })).toBeVisible();
      expect(screen.getByRole('link', { name: 'Return to case' })).toHaveAttribute(
        'href',
        '/cases/123e4567-e89b-12d3-a456-426614174000'
      );
      expect(screen.getByRole('button', { name: 'Upload ERP batch' })).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Add Product' })).toBeNull();
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });

  it('shows a compact, deduplicated ERP sync result with its audit detail action', async () => {
    await renderAs(<FoundationData view="import" />, ME('finance'), {
      'GET /api/foundation/import/runs': {
        items: [
          {
            id: 'batch-1',
            process_name: 'Nightly Product Sync',
            file_name: 'products.csv',
            categories: ['Product', 'Item'],
            template_name: null,
            status: 'Succeeded',
            rows_total: 1,
            created: 1,
            updated: 0,
            unchanged: 0,
            errors: [],
            error: null,
            uploaded_by: 'finance.user',
            started_at: '2026-12-07T10:00:00Z',
            finished_at: '2026-12-07T10:00:01Z',
          },
        ],
        total: 1,
        offset: 0,
        limit: 30,
      },
    });

    const history = await screen.findByRole('region', { name: 'Table results' });
    const batchName = await within(history).findByText('Nightly Product Sync', { exact: true });
    const batchCell = batchName.closest('td');
    expect(batchCell).not.toBeNull();
    const row = batchCell!.closest('tr');
    expect(row).not.toBeNull();
    expect(within(row!).getByRole('cell', { name: /products\.csv/ })).toBeVisible();
    expect(within(row!).getAllByText('Product', { exact: true })).toHaveLength(1);
    expect(within(row!).getByText('Succeeded', { exact: true })).toBeVisible();
    expect(within(row!).getByText(/1 created · 0 updated · 0 unchanged/)).toBeVisible();
    expect(within(row!).getByText('Uploaded by finance.user')).toBeVisible();
    expect(
      within(row!).getByRole('button', { name: 'Open ERP sync batch Nightly Product Sync' })
    ).toBeEnabled();
  });

  it('preserves Store lookup context while directing updates to the upload batch', async () => {
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(null, '', '/foundation?tab=stores&code=S-9');
    try {
      await renderAs(<FoundationData />, ME('finance'), {
        'GET /api/foundation': {
          items: [
            {
              id: 'store-9',
              category: 'Store',
              code: 'S-9',
              name: 'North',
              active: true,
              attributes: { source: 'ERP', online_store: false },
            },
          ],
          total: 1,
          category_counts: { Store: 1 },
        },
        'GET /api/foundation/import/runs': noRuns,
      });

      expect(await screen.findByText('S-9')).toBeInTheDocument();
      expect(screen.getByRole('textbox', { name: 'Search Stores' })).toHaveValue('S-9');
      expect(screen.getByRole('link', { name: 'Upload ERP batch' })).toHaveAttribute(
        'href',
        '/foundation?view=upload&foundation_tab=stores&code=S-9'
      );
      expect(screen.queryByRole('checkbox')).toBeNull();
      expect(screen.queryByRole('button', { name: /Set online|Configure roster/ })).toBeNull();
      expect(calls('put', '/api/foundation/store-9/online-store')).toHaveLength(0);
      expect(calls('put', '/api/foundation/store-9/sales-audit-imports')).toHaveLength(0);
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });

  it.each([
    { label: 'Finance', role: 'finance' },
    { label: 'IT Admin', role: 'it' },
  ] as const)('lets $label preview and apply a Product ERP batch', async ({ role }) => {
    const csvText =
      'category,code,name,active,attr_effective_from\r\nProduct,SKU-NEW,New product,true,2026-12-01\r\n';
    const view = await renderAs(<FoundationData view="import" />, ME(role), {
      'GET /api/foundation/import/runs': noRuns,
      'POST /api/foundation/import/preview': {
        valid: true,
        run_id: '11111111-1111-4111-8111-111111111111',
        preview_token: 'a'.repeat(64),
        errors: [],
        rows: [
          {
            category: 'Product',
            code: 'SKU-NEW',
            name: 'New product',
            active: true,
            attributes: { effective_from: '2026-12-01' },
            action: 'Create',
          },
        ],
        counts: { create: 1, update: 0, unchanged: 0 },
      },
      'POST /api/foundation/import': {
        created: 1,
        updated: 0,
        unchanged: 0,
        affected_store_days: 2,
        audit_handoff: {
          enabled: true,
          pipeline: 'jobs',
          settle_jobs_enqueued: 1,
          audit_jobs_enqueued: 1,
        },
      },
    });
    await userEvent.click(await screen.findByRole('tab', { name: /Products/ }));
    const fileInput = view.container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(fileInput).not.toBeNull();
    await userEvent.upload(fileInput!, new File([csvText], 'products.csv', { type: 'text/csv' }));

    expect(await screen.findByText('SKU-NEW')).toBeInTheDocument();
    expect(screen.getByText('{"effective_from":"2026-12-01"}')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply ERP batch' })).toBeEnabled();
    expect(screen.getByRole('textbox', { name: 'Batch name' })).toBeDisabled();
    expect(calls('post', '/api/foundation/import/preview')[0][1]).toMatchObject({
      categories: ['Product', 'Item'],
      csv_text: csvText,
    });

    await userEvent.click(screen.getByRole('button', { name: 'Apply ERP batch' }));
    await waitFor(() => expect(calls('post', '/api/foundation/import')).toHaveLength(1));
    expect(calls('post', '/api/foundation/import')[0][1]).toMatchObject({
      categories: ['Product', 'Item'],
      csv_text: csvText,
    });
    expect(
      screen.getByText(
        /Sync batch applied: 1 created.*1 open-day settles and 1 closed-day audits queued\. Closed-day totals still need Finance re-totaling/
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Batch name' })).toBeEnabled();
  });

  it('does not leave an earlier batch applicable when the next preview fails', async () => {
    const view = await renderAs(<FoundationData view="import" />, ME('finance'), {
      'GET /api/foundation/import/runs': noRuns,
      'POST /api/foundation/import/preview': (config) => {
        const csv = (config?.data as { csv_text: string }).csv_text;
        if (csv.includes('GOOD-PRODUCT')) {
          return {
            valid: true,
            run_id: '33333333-3333-4333-8333-333333333333',
            preview_token: 'c'.repeat(64),
            errors: [],
            rows: [
              {
                category: 'Product',
                code: 'GOOD-PRODUCT',
                name: 'Valid product',
                active: true,
                action: 'Create',
              },
            ],
            counts: { create: 1, update: 0, unchanged: 0 },
          };
        }
        throw apiFailure('The replacement file could not be previewed.');
      },
    });
    await userEvent.click(await screen.findByRole('tab', { name: /Products/ }));
    const fileInput = view.container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(fileInput).not.toBeNull();

    await userEvent.upload(
      fileInput!,
      new File(
        ['category,code,name,active\r\nProduct,GOOD-PRODUCT,Valid product,true\r\n'],
        'valid-products.csv',
        { type: 'text/csv' }
      )
    );
    expect(await screen.findByText('GOOD-PRODUCT')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply ERP batch' })).toBeEnabled();

    await userEvent.upload(
      fileInput!,
      new File(['not a valid preview'], 'replacement.csv', { type: 'text/csv' })
    );

    expect(await screen.findByText(/The replacement file could not be previewed/)).toBeVisible();
    expect(screen.queryByText('GOOD-PRODUCT')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apply ERP batch' })).not.toBeInTheDocument();
    expect(calls('post', '/api/foundation/import')).toHaveLength(0);
  });

  it('sends Tender changes through the same reviewed Foundation sync batch', async () => {
    const csvText =
      'category,code,name,active,attributes_json\r\nTender,Card,Payment card,true,"{""tender_group"":""Card"",""requires_reference"":true}"\r\n';
    const view = await renderAs(<FoundationData view="import" />, ME('finance'), {
      'GET /api/foundation/import/runs': noRuns,
      'POST /api/foundation/import/preview': {
        valid: true,
        run_id: '22222222-2222-4222-8222-222222222222',
        preview_token: 'b'.repeat(64),
        errors: [],
        rows: [
          {
            category: 'Tender',
            code: 'Card',
            name: 'Payment card',
            active: true,
            attributes: { tender_group: 'Card', requires_reference: true },
            action: 'Update',
          },
        ],
        counts: { create: 0, update: 1, unchanged: 0 },
      },
      'POST /api/foundation/import': { created: 0, updated: 1, unchanged: 0 },
    });
    await userEvent.click(await screen.findByRole('tab', { name: /Tenders/ }));
    const fileInput = view.container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(fileInput).not.toBeNull();
    await userEvent.upload(fileInput!, new File([csvText], 'tenders.csv', { type: 'text/csv' }));

    expect(await screen.findByText('Payment card')).toBeInTheDocument();
    expect(screen.getByText('Update')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Apply ERP batch' }));
    await waitFor(() => expect(calls('post', '/api/foundation/import')).toHaveLength(1));
    expect(calls('post', '/api/foundation/import/preview')[0][1]).toMatchObject({
      categories: ['Tender'],
      csv_text: csvText,
    });
    expect(calls('post', '/api/foundation/import')[0][1]).toMatchObject({
      categories: ['Tender'],
      csv_text: csvText,
    });
  });

  it('keeps the parent Foundation import tab selected when choosing a data type', async () => {
    const originalPath = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(null, '', '/imports?tab=foundation');
    try {
      await renderAs(<FoundationData view="import" />, ME('finance'), {
        'GET /api/foundation/import/runs': noRuns,
      });
      await userEvent.click(await screen.findByRole('tab', { name: /Stores/ }));
      expect(new URLSearchParams(window.location.search).get('tab')).toBe('foundation');
      expect(new URLSearchParams(window.location.search).get('foundation_tab')).toBe('stores');
      expect(
        screen.getByRole('heading', { name: 'Upload ERP batch · Stores' })
      ).toBeInTheDocument();
    } finally {
      window.history.replaceState(null, '', originalPath || '/');
    }
  });
});
