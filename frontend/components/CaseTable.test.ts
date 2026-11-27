import { describe, expect, it } from 'vitest';
import { caseNextAction } from './CaseTable';
import type { Case } from '@/lib/api';
import { isFinancePostingReference } from '@/lib/caseOwnership';

describe('case queue next step', () => {
  it('puts overdue evidence escalations at the top of analyst follow-up', () => {
    expect(caseNextAction({ investigation_status: 'Escalation Required' } as Case)).toBe(
      'Review overdue evidence escalation'
    );
  });

  it('classifies GL posting records as Finance references, not Sales Audit work', () => {
    expect(isFinancePostingReference('GL_VARIANCE')).toBe(true);
    expect(isFinancePostingReference('Missing GL Posting')).toBe(true);
    expect(isFinancePostingReference('GL Posting Variance')).toBe(true);
    expect(isFinancePostingReference('Finance posting reference')).toBe(true);
    expect(isFinancePostingReference('Bank variance', ['BANK_VARIANCE'])).toBe(false);
    expect(
      caseNextAction({ case_type: 'GL Variance', investigation_status: 'Not Started' } as Case)
    ).toBe('Open audited totals exports');
  });
});
