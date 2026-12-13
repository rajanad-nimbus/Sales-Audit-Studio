import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { AdminConfig } from './AdminConfig';
import { ME, calls, renderAs } from '@/test/utils';

const config = (hidden: string[] = []) => ({
  screens: [
    {
      key: 'cases',
      path: '/cases',
      label: 'Cases',
      group: 'Workspace',
      hidden: hidden.includes('cases'),
      protected: false,
    },
    {
      key: 'transactions',
      path: '/transactions',
      label: 'Transactions',
      group: 'Store Day Audit',
      hidden: hidden.includes('transactions'),
      protected: false,
    },
    {
      key: 'settings-admin',
      path: '/settings/admin',
      label: 'Admin',
      group: 'Configuration',
      hidden: false,
      protected: true,
    },
  ],
  modules: [
    {
      key: 'workspace',
      label: 'Workspace',
      description: 'Guided tasks, Action Center and Cases.',
      screens: ['cases'],
    },
  ],
});

describe('Admin page visibility', () => {
  it('keeps protected settings available and marks a module change as unsaved', async () => {
    await renderAs(<AdminConfig />, ME('admin'), {
      'GET /api/admin/config': config(),
    });

    expect(await screen.findByText('Pages available')).toBeVisible();
    const adminSwitch = screen.getByRole('switch', { name: 'Admin' });
    expect(adminSwitch).toBeDisabled();
    expect(screen.getByText('Always on')).toBeVisible();
    expect(screen.getByText('1 page', { exact: true })).toBeVisible();

    await userEvent.click(screen.getByRole('switch', { name: 'Workspace module' }));
    expect(screen.getByRole('switch', { name: 'Workspace module' })).toHaveAttribute(
      'aria-checked',
      'false'
    );
    expect(screen.getByRole('region', { name: 'Unsaved changes' })).toHaveTextContent(
      '1 unsaved change'
    );
    expect(screen.getByText('Unsaved')).toBeVisible();
  });

  it('requires a reason before saving visibility changes and applies the saved state', async () => {
    const updated = config(['cases']);
    await renderAs(<AdminConfig />, ME('admin'), {
      'GET /api/admin/config': config(),
      'PUT /api/admin/config/screens': updated,
    });
    await screen.findByText('Pages available');
    await userEvent.click(screen.getByRole('switch', { name: 'Workspace module' }));

    const saveBar = screen.getByRole('region', { name: 'Unsaved changes' });
    const save = within(saveBar).getByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();
    expect(calls('put', '/api/admin/config/screens')).toHaveLength(0);

    await userEvent.type(
      within(saveBar).getByRole('textbox', { name: 'Reason for change' }),
      'Reduce navigation for the pilot team'
    );
    expect(save).toBeEnabled();
    await userEvent.click(save);

    await waitFor(() => expect(calls('put', '/api/admin/config/screens')).toHaveLength(1));
    expect(calls('put', '/api/admin/config/screens')[0][1]).toEqual({
      hidden: ['cases'],
      reason: 'Reduce navigation for the pilot team',
    });
    expect(await screen.findByText('Admin changes saved.')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();
  });

  it('shows the access error when the admin configuration is not available to the role', async () => {
    const failure = Object.assign(new Error('forbidden'), {
      response: { status: 403, data: { detail: 'Requires role: ' } },
    });
    await renderAs(<AdminConfig />, ME('it'), {
      'GET /api/admin/config': failure,
    });

    expect(await screen.findByText('Unable to load Admin settings.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument();
  });
});
