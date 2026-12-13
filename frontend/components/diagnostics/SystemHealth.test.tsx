import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { SystemHealth } from '@/components/diagnostics/SystemHealth';
import { apiFailure, calls, ME, mockApi, renderAs, tileValue } from '@/test/utils';

const check = (name: string, status: string, detail: string) => ({
  name,
  status,
  detail,
  value: null,
});
const HEALTH = {
  status: 'critical',
  checked_at: '2026-10-10T12:00:00Z',
  checks: [
    check('Database', 'ok', 'Answered a query in 3 ms'),
    check('Daily batch', 'critical', 'The most recent batch run failed'),
    check('Data feeds', 'warning', 'No recent data from Bank'),
    check('Failed exports', 'ok', 'No export has failed'),
  ],
};
const allowedScreens = (...paths: string[]) =>
  paths.map((path) => ({ key: path, path, label: path, group: 'test', allowed: true, roles: [] }));

describe('SystemHealth', () => {
  it('lists the worst checks first, each with what was found', async () => {
    mockApi({ 'GET /api/diagnostics/health': HEALTH });
    render(<SystemHealth />);

    expect(await screen.findByText('The most recent batch run failed')).toBeInTheDocument();
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows.map((r) => within(r).getAllByRole('cell')[0].textContent)).toEqual([
      'Daily batch',
      'Data feeds',
      'Database',
      'Failed exports',
    ]);
    expect(within(rows[0]).getByText('Critical')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Warning')).toBeInTheDocument();
    expect(within(rows[2]).getByText('OK')).toBeInTheDocument();
  });

  it('counts passing, warning and critical checks and says how many need attention', async () => {
    mockApi({ 'GET /api/diagnostics/health': HEALTH });
    render(<SystemHealth />);
    await screen.findByText('The most recent batch run failed');

    expect(tileValue('Passing')).toHaveTextContent('2');
    expect(tileValue('Warnings')).toHaveTextContent('1');
    expect(tileValue('Critical')).toHaveTextContent('1');
    expect(screen.getByText(/2 of 4 checks need attention/)).toBeInTheDocument();
  });

  it('says so when everything passes', async () => {
    mockApi({
      'GET /api/diagnostics/health': {
        ...HEALTH,
        status: 'ok',
        checks: HEALTH.checks.filter((c) => c.status === 'ok'),
      },
    });
    render(<SystemHealth />);
    expect(await screen.findByText(/All 2 checks pass/)).toBeInTheDocument();
  });

  it('runs the checks again on request', async () => {
    mockApi({ 'GET /api/diagnostics/health': HEALTH });
    render(<SystemHealth />);
    await screen.findByText('The most recent batch run failed');
    expect(calls('get', '/api/diagnostics/health')).toHaveLength(1);

    await userEvent.click(screen.getByRole('button', { name: 'Check now' }));
    await screen.findByText('The most recent batch run failed');
    expect(calls('get', '/api/diagnostics/health')).toHaveLength(2);
  });

  it('shows why the checks could not run', async () => {
    mockApi({
      'GET /api/diagnostics/health': apiFailure('Diagnostics cover every store', 403),
    });
    render(<SystemHealth />);
    expect(await screen.findByText('Diagnostics cover every store')).toBeInTheDocument();
  });

  it('explains when missing approved rules stop audit and Store Day re-total actions', async () => {
    await renderAs(
      <SystemHealth />,
      ME('finance', 'finance@example.test', {
        screens: allowedScreens('/settings/integrations'),
      }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [
            check(
              'Approved audit rules',
              'critical',
              'No approved Sales Audit rule release is loaded; audit and Store Day re-total actions are unavailable'
            ),
          ],
        },
      }
    );

    expect(
      await screen.findByText(
        'No approved Sales Audit rule release is loaded; audit and Store Day re-total actions are unavailable'
      )
    ).toBeInTheDocument();
    const approvedRulesRow = screen.getByRole('row', { name: /Approved audit rules/ });
    expect(within(approvedRulesRow).getByText('Critical')).toBeInTheDocument();
    expect(
      within(approvedRulesRow).getByRole('link', { name: 'View policy status' })
    ).toHaveAttribute('href', '/settings/integrations');
  });

  it('sends IT to the approved-policy refresh action when the audit rules are missing', async () => {
    await renderAs(
      <SystemHealth />,
      ME('it', 'it@example.test', {
        screens: allowedScreens('/settings/integrations'),
      }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [
            check(
              'Approved audit rules',
              'critical',
              'No approved Sales Audit rule release is loaded; audit and Store Day re-total actions are unavailable'
            ),
          ],
        },
      }
    );

    const row = await screen.findByRole('row', { name: /Approved audit rules/ });
    expect(within(row).getByRole('link', { name: 'Refresh approved policy' })).toHaveAttribute(
      'href',
      '/settings/integrations'
    );
  });

  it('links an agent reliability finding to agent run history', async () => {
    await renderAs(
      <SystemHealth />,
      ME('finance', 'finance@example.test', { screens: allowedScreens('/agents') }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [
            check(
              'Agent investigations',
              'critical',
              '4 of 5 investigation runs failed in the last 14 days'
            ),
          ],
        },
      }
    );

    const row = await screen.findByRole('row', { name: /Agent investigations/ });
    expect(within(row).getByRole('link', { name: 'Review agent runs' })).toHaveAttribute(
      'href',
      '/agents#observability'
    );
  });

  it('does not suggest a recovery action when the approved rule release is healthy', async () => {
    mockApi({
      'GET /api/diagnostics/health': {
        ...HEALTH,
        status: 'ok',
        checks: [
          check('Approved audit rules', 'ok', 'An approved Sales Audit rule release is in use'),
        ],
      },
    });
    render(<SystemHealth />);

    const row = await screen.findByRole('row', { name: /Approved audit rules/ });
    expect(
      within(row).queryByRole('link', { name: 'View approved rules' })
    ).not.toBeInTheDocument();
  });

  it('links active health warnings to the audit queue that can resolve them', async () => {
    await renderAs(
      <SystemHealth />,
      ME('finance', 'finance@example.test', {
        screens: allowedScreens(
          '/actions',
          '/diagnostics/health',
          '/exports',
          '/settings/controls',
          '/store-days',
          '/transactions'
        ),
      }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [
            check('Daily batch', 'warning', 'The daily batch has never succeeded'),
            check('Data feeds', 'warning', 'No recent data from POS'),
            check('Reconciliation backlog', 'warning', '12 transactions remain unmatched'),
            check('Out-of-date totals', 'warning', '2 store days need re-totaling'),
            check('Cases past their due time', 'warning', '3 open cases are overdue'),
            check('Failed exports', 'warning', '1 export failed'),
            check('Audit job queue', 'warning', '1 job is waiting'),
            check('Database', 'ok', 'Answered a query in 3 ms'),
          ],
        },
      }
    );
    await screen.findByText('1 job is waiting');

    const expected = [
      ['Daily batch', 'Review Store Days', '/store-days'],
      ['Data feeds', 'Review feeds', '/diagnostics/health?tab=feeds'],
      ['Reconciliation backlog', 'Review transactions', '/transactions'],
      ['Out-of-date totals', 'Review Store Days', '/store-days'],
      ['Cases past their due time', 'Review cases', '/actions'],
      ['Failed exports', 'Review exports', '/exports'],
      ['Audit job queue', 'View audit jobs', '/diagnostics/health#audit-jobs'],
    ];
    for (const [checkName, label, href] of expected) {
      const row = screen.getByRole('row', { name: new RegExp(checkName) });
      expect(within(row).getByRole('link', { name: label })).toHaveAttribute('href', href);
    }
    const healthyRow = screen.getByRole('row', { name: /Database/ });
    expect(within(healthyRow).queryByRole('link')).not.toBeInTheDocument();
  });

  it('links IT feed and batch warnings to Imports and hides cases outside the IT role', async () => {
    await renderAs(
      <SystemHealth />,
      ME('it', 'it@example.test', {
        screens: allowedScreens('/imports', '/settings/controls', '/store-days'),
      }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [
            check('Daily batch', 'warning', 'The daily batch has never succeeded'),
            check('Data feeds', 'warning', 'No recent data from POS'),
            check('Cases past their due time', 'warning', '3 open cases are overdue'),
          ],
        },
      }
    );

    const batch = await screen.findByRole('row', { name: /Daily batch/ });
    expect(within(batch).getByRole('link', { name: 'View batch runs' })).toHaveAttribute(
      'href',
      '/imports#runs'
    );
    const feeds = screen.getByRole('row', { name: /Data feeds/ });
    expect(within(feeds).getByRole('link', { name: 'Review imports' })).toHaveAttribute(
      'href',
      '/imports#feeds'
    );
    const overdue = screen.getByRole('row', { name: /Cases past their due time/ });
    expect(within(overdue).queryByRole('link')).not.toBeInTheDocument();
  });

  it('sends overdue case warnings to Cases when Action Center is unavailable', async () => {
    await renderAs(
      <SystemHealth />,
      ME('finance', 'finance@example.test', {
        screens: allowedScreens('/cases', '/diagnostics/health'),
      }),
      {
        'GET /api/diagnostics/health': {
          ...HEALTH,
          checks: [check('Cases past their due time', 'warning', '3 open cases are overdue')],
        },
      }
    );

    const overdue = await screen.findByRole('row', { name: /Cases past their due time/ });
    expect(within(overdue).getByRole('link', { name: 'Review cases' })).toHaveAttribute(
      'href',
      '/cases'
    );
  });
});
