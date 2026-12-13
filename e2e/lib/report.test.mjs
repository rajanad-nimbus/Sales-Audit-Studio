import assert from 'node:assert/strict';
import test from 'node:test';
import {
  resultLocation,
  scenarioStatus,
  scenarioSummary,
  selectScenarios,
} from './report.mjs';

test('a readiness preflight stop is recorded as blocked and never implies scenario data was loaded', () => {
  const result = { status: scenarioStatus({ readinessError: 'No approved release', checks: [] }) };
  assert.equal(result.status, 'Blocked');
  assert.equal(resultLocation({}), 'Not started');
});

test('a scenario assertion failure is distinct from a readiness block', () => {
  assert.equal(scenarioStatus({ checks: [{ ok: false }] }), 'Failed');
});

test('the run summary reports pass, failure, and blocked counts separately', () => {
  assert.equal(scenarioSummary([{ status: 'Passed' }, { status: 'Failed' }, { status: 'Blocked' }]),
    '1 passed, 1 failed, 1 blocked');
});

test('scenario selection rejects unknown IDs instead of passing an empty run', () => {
  const scenarios = [{ id: 'E2E-01' }];
  assert.throws(() => selectScenarios(scenarios, ['E2E-99']), /Unknown scenario ID\(s\): E2E-99/);
  assert.throws(() => selectScenarios(scenarios, ['E2E-01', 'E2E-01']), /Duplicate scenario ID\(s\): E2E-01/);
  assert.throws(() => selectScenarios([...scenarios, ...scenarios], []), /catalog contains duplicate IDs/);
  assert.deepEqual(selectScenarios(scenarios, ['E2E-01']), scenarios);
  assert.deepEqual(selectScenarios(scenarios, []), scenarios);
});
