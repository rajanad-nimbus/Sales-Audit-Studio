import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/lib/api';
import { Sidebar } from './Sidebar';

vi.mock('@/lib/sync', () => ({ useLive: (refresh: () => void) => refresh() }));
vi.mock('./UserMenu', () => {
  const me = {
    name: 'UI Audit',
    role_label: 'Finance',
    screens: [
      {
        key: 'actions',
        path: '/actions',
        label: 'Action Center',
        group: 'Workspace',
        allowed: true,
        roles: [],
      },
      {
        key: 'cases',
        path: '/cases',
        label: 'Cases',
        group: 'Workspace',
        allowed: true,
        roles: [],
      },
    ],
  };
  return { useMe: () => ({ me }) };
});

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue({ data: { needs_decision: 0 } } as never);
});

it('labels the Action Center count as decisions needed', async () => {
  vi.mocked(api.get).mockResolvedValue({ data: { needs_decision: 161 } } as never);
  render(<Sidebar />);

  const actionCenter = await screen.findByRole('link', { name: /161 decisions needed/ });
  expect(actionCenter).toHaveAttribute('href', '/actions');
  expect(screen.queryByText('161 waiting')).not.toBeInTheDocument();
});

it('keeps signed-in identity in the top bar instead of repeating it in the sidebar footer', () => {
  render(<Sidebar />);

  expect(document.querySelector('.sidebar-footer')).toHaveTextContent('© Nimbus Consulting');
  expect(document.querySelector('.sidebar-footer')).not.toHaveTextContent('UI Audit');
  expect(document.querySelector('.sidebar-footer')).not.toHaveTextContent('Finance');
});

it('clears a menu search before Escape dismisses the mobile menu and restores focus', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  render(
    <>
      <button aria-label="Toggle menu" />
      <Sidebar />
    </>
  );
  act(() => {
    window.dispatchEvent(new Event('nimbus:toggle-nav'));
  });
  const search = screen.getByRole('textbox', { name: 'Quick search menus' });
  expect(search).toHaveFocus();
  fireEvent.change(search, { target: { value: 'missing' } });
  expect(screen.getByRole('status')).toHaveTextContent('No pages match');
  expect(screen.queryByRole('link', { name: 'Cases' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Clear menu search' }));
  expect(search).toHaveFocus();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: 'missing' } });
  fireEvent.keyDown(search, { key: 'Escape' });
  expect(search).toHaveValue('');
  expect(document.querySelector('.sidebar')).toHaveClass('open');
  fireEvent.keyDown(search, { key: 'Escape' });
  expect(document.querySelector('.sidebar')).not.toHaveClass('open');
  expect(screen.getByRole('button', { name: 'Toggle menu' })).toHaveFocus();
});
