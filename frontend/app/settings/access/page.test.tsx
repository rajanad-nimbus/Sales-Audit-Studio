import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import AccessPage from '@/app/settings/access/page';
import { ME, renderAs } from '@/test/utils';

describe('AccessPage', () => {
  it('shows only supported roles and explains global Sales Auditor store access', async () => {
    await renderAs(<AccessPage />, ME('admin'), {
      'GET /api/access/matrix': {
        roles: [
          { key: 'admin', label: 'Administrator' },
          { key: 'finance', label: 'Finance' },
          { key: 'it', label: 'IT Admin' },
          { key: 'analyst', label: 'Sales Auditor' },
          { key: 'viewer', label: 'Viewer' },
        ],
        screens: [
          {
            key: 'store-days',
            path: '/store-days',
            label: 'Store Days & Totals',
            group: 'Store Day Audit',
            roles: ['admin', 'analyst'],
          },
        ],
        you: 'admin',
      },
      'GET /api/access/role-assignments': {
        roles: [],
        items: [],
        pagination: { page: 1, page_size: 25, total: 0, pages: 1 },
      },
    });
    expect(await screen.findByText(/Sales Auditors have access to all stores/)).toBeInTheDocument();
    expect(
      screen.getByText(/Assignable business roles are Finance, IT Admin, and Sales Auditor/)
    ).toBeInTheDocument();
    expect(screen.getByText(/Administrator access comes from Ontology Studio/)).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Sales Auditor' })).toBeInTheDocument();
    expect(
      screen.queryByRole('columnheader', {
        name: /Sales Audit Manager|Internal Auditor|Internal Audit/,
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('columnheader', { name: /Store Manager|Store Staff/ })
    ).not.toBeInTheDocument();
  });
});
