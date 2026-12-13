import assert from 'node:assert/strict';
import test from 'node:test';
import { scenarios } from './index.mjs';

test('E2E-89 exercises the POS-control-arrived but POS-file-missing Store Day state', () => {
  assert.equal(new Set(scenarios.map(({ id }) => id)).size, scenarios.length);
  const scenario = scenarios.find(({ id }) => id === 'E2E-89');

  assert.ok(scenario);
  assert.equal(scenario.uploads, 0);
  assert.equal(scenario.stayOpen, true);

  const result = {
    store_day: { status: 'Auditing' },
    readiness: {
      source_boundary: { ready: false, detail: 'Waiting for POS Day Close' },
    },
    cases: [],
  };
  assert.ok(scenario.verify(result).every(({ ok }) => ok));
  assert.ok(
    scenario
      .verifyScreen('Operational close boundary · Waiting · Waiting for POS Day Close')
      .every(({ ok }) => ok)
  );
});

test('linked-return E2E cases keep only the two distinct lineage edges', () => {
  const lineageScenarios = scenarios.filter(({ returnLineage }) => returnLineage);

  assert.deepEqual(
    lineageScenarios.map(({ id }) => id),
    ['E2E-72', 'E2E-73']
  );
  assert.deepEqual(
    lineageScenarios.map(({ returnLineage }) => returnLineage.originalReferenceSuffix),
    ['-001-1', '-001-2']
  );
  assert.ok(
    lineageScenarios.every(({ returnLineage }) => returnLineage.productCode === 'QA-JACKET')
  );
});

test('E2E-90 keeps Product and tender findings for one transaction', () => {
  assert.equal(new Set(scenarios.map(({ id }) => id)).size, scenarios.length);
  const scenario = scenarios.find(({ id }) => id === 'E2E-90');

  assert.ok(scenario);
  const sale = scenario.transactions().find(({ type }) => type === 'SALE');
  assert.equal(sale.items[0].code, 'QA-NOITEM');
  assert.equal(sale.items[0].price, 50);
  assert.equal(sale.tenders.reduce((sum, tender) => sum + tender.amount, 0), 45);
  assert.deepEqual(scenario.control, { count: 1, total: 50 });
  const day = {
    cases: [
      { case_type: 'Product not found', status: 'Open' },
      { case_type: 'Transaction Out of Balance', status: 'Open' },
    ],
  };
  assert.ok(scenario.verify(day).every(({ ok }) => ok));
});
