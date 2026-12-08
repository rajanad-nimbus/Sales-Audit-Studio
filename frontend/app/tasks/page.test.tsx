import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import TasksPage from '@/app/tasks/page';
import { ME, renderAs } from '@/test/utils';

const screens = [
  { key: 'store-days', path: '/store-days', label: 'Store Days', group: 'Workspace', allowed: true, roles: [] },
  { key: 'audit-errors', path: '/audit-errors', label: 'Audit Errors', group: 'Workspace', allowed: true, roles: [] },
  { key: 'cash-office', path: '/cash-office', label: 'Cash Office', group: 'Workspace', allowed: true, roles: [] },
];

it('opens matching workflow steps while searching', async () => {
  await renderAs(<TasksPage />, ME('finance', 'auditor', { screens }));

  await userEvent.type(
    screen.getByRole('searchbox', { name: 'Search guided tasks' }),
    'Review store-day totals and balances'
  );

  expect(await screen.findByText('Audit a store day')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Review store-day totals and balances' })).toHaveAttribute(
    'href',
    '/store-days'
  );
});

it('hides workflows when the role cannot open every screen in the sequence', async () => {
  await renderAs(
    <TasksPage />,
    ME('viewer', 'auditor', { screens: screens.filter((item) => item.path !== '/cash-office') })
  );

  await userEvent.type(screen.getByRole('searchbox', { name: 'Search guided tasks' }), 'Audit a store day');

  expect(await screen.findByText('No matching tasks')).toBeInTheDocument();
  expect(screen.queryByText('Audit a store day')).not.toBeInTheDocument();
});
