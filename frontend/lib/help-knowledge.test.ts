import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_SCENARIOS } from '@/lib/help-scenarios';
import { HELP_WORKFLOWS } from '@/lib/help';
import { TOTAL_CODES } from '@/lib/help-total-codes';

/** Nexus searches a generated copy of the User Guide; it must not fall behind the guide. */
const chunks: Array<{ id: string; kind: string }> = JSON.parse(
  readFileSync(resolve(process.cwd(), '../backend/apps/assistant/knowledge/guide.json'), 'utf8')
);
const count = (kind: string) => chunks.filter((c) => c.kind === kind).length;

describe('Nexus guide knowledge is current', () => {
  it('has every scenario, calculation, total and workflow', () => {
    expect(count('Worked scenario')).toBe(GUIDE_SCENARIOS.length);
    expect(count('Calculation')).toBe(GUIDE_CALCULATIONS.length + 1);
    expect(count('Total')).toBe(TOTAL_CODES.length);
    expect(count('Workflow')).toBe(HELP_WORKFLOWS.length);
  });

  it('has unique ids', () => {
    const ids = chunks.map((c) => c.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});
