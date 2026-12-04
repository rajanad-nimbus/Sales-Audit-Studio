import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { FoundationData } from '@/components/FoundationData';
import { ME, calls, renderAs } from '@/test/utils';

describe('Foundation online Store Day configuration', () => {
  it('displays ERP-synced Store attributes as read-only', async () => {
    await renderAs(<FoundationData />, ME('it'), {
      'GET /api/foundation': {
        items: [
          {
            id: 'shopify-store',
            category: 'Store',
            code: 'SHOP',
            name: 'Shop',
            active: true,
            attributes: { source: 'ERP', online_store: false },
            updated_at: '2026-12-01T00:00:00Z',
          },
        ],
        total: 1,
        category_counts: { Store: 1 },
      },
      'GET /api/foundation/import/runs': { items: [], total: 0, offset: 0, limit: 30 },
      'GET /api/foundation/resa-manage-data/templates': { items: [] },
    });

    expect(await screen.findByText('Physical')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Set online' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Upload ERP batch' })).toHaveAttribute(
      'href',
      '/foundation?view=upload&foundation_tab=stores'
    );
    expect(calls('put', '/api/foundation/shopify-store/online-store')).toHaveLength(0);
  });
});
