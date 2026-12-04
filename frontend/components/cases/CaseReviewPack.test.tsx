import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CaseReviewPack } from './CaseReviewPack';

const get = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api', () => ({ api: { get } }));

describe('CaseReviewPack', () => {
  beforeEach(() => get.mockReset());

  it.each([
    [1, '1 conflict'],
    [2, '2 conflicts'],
  ])('shows %s open evidence conflicts with natural count wording', async (count, label) => {
    get.mockResolvedValue({
      data: {
        rule_checks: [],
        findings: [],
        recommendation: { disposition: 'Manual Review', confidence: 'High' },
        evidence: {
          completeness: 50,
          open_conflicts: Array.from({ length: count }, (_, index) => ({
            requirement: `Source ${index + 1}`,
            cause: 'Conflicting values',
          })),
        },
        learned_rules: [],
        approval: { mode: 'needs_approval', reasons: [] },
        handled_automatically: false,
      },
    });

    render(<CaseReviewPack caseId="case-1" />);

    expect(await screen.findByText(label)).toBeVisible();
  });
});
