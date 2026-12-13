import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { EventContext } from '@/components/registerEvents/EventContext';
import { apiFailure, calls, ME, mockApi, renderAs } from '@/test/utils';

const PATH = '/api/register-events/e2/context';
const item = (id: string, time: string, type: string, over: object = {}) => ({
  id,
  event_time: `2026-10-01T${time}:00Z`,
  event_type: type,
  sub_type: null,
  transaction_number: '7',
  amount: null,
  currency: 'USD',
  audit_code: null,
  audit_rule_id: null,
  audit_rule_name: null,
  reason_code: null,
  cashier_id: 'amy',
  ...over,
});
const context = (over: object = {}) => ({
  event_id: 'e2',
  store_id: 'S1',
  register_id: 'R3',
  business_date: '2026-10-01',
  earlier_not_shown: false,
  later_not_shown: false,
  events: [
    item('e1', '09:00', 'open'),
    item('e2', '09:05', 'void', {
      transaction_number: '0',
      audit_code: 'VOID_NO_ORIG',
      amount: '12.50',
    }),
    item('e3', '09:10', 'no_sale', {
      sub_type: 'drawer',
      audit_code: 'NOSALE_EXCESS',
      audit_rule_id: 'NO-SALE-COUNT',
      audit_rule_name: 'Register No Sale count',
    }),
  ],
  ...over,
});
const label = (t: string) => t.toUpperCase();

describe('EventContext', () => {
  it('shows the events around this one in order, marking which one it is', async () => {
    mockApi({ [`GET ${PATH}`]: context() });
    render(<EventContext id="e2" typeLabel={label} />);

    expect(await screen.findByText('S1 · R3 · 2026-10-01')).toBeInTheDocument();
    const rows = screen.getAllByRole('listitem');
    expect(
      rows.map((r) => within(r).getByText(/^(▶ )?(OPEN|VOID|NO_SALE)( · .*)?$/).textContent)
    ).toEqual(['OPEN', '▶ VOID', 'NO_SALE · drawer']);
    expect(rows[1]).toHaveAttribute('aria-current', 'true');
    expect(rows[0]).not.toHaveAttribute('aria-current');
    expect(within(rows[1]).getByText('Void without original')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Rule: Register No Sale count')).toHaveAttribute(
      'title',
      'Rule ID: NO-SALE-COUNT'
    );
    expect(
      within(rows[1]).getByText(/No POS transaction number · \$12\.50 · amy/)
    ).toBeInTheDocument();
  });

  it('says when there are more events than the few shown', async () => {
    mockApi({ [`GET ${PATH}`]: context({ earlier_not_shown: true, later_not_shown: true }) });
    render(<EventContext id="e2" typeLabel={label} />);
    expect(
      await screen.findByText('Earlier events on this register are not shown.')
    ).toBeInTheDocument();
    expect(screen.getByText('Later events on this register are not shown.')).toBeInTheDocument();
  });

  it('does not repeat a rule label that already appears as the event error', async () => {
    const paidOut = context({
      events: [
        item('e2', '09:05', 'paid_out', {
          audit_code: 'PAIDOUT_REASON_REQ',
          audit_rule_id: 'PAIDOUT_REASON_REQ',
          audit_rule_name: 'PAIDOUT_REASON_REQ',
        }),
      ],
    });
    mockApi({
      [`GET ${PATH}`]: paidOut,
      [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
    });
    render(<EventContext id="e2" typeLabel={label} />);

    const event = await screen.findByRole('listitem');
    expect(within(event).getByText(/PAID_OUT/)).toBeInTheDocument();
    expect(within(event).getByText('Paid out reason required')).toBeInTheDocument();
    expect(within(event).queryByText(/Rule:/)).not.toBeInTheDocument();
    expect(
      await screen.findByText('Check the register journal before proposing a change.')
    ).toBeInTheDocument();
  });

  it('keeps optional paid-out reference fields visible with the correction form', async () => {
    const paidOut = context({
      events: [item('e2', '09:05', 'paid_out', { audit_code: 'PAIDOUT_REASON_REQ' })],
    });
    await renderAs(<EventContext id="e2" typeLabel={label} />, ME('finance'), {
      [`GET ${PATH}`]: paidOut,
      [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
    });

    expect(await screen.findByLabelText('Reason code')).toBeInTheDocument();
    expect(screen.getByLabelText('Reason for correction')).toBeInTheDocument();
    expect(screen.getByLabelText('Vendor number')).toBeInTheDocument();
    expect(screen.getByLabelText('Payment reference number')).toBeInTheDocument();
  });

  it('explains the correction owner to Sales Auditors who can review but not propose it', async () => {
    const paidOut = context({
      events: [item('e2', '09:05', 'paid_out', { audit_code: 'PAIDOUT_REASON_REQ' })],
    });
    await renderAs(<EventContext id="e2" typeLabel={label} />, ME('analyst'), {
      [`GET ${PATH}`]: paidOut,
      [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
    });

    expect(
      await screen.findByText(
        'Finance or IT Admin must propose a source-event correction. The event stays unchanged until a different Finance reviewer approves it.'
      )
    ).toBeVisible();
    expect(screen.queryByLabelText('Reason code')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Propose correction' })).not.toBeInTheDocument();
  });

  it('names a day with no register recorded', async () => {
    mockApi({ [`GET ${PATH}`]: context({ register_id: null }) });
    render(<EventContext id="e2" typeLabel={label} />);
    expect(await screen.findByText('S1 · no register · 2026-10-01')).toBeInTheDocument();
  });

  it('shows why it could not be loaded', async () => {
    mockApi({ [`GET ${PATH}`]: apiFailure('Register event not found', 404) });
    render(<EventContext id="e2" typeLabel={label} />);
    expect(await screen.findByText('Register event not found')).toBeInTheDocument();
  });

  it('retries surrounding-event context from the expanded row', async () => {
    let attempts = 0;
    mockApi({
      [`GET ${PATH}`]: () => (attempts++ === 0 ? apiFailure('Temporary outage', 503) : context()),
    });
    render(<EventContext id="e2" typeLabel={label} />);

    expect(await screen.findByText('Temporary outage')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('S1 · R3 · 2026-10-01')).toBeInTheDocument();
    expect(calls('get', PATH)).toHaveLength(2);
  });

  it('lets Finance or IT propose a paid-in reason code correction for independent Finance approval', async () => {
    const paidIn = context({
      events: [
        item('e2', '09:05', 'paid_in', { reason_code: null, audit_code: 'PAIDOUT_REASON_REQ' }),
      ],
    });
    const user = userEvent.setup();
    await renderAs(<EventContext id="e2" typeLabel={label} />, undefined, {
      [`GET ${PATH}`]: paidIn,
      [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
      [`POST /api/register-events/e2/detail-corrections`]: { id: 'adjustment', status: 'Proposed' },
    });

    expect(await screen.findByRole('region', { name: 'Register-event corrections' })).toBeVisible();
    await user.type(screen.getByLabelText('Reason code'), 'SAFE_DROP');
    await user.type(
      screen.getByLabelText('Reason for correction'),
      'Verified against the register journal'
    );
    await user.click(screen.getByRole('button', { name: 'Propose correction' }));

    expect(calls('post', '/api/register-events/e2/detail-corrections')[0][1]).toEqual({
      proposed_values: { reason_code: 'SAFE_DROP' },
      rationale: 'Verified against the register journal',
    });
  });

  it('does not label a failed correction proposal as a context retry', async () => {
    const paidIn = context({
      events: [
        item('e2', '09:05', 'paid_in', { reason_code: null, audit_code: 'PAIDOUT_REASON_REQ' }),
      ],
    });
    await renderAs(<EventContext id="e2" typeLabel={label} />, undefined, {
      [`GET ${PATH}`]: paidIn,
      [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
      [`POST /api/register-events/e2/detail-corrections`]: apiFailure(
        'Temporary correction outage',
        503
      ),
    });

    await screen.findByRole('region', { name: 'Register-event corrections' });
    await userEvent.type(screen.getByLabelText('Reason code'), 'SAFE_DROP');
    await userEvent.type(
      screen.getByLabelText('Reason for correction'),
      'Verified against the register journal'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));

    expect(await screen.findByText('Temporary correction outage')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.getByRole('region', { name: 'Register-event corrections' })).toBeVisible();
  });

  it('lets admins propose a correction, matching the API role override', async () => {
    const paidIn = context({
      events: [
        item('e2', '09:05', 'paid_in', { reason_code: null, audit_code: 'PAIDOUT_REASON_REQ' }),
      ],
    });
    await renderAs(
      <EventContext id="e2" typeLabel={label} />,
      { user: 'admin@example.test', role: 'admin', screens: [] },
      {
        [`GET ${PATH}`]: paidIn,
        [`GET /api/register-events/e2/detail-corrections`]: { items: [] },
      }
    );

    expect(await screen.findByRole('region', { name: 'Register-event corrections' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Propose correction' })).toBeInTheDocument();
  });

  it('prevents a Finance user from approving their own correction', async () => {
    const paidIn = context({
      events: [item('e2', '09:05', 'paid_in', { reason_code: 'SAFE_DROP' })],
    });
    await renderAs(
      <EventContext id="e2" typeLabel={label} />,
      { user: 'finance@example.test', role: 'finance', screens: [] },
      {
        [`GET ${PATH}`]: paidIn,
        [`GET /api/register-events/e2/detail-corrections`]: {
          items: [
            {
              id: 'adj-1',
              proposed_values: {
                before: { reason_code: null },
                after: { reason_code: 'SAFE_DROP' },
              },
              rationale: 'Verified against the register journal',
              status: 'Proposed',
              proposed_by: 'finance@example.test',
              reviewed_by: null,
            },
          ],
        },
      }
    );

    expect(
      await screen.findByText('A different Finance user must approve this correction.')
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Reason code')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument();
  });

  it('lets an independent Finance reviewer approve and shows the refreshed event and review audit', async () => {
    let approved = false;
    const paidInContext = () =>
      context({
        events: [
          item('e2', '09:05', 'paid_in', {
            reason_code: approved ? 'SAFE_DROP' : null,
            audit_code: approved ? null : 'PAIDOUT_REASON_REQ',
            audit_rule_id: 'PAIDOUT_REASON_REQ',
            audit_rule_name: 'Paid out reason required',
          }),
        ],
      });
    const correction = () => ({
      items: [
        {
          id: 'adj-1',
          proposed_values: {
            before: { reason_code: null },
            after: { reason_code: 'SAFE_DROP' },
          },
          rationale: 'Verified against the register journal',
          status: approved ? 'Approved' : 'Proposed',
          proposed_by: 'finance.maker',
          reviewed_by: approved ? 'finance.checker' : null,
          reviewed_at: approved ? '2026-10-01T10:00:00Z' : null,
        },
      ],
    });
    const user = userEvent.setup();
    await renderAs(
      <EventContext id="e2" typeLabel={label} />,
      { user: 'finance.checker', role: 'finance', screens: [] },
      {
        [`GET ${PATH}`]: paidInContext,
        [`GET /api/register-events/e2/detail-corrections`]: correction,
        [`POST /api/register-events/detail-corrections/adj-1/approve`]: () => {
          approved = true;
          return { status: 'Approved' };
        },
      }
    );

    await user.click(await screen.findByRole('button', { name: 'Approve' }));

    expect(calls('post', '/api/register-events/detail-corrections/adj-1/approve')).toHaveLength(1);
    expect(await screen.findByText(/Reason SAFE_DROP/)).toBeInTheDocument();
    expect(
      await screen.findByText(/Originally flagged by: Paid out reason required/)
    ).toBeInTheDocument();
    expect(screen.queryByText('Paid out reason required', { selector: '.badge' })).not.toBeInTheDocument();
    expect(await screen.findByText(/Reviewed by finance\.checker/)).toBeInTheDocument();
    expect(screen.getByText('Approved')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Reason code')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Propose another correction' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Propose another correction' }));
    expect(screen.getByLabelText('Reason code')).toBeVisible();
  });
});
