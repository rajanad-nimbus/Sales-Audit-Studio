import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { OverShortReport } from '@/components/OverShortReport';
import { apiFailure, calls, mockApi, tileValue } from '@/test/utils';

const REPORT = {
  truncated: false,
  rows: [
    {
      store_id: 'S2',
      currency: 'USD',
      declarations: 1,
      out_of_balance: 1,
      short: '0',
      over: '10.00',
      net_short: '-10.00',
    },
    {
      store_id: 'S1',
      currency: 'USD',
      declarations: 3,
      out_of_balance: 2,
      short: '5.00',
      over: '3.00',
      net_short: '2.00',
    },
  ],
  totals: {
    declarations: 4,
    by_currency: [{ currency: 'USD', declarations: 4, short: '5.00', over: '13.00' }],
  },
};

describe('OverShortReport', () => {
  it('uses the empty state instead of repeating zero declarations in a metric card', async () => {
    mockApi({
      'GET /api/cash-controls/over-short': {
        ...REPORT,
        rows: [],
        totals: { declarations: 0, by_currency: [] },
      },
    });
    const { container } = render(<OverShortReport />);

    expect(await screen.findByText('No cash declarations in this range')).toBeInTheDocument();
    // POS-declared cash lives on the Store Day, so an empty report points there.
    expect(screen.getByRole('link', { name: 'Store Days & Totals' })).toHaveAttribute(
      'href',
      '/store-days'
    );
    expect(container.querySelector('.cc-kpis')).not.toBeInTheDocument();
    expect(screen.queryByText('0 visible rows')).not.toBeInTheDocument();
  });

  it('shows short and over as separate totals and per store', async () => {
    mockApi({ 'GET /api/cash-controls/over-short': REPORT });
    render(<OverShortReport />);

    expect(await screen.findByText('S2')).toBeInTheDocument();
    expect(tileValue('Short · USD')).toHaveTextContent('$5.00');
    expect(tileValue('Over · USD')).toHaveTextContent('$13.00');
    expect(
      screen.getByText(
        /Cash declarations only · totals grouped by currency · mixed-currency days excluded/
      )
    ).toBeInTheDocument();
    expect(tileValue('Declarations')).toHaveTextContent('4');
    expect(calls('get', '/api/cash-controls/over-short')[0][1]).toEqual({
      params: { group_by: 'store', start: undefined, end: undefined },
    });
  });

  it('keeps currency totals separate and does not compare a mixed-currency day', async () => {
    mockApi({
      'GET /api/cash-controls/over-short': {
        ...REPORT,
        rows: [
          { ...REPORT.rows[1], currency: 'USD' },
          { ...REPORT.rows[1], currency: 'EUR', short: '2.00', over: '0', net_short: '2.00' },
          { ...REPORT.rows[1], currency: null, short: null, over: null, net_short: null },
        ],
        totals: {
          declarations: 5,
          by_currency: [
            { currency: null, declarations: 1, short: null, over: null },
            { currency: 'EUR', declarations: 1, short: '2.00', over: '0' },
            { currency: 'USD', declarations: 3, short: '5.00', over: '3.00' },
          ],
        },
      },
    });
    const { container } = render(<OverShortReport />);

    expect(await screen.findByText('Short · EUR')).toBeInTheDocument();
    expect(tileValue('Short · EUR')).toHaveTextContent('€2.00');
    expect(tileValue('Short · USD')).toHaveTextContent('$5.00');
    expect(screen.getByText('Mixed currency')).toBeInTheDocument();
    expect(screen.getAllByText('Not comparable').length).toBeGreaterThan(0);
    expect(container.querySelector('.over-short-kpis')).toBeInTheDocument();
  });

  it('regroups and applies a date range', async () => {
    mockApi({
      'GET /api/cash-controls/over-short': (config) => ({
        ...REPORT,
        rows: [
          config?.params?.group_by === 'register'
            ? { ...REPORT.rows[1], store_id: 'S1', register_id: 'R1' }
            : REPORT.rows[0],
        ],
      }),
    });
    render(<OverShortReport />);
    await screen.findByText('S2');

    await userEvent.click(screen.getByRole('button', { name: 'By register' }));
    expect(await screen.findByText('S1 · R1')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('From'), '2026-10-01');
    await waitFor(() =>
      expect(calls('get', '/api/cash-controls/over-short').at(-1)?.[1]).toEqual({
        params: { group_by: 'register', start: '2026-10-01', end: undefined },
      })
    );
  });

  it('keeps the latest grouping when an earlier report request finishes late', async () => {
    let finishInitial!: (value: unknown) => void;
    let requests = 0;
    mockApi({
      'GET /api/cash-controls/over-short': () => {
        requests += 1;
        if (requests === 1)
          return new Promise((resolve) => {
            finishInitial = resolve;
          });
        return {
          ...REPORT,
          rows: [{ ...REPORT.rows[1], store_id: 'S1', register_id: 'R1' }],
        };
      },
    });
    render(<OverShortReport />);

    await waitFor(() => expect(requests).toBe(1));
    await userEvent.click(screen.getByRole('button', { name: 'By register' }));
    expect(await screen.findByText('S1 · R1')).toBeInTheDocument();

    await act(async () => {
      finishInitial(REPORT);
    });

    expect(screen.getByText('S1 · R1')).toBeInTheDocument();
    expect(screen.queryByText('S2')).not.toBeInTheDocument();
  });

  it('shows a placeholder for a till with no register or cashier recorded', async () => {
    mockApi({
      'GET /api/cash-controls/over-short': {
        ...REPORT,
        rows: [{ ...REPORT.rows[1], register_id: null }],
      },
    });
    render(<OverShortReport />);
    await userEvent.click(await screen.findByRole('button', { name: 'By register' }));
    expect(await screen.findByText('S1 · None')).toBeInTheDocument();
  });

  it('reports a failure to load', async () => {
    mockApi({ 'GET /api/cash-controls/over-short': apiFailure('nope', 500) });
    render(<OverShortReport />);
    expect(await screen.findByText('Could not load the over/short report.')).toBeInTheDocument();
  });

  it('retries a failed report request and replaces the error with current results', async () => {
    let requests = 0;
    mockApi({
      'GET /api/cash-controls/over-short': () => {
        requests += 1;
        return requests === 1 ? apiFailure('temporary failure', 503) : REPORT;
      },
    });
    render(<OverShortReport />);

    expect(await screen.findByText('Could not load the over/short report.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('S2')).toBeInTheDocument();
    expect(screen.queryByText('Could not load the over/short report.')).not.toBeInTheDocument();
    expect(requests).toBe(2);
  });

  it('opens on an exact register selected from Register Summary and can clear that filter', async () => {
    window.history.replaceState(
      null,
      '',
      '/cash-office?over_short_group=register&over_short_store=S1&over_short_start=2026-10-01&over_short_end=2026-10-01&over_short_register=R1'
    );
    mockApi({
      'GET /api/cash-controls/over-short': {
        ...REPORT,
        rows: [{ ...REPORT.rows[1], store_id: 'S1', register_id: 'R1' }],
      },
    });
    render(<OverShortReport />);

    expect(await screen.findByText('Showing register R1.')).toBeInTheDocument();
    await waitFor(() =>
      expect(calls('get', '/api/cash-controls/over-short').at(-1)?.[1]).toMatchObject({
        params: {
          group_by: 'register',
          start: '2026-10-01',
          end: '2026-10-01',
          store_id: 'S1',
          register_id: 'R1',
        },
      })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Show all registers' }));
    await waitFor(() =>
      expect(calls('get', '/api/cash-controls/over-short').at(-1)?.[1].params).not.toHaveProperty(
        'register_id'
      )
    );
    window.history.replaceState(null, '', '/');
  });
});
