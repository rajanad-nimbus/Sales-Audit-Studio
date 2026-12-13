import test from 'node:test';
import assert from 'node:assert/strict';
import {
  auditReadinessBlockers,
  assertAuditSystemReady,
  hasEarlierOpenDay,
  hasEarlierOpenStoreDay,
  hasSalesAuditData,
  freshStoreDayCandidates,
  recentCompletedBusinessDateWindow,
} from './app.mjs';

test('audit preflight blocks missing approved rules and stalled jobs before data upload', () => {
  const blockers = auditReadinessBlockers(
    {
      checks: [
        { name: 'Approved audit rules', status: 'critical', detail: 'No approved rule release.' },
        { name: 'Audit job queue', status: 'warning', detail: 'The oldest job is waiting.' },
      ],
    },
    {
      queue_by_kind: { settle: 2 },
      workers_alive: 0,
      failed: 0,
      degraded_reasons: ['audit_queue_stalled'],
    }
  );

  assert.deepEqual(blockers, [
    'No approved rule release.',
    'The oldest job is waiting.',
    'The audit job queue is stalled.',
    'Audit jobs are waiting, but no audit worker is active.',
  ]);
});

test('audit preflight accepts a healthy rule release and active worker pipeline', async () => {
  const calls = [];
  await assertAuditSystemReady(async (_method, path) => {
    calls.push(path);
    return path.endsWith('/health')
      ? {
          status: 200,
          data: {
            checks: [
              { name: 'Approved audit rules', status: 'ok' },
              { name: 'Audit job queue', status: 'ok' },
            ],
          },
        }
      : {
          status: 200,
          data: { queue_by_kind: { settle: 1 }, workers_alive: 1, failed: 0 },
        };
  });

  assert.deepEqual(calls, ['/api/diagnostics/health', '/api/diagnostics/audit-jobs']);
});

test('an empty candidate is ineligible when an earlier Store Day is still open', () => {
  assert.equal(
    hasEarlierOpenStoreDay('2026-12-09', [
      { business_date: '2026-12-08', status: 'Auditing' },
      { business_date: '2026-12-07', status: 'Closed' },
    ]),
    true
  );
});

test('a candidate remains eligible when all earlier Store Days are closed', () => {
  assert.equal(
    hasEarlierOpenStoreDay('2026-12-09', [
      { business_date: '2026-12-08', status: 'Closed' },
      { business_date: '2026-12-07', status: 'Closed' },
    ]),
    false
  );
});

test('the candidate Store Day itself does not count as an earlier blocker', () => {
  assert.equal(
    hasEarlierOpenStoreDay('2026-12-09', [{ business_date: '2026-12-09', status: 'Auditing' }]),
    false
  );
});

test('the Store Day selector skips transactions and register events without a Store Day row', () => {
  assert.equal(hasSalesAuditData({ total: 1 }, { total: 0 }), true);
  assert.equal(hasSalesAuditData({ total: 0 }, { total: 1 }), true);
  assert.equal(hasSalesAuditData({ total: 0 }, { total: 0 }), false);
});

test('the Store Day selector visits every store/date pair exactly once, from any start slot', () => {
  const candidates = freshStoreDayCandidates(['S1', 'S2'], '2026-12-01', 3, 4);

  assert.equal(candidates.length, 6);
  assert.equal(new Set(candidates.map(({ store, date }) => `${store}/${date}`)).size, 6);
  assert.deepEqual(
    candidates.map(({ store, date }) => `${store}/${date}`),
    [
      'S1/2026-12-03',
      'S2/2026-12-03',
      'S1/2026-12-01',
      'S2/2026-12-01',
      'S1/2026-12-02',
      'S2/2026-12-02',
    ]
  );
});

test('the Store Day selector uses a rolling window of dates safely before today', () => {
  const window = recentCompletedBusinessDateWindow(new Date('2026-12-12T18:00:00Z'), 45);

  assert.deepEqual(window, {
    first_day: '2026-10-27',
    last_day: '2026-12-10',
    day_count: 45,
  });
});

test('the Store Day selector checks every page for an earlier open day', async () => {
  const calls = [];
  const pages = [
    {
      status: 200,
      data: [{ business_date: '2026-12-08', status: 'Closed' }],
      hasMore: true,
    },
    {
      status: 200,
      data: [{ business_date: '2026-12-05', status: 'Auditing' }],
      hasMore: false,
    },
  ];

  const blocked = await hasEarlierOpenDay('E2003', '2026-12-09', async (_method, path) => {
    calls.push(path);
    return pages.shift();
  });

  assert.equal(blocked, true);
  assert.match(calls[0], /page=1$/);
  assert.match(calls[1], /page=2$/);
});
