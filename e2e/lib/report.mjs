export function scenarioStatus({ readinessError, checks }) {
  if (readinessError) return 'Blocked';
  return checks.length > 0 && checks.every((check) => check.ok) ? 'Passed' : 'Failed';
}

export function scenarioSummary(results) {
  const counts = { Passed: 0, Failed: 0, Blocked: 0 };
  for (const result of results) counts[result.status] = (counts[result.status] ?? 0) + 1;
  return `${counts.Passed} passed, ${counts.Failed} failed, ${counts.Blocked} blocked`;
}

export function resultLocation(result) {
  return result.store && result.date ? `${result.store} / ${result.date}` : 'Not started';
}

export function selectScenarios(scenarios, requestedIds) {
  const byId = new Map(scenarios.map((scenario) => [scenario.id, scenario]));
  if (byId.size !== scenarios.length) {
    throw new Error('Scenario catalog contains duplicate IDs');
  }
  const duplicates = requestedIds.filter((id, index) => requestedIds.indexOf(id) !== index);
  if (duplicates.length) {
    throw new Error(`Duplicate scenario ID(s): ${[...new Set(duplicates)].join(', ')}`);
  }
  const unknown = requestedIds.filter((id) => !byId.has(id));
  if (unknown.length) {
    throw new Error(`Unknown scenario ID(s): ${unknown.join(', ')}`);
  }
  return requestedIds.length
    ? requestedIds.map((id) => byId.get(id))
    : scenarios;
}
