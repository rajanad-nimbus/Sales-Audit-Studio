import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { NotificationBell } from './Notifications';
import { calls, ME, renderAs } from '@/test/utils';

const screenGrant = (allowed: boolean) => ({
  key: 'audit',
  path: '/audit',
  label: 'Audit Trail',
  group: 'Investigate & Correct',
  allowed,
  roles: ['Finance', 'IT Admin'],
});

describe('NotificationBell access', () => {
  it('does not request global audit events or show an empty bell without Audit Trail access', async () => {
    await renderAs(
      <NotificationBell />,
      ME('analyst', 'auditor@example.test', { screens: [screenGrant(false)] }),
      { 'GET /api/me/preferences': {} }
    );

    await waitFor(() => expect(calls('get', '/api/me')).toHaveLength(1));
    expect(calls('get', '/api/audit?limit=100')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /notifications/i })).not.toBeInTheDocument();
  });

  it('continues loading notifications for roles with Audit Trail access', async () => {
    await renderAs(
      <NotificationBell />,
      ME('finance', 'finance@example.test', { screens: [screenGrant(true)] }),
      { 'GET /api/me/preferences': {}, 'GET /api/audit?limit=100': [] }
    );

    await waitFor(() => expect(calls('get', '/api/audit?limit=100')).toHaveLength(1));
    expect(screen.getByRole('button', { name: /notifications/i })).toBeInTheDocument();
  });
});
