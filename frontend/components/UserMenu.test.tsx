import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { UserMenu } from './UserMenu';
import { ME, renderAs } from '@/test/utils';

it('lets an administrator switch into the Sales Auditor persona for role-based review', async () => {
  const user = userEvent.setup();
  await renderAs(
    <UserMenu />,
    ME('admin', 'admin@example.test', { real_role: 'admin', name: 'Audit Admin' })
  );

  await user.click(screen.getByRole('button', { name: /Audit Admin/ }));

  await user.click(screen.getByRole('button', { name: 'Sales Auditor' }));

  expect(localStorage.getItem('nimbus_impersonate')).toBe('analyst');
  localStorage.removeItem('nimbus_impersonate');
});
