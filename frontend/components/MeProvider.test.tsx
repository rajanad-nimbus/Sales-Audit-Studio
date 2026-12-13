import { describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { AccessGuard, type Screen } from '@/components/MeProvider';
import { ME, renderAs } from '@/test/utils';

describe('AccessGuard', () => {
  it('keeps the role sentence punctuation with the role label when access is denied', async () => {
    const screens: Screen[] = [
      {
        key: 'transactions',
        path: '/',
        label: 'Transactions',
        group: 'Workspace',
        allowed: false,
        roles: ['Sales Auditor', 'Finance'],
      },
      {
        key: 'guided-tasks',
        path: '/user-guide',
        label: 'Guided Tasks',
        group: 'Workspace',
        allowed: true,
        roles: ['Viewer'],
      },
    ];

    await renderAs(
      <AccessGuard>
        <div>Restricted transaction screen</div>
      </AccessGuard>,
      ME('viewer', 'viewer@example.test', { role_label: 'Viewer', screens })
    );

    expect(screen.getByRole('alert')).toHaveTextContent("You don't have access to Transactions");
    expect(screen.getByText(/You are signed in as/).textContent).toBe(
      'You are signed in as Viewer. This screen is for: Sales Auditor, Finance.'
    );
    expect(screen.getByRole('link', { name: 'Go to Guided Tasks' })).toHaveAttribute(
      'href',
      '/user-guide'
    );
    expect(screen.queryByText('Restricted transaction screen')).not.toBeInTheDocument();
  });
});
