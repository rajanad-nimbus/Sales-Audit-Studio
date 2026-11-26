import { describe, expect, it } from 'vitest';
import { actorLabel, groupLabel, groupOf, isAlert } from './activityUtil';

describe('actorLabel', () => {
  it('labels the demo seed as demo data', () => {
    expect(actorLabel('demo.seed')).toBe('Demo data');
  });

  it('keeps person names, usernames, and email addresses intact', () => {
    expect(actorLabel('Sales Auditor')).toBe('Sales Auditor');
    expect(actorLabel('finance.user')).toBe('finance.user');
    expect(actorLabel('auditor@example.test')).toBe('auditor@example.test');
  });

  it('uses generic names for internal Product specialist identifiers', () => {
    expect(actorLabel('item_master')).toBe('Product agent');
    expect(actorLabel('specialist:item_master')).toBe('Product agent');
    expect(actorLabel('specialist:tax_pricing')).toBe('Specialist: Tax Pricing');
  });
});

describe('automated actor classification', () => {
  it('classifies evidence fallback and specialist routing as agent work', () => {
    expect(groupOf('evidence-validation-fallback')).toBe('validation');
    expect(groupLabel('evidence-validation-fallback')).toBe('Validation');
    expect(groupOf('specialist-orchestrator')).toBe('orchestrator');
    expect(groupOf('specialist:item_master')).toBe('specialists');
    expect(groupLabel('specialist:item_master')).toBe('Specialists');
  });
});

describe('agent activity alerts', () => {
  it('counts failed agent runs and failed evidence checks as attention items', () => {
    expect(
      isAlert('AGENT_RUN', {
        failure_code: 'provider_unavailable',
        failure_summary: 'The provider returned no findings.',
      })
    ).toBe(true);
    expect(
      isAlert('AGENT_RUN', {
        tool_calls: [{ status: 'failed', error: 'lookup unavailable' }],
      })
    ).toBe(true);
    expect(
      isAlert('AGENT_RUN', {
        result: { rejected_citations: ['UNVERIFIED-1'] },
      })
    ).toBe(true);
    expect(isAlert('SPECIALIST_AGENT_RUN', { action_description: 'Agent unavailable' })).toBe(true);
  });

  it('does not flag a completed, grounded run as needing attention', () => {
    expect(
      isAlert('AGENT_RUN', {
        tool_calls: [{ status: 'completed' }],
        result: { rejected_citations: [] },
      })
    ).toBe(false);
  });
});
