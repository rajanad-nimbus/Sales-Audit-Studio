import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import Page from '@/app/settings/exchange/page';
import { downloadBlob } from '@/lib/csv';
import { apiFailure, calls, renderAs } from '@/test/utils';

vi.mock('@/lib/csv', () => ({ downloadBlob: vi.fn() }));

const screens = (paths: string[]) =>
  paths.map((path) => ({
    key: path,
    path,
    label: path,
    group: 'Configuration',
    allowed: true,
    roles: [],
  }));

const exchangeFlows = [
  {
    title: 'Source settings',
    exportUrl: '/api/ingest/sources/package',
    previewUrl: '/api/ingest/sources/package/preview',
    applyUrl: '/api/ingest/sources/package/apply',
    filePrefix: 'source-settings',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
  {
    title: 'Source feed profiles',
    exportUrl: '/api/ingest/profiles/package',
    previewUrl: '/api/ingest/profiles/package/preview',
    applyUrl: '/api/ingest/profiles/package/apply',
    filePrefix: 'source-feed-profiles',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
  {
    title: 'Reconciliation policy',
    exportUrl: '/api/reconciliation/policy/package',
    previewUrl: '/api/reconciliation/policy/package/preview',
    applyUrl: '/api/reconciliation/policy/package/apply',
    filePrefix: 'reconciliation-policy',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
  {
    title: 'System options',
    exportUrl: '/api/system-options/package',
    previewUrl: '/api/system-options/package/preview',
    applyUrl: '/api/system-options/package/apply',
    filePrefix: 'system-options',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
  {
    title: 'Voucher policy',
    exportUrl: '/api/vouchers/policy-package',
    previewUrl: '/api/vouchers/policy-package/preview',
    applyUrl: '/api/vouchers/policy-package/apply',
    filePrefix: 'voucher-policy',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
  {
    title: 'Total definitions',
    exportUrl: '/api/total-definitions/package',
    previewUrl: '/api/total-definitions/package/preview',
    applyUrl: '/api/total-definitions/package/apply',
    filePrefix: 'audit-total-definitions',
    bodyShape: 'spread',
    reasonRequired: false,
  },
  {
    title: 'Store-day audit rules',
    exportUrl: '/api/audit-rules/package',
    previewUrl: '/api/audit-rules/package/preview',
    applyUrl: '/api/audit-rules/package/apply',
    filePrefix: 'audit-rules',
    bodyShape: 'wrapped',
    reasonRequired: false,
  },
  {
    title: 'Transaction audit rules',
    exportUrl: '/api/transaction-audit-rules/package',
    previewUrl: '/api/transaction-audit-rules/import/preview',
    applyUrl: '/api/transaction-audit-rules/import/apply',
    filePrefix: 'transaction-audit-rules',
    bodyShape: 'spread',
    reasonRequired: false,
  },
  {
    title: 'Sales Audit error definitions',
    exportUrl: '/api/audit-errors/definitions/package',
    previewUrl: '/api/audit-errors/definitions/package/preview',
    applyUrl: '/api/audit-errors/definitions/package/apply',
    filePrefix: 'sales-audit-error-definitions',
    bodyShape: 'spread',
    reasonRequired: true,
  },
  {
    title: 'Variance tolerance rules',
    exportUrl: '/api/variance-tolerances/package',
    previewUrl: '/api/variance-tolerances/package/preview',
    applyUrl: '/api/variance-tolerances/package/apply',
    filePrefix: 'variance-tolerances',
    bodyShape: 'wrapped',
    reasonRequired: true,
  },
] as const;

describe('Data Exchange workspace', () => {
  it.each(exchangeFlows)(
    'downloads, previews, and applies the $title package using its contract',
    async ({ title, exportUrl, previewUrl, applyUrl, filePrefix, bodyShape, reasonRequired }) => {
      Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
        configurable: true,
        value: () => {},
      });
      vi.mocked(downloadBlob).mockClear();
      const bundle = { format: 'test.package', version: 1, entries: [{ code: 'TEST' }] };
      const previewToken = `preview-${filePrefix}`;
      await renderAs(
        <Page />,
        {
          user: 'admin',
          role: 'admin',
          screens: screens(['/settings/exchange']),
        },
        {
          'GET /api/me/preferences': {},
          [`GET ${exportUrl}`]: bundle,
          [`POST ${previewUrl}`]: (config) => {
            expect(config?.data).toEqual(bodyShape === 'wrapped' ? { package: bundle } : bundle);
            return {
              valid: true,
              preview_token: previewToken,
              changed: true,
              counts: { create: 1 },
              rows: [],
              errors: [],
            };
          },
          [`POST ${applyUrl}`]: (config) => {
            expect(config?.data).toEqual({
              ...(bodyShape === 'wrapped' ? { package: bundle } : bundle),
              preview_token: previewToken,
              ...(reasonRequired ? { reason: 'Promote the reviewed package' } : {}),
            });
            return { applied: 1 };
          },
        }
      );

      const card = within(screen.getByRole('heading', { name: title }).closest('section')!);
      fireEvent.click(card.getByRole('button', { name: 'Download package' }));
      await waitFor(() => expect(calls('get', exportUrl)).toHaveLength(1));
      expect(vi.mocked(downloadBlob).mock.calls[0][0]).toMatch(
        new RegExp(`^${filePrefix}-\\d{4}-\\d{2}-\\d{2}\\.json$`)
      );

      fireEvent.click(card.getByRole('button', { name: 'Import package' }));
      const file = new File([JSON.stringify(bundle)], `${filePrefix}.json`, {
        type: 'application/json',
      });
      fireEvent.change(screen.getByLabelText('Package file'), { target: { files: [file] } });
      fireEvent.click(screen.getByRole('button', { name: 'Validate and preview' }));
      expect(await screen.findByText('Valid preview')).toBeInTheDocument();

      const apply = screen.getByRole('button', { name: 'Apply reviewed package' });
      if (reasonRequired) {
        expect(apply).toBeDisabled();
        fireEvent.change(screen.getByLabelText('Reason for applying this package'), {
          target: { value: 'Promote the reviewed package' },
        });
      }
      expect(apply).toBeEnabled();
      fireEvent.click(apply);
      await waitFor(() => expect(calls('post', applyUrl)).toHaveLength(1));
      expect(calls('post', previewUrl)).toHaveLength(1);
    }
  );

  it('invalidates a JSON package preview when the target changed before apply', async () => {
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: () => {},
    });
    await renderAs(
      <Page />,
      {
        user: 'admin',
        role: 'admin',
        screens: screens(['/settings/exchange']),
      },
      {
        'GET /api/me/preferences': {},
        'POST /api/system-options/package/preview': {
          valid: true,
          preview_token: 'stale-options-preview',
          changed: true,
          counts: { update: 1 },
          rows: [],
          errors: [],
        },
        'POST /api/system-options/package/apply': apiFailure(
          'System options changed after preview. Validate the package again before applying.',
          409
        ),
      }
    );

    const card = within(
      screen.getByRole('heading', { name: 'System options' }).closest('section')!
    );
    fireEvent.click(card.getByRole('button', { name: 'Import package' }));
    const file = new File(
      [JSON.stringify({ format: 'zetsa.system-options', version: 1, options: {} })],
      'system-options.json',
      { type: 'application/json' }
    );
    const fileInput = screen.getByLabelText('Package file') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Validate and preview' }));
    expect(await screen.findByText('Valid preview')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Reason for applying this package'), {
      target: { value: 'Promote approved system options' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply reviewed package' }));

    expect(await screen.findByText(/System options changed after preview/)).toBeInTheDocument();
    expect(screen.queryByText('Valid preview')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Apply reviewed package' })
    ).not.toBeInTheDocument();
    expect(fileInput).toHaveValue('');
    expect(calls('post', '/api/system-options/package/apply')).toHaveLength(1);
  });

  it('lists every supported versioned configuration package for administrators', async () => {
    await renderAs(
      <Page />,
      {
        user: 'admin',
        role: 'admin',
        screens: screens(['/settings/exchange']),
      },
      { 'GET /api/me/preferences': {} }
    );

    expect(screen.getByText('10 available packages')).toBeInTheDocument();
    for (const title of [
      'Source settings',
      'Source feed profiles',
      'Reconciliation policy',
      'System options',
      'Voucher policy',
      'Total definitions',
      'Store-day audit rules',
      'Transaction audit rules',
      'Sales Audit error definitions',
      'Variance tolerance rules',
    ]) {
      expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
    }
    expect(screen.queryByRole('heading', { name: 'GL cross-references' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Store assignments' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Tender types' })).not.toBeInTheDocument();
  });

  it('shows a settings-readable package even when the role can only export it', async () => {
    await renderAs(
      <Page />,
      {
        user: 'sales-auditor',
        role: 'analyst',
        screens: screens(['/settings/exchange', '/settings/controls']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(screen.getByRole('heading', { name: 'Store-day audit rules' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Download package' })).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Import package' })).not.toBeInTheDocument();
  });

  it('does not offer general-ledger mapping maintenance in the Sales Audit exchange', async () => {
    const sourceCard = () =>
      within(screen.getByRole('heading', { name: 'Source settings' }).closest('section')!);

    const financeView = await renderAs(
      <Page />,
      {
        user: 'finance',
        role: 'finance',
        screens: screens(['/settings/exchange', '/imports']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(sourceCard().getByRole('button', { name: 'Download package' })).toBeInTheDocument();
    expect(sourceCard().queryByRole('button', { name: 'Import package' })).not.toBeInTheDocument();
    financeView.unmount();

    await renderAs(
      <Page />,
      {
        user: 'it',
        role: 'it',
        screens: screens(['/settings/exchange', '/imports']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(sourceCard().getByRole('button', { name: 'Import package' })).toBeInTheDocument();
  });

  it('does not expose retired store-scope assignment workflows', async () => {
    await renderAs(
      <Page />,
      {
        user: 'admin',
        role: 'admin',
        screens: screens(['/settings/access', '/settings/exchange']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(screen.queryByRole('heading', { name: 'Store assignments' })).not.toBeInTheDocument();
  });

  it('requires Finance rationale and a valid preview before applying a JSON package', async () => {
    await renderAs(
      <Page />,
      {
        user: 'finance',
        role: 'finance',
        screens: screens(['/settings/exchange', '/settings/controls']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(screen.queryByRole('heading', { name: /general ledger|GL cross-reference/i })).toBeNull();
    expect(calls('get', '/api/gl/cross-references/package')).toHaveLength(0);
  });

  it('links to transaction pipelines only when the signed-in role can open those screens', async () => {
    await renderAs(
      <Page />,
      {
        user: 'auditor',
        role: 'it',
        screens: screens(['/settings/exchange', '/imports', '/exports']),
      },
      { 'GET /api/me/preferences': {} }
    );

    expect(screen.getByRole('heading', { name: 'Transaction data imports' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Audited data exports' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open imports' })).toHaveAttribute('href', '/imports');
    expect(screen.getByRole('link', { name: 'Open exports' })).toHaveAttribute('href', '/exports');
  });

  it('does not expose transaction pipelines without their screen grants', async () => {
    await renderAs(
      <Page />,
      {
        user: 'analyst',
        role: 'analyst',
        screens: screens(['/settings/exchange']),
      },
      { 'GET /api/me/preferences': {} }
    );

    expect(screen.queryByRole('heading', { name: 'Transaction data imports' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Audited data exports' })).toBeNull();
  });

  it('shows all-store transaction pipelines to Sales Auditors', async () => {
    await renderAs(
      <Page />,
      {
        user: 'auditor',
        role: 'analyst',
        screens: screens(['/settings/exchange', '/imports', '/exports']),
      },
      { 'GET /api/me/preferences': {} }
    );
    expect(screen.getByRole('heading', { name: 'Transaction data imports' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Audited data exports' })).toBeInTheDocument();
  });
});
