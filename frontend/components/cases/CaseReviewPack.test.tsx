import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

  it('names Finance as the decision owner instead of implying the current reviewer can approve', async () => {
    get.mockResolvedValue({
      data: {
        rule_checks: [],
        findings: [],
        recommendation: { disposition: 'Manual Review', confidence: 'High' },
        evidence: { completeness: 100, open_conflicts: [] },
        learned_rules: [],
        approval: { mode: 'needs_approval', reasons: ['No approved policy covers this action'] },
        handled_automatically: false,
      },
    });

    render(<CaseReviewPack caseId="case-1" />);

    expect(await screen.findByText('Finance approval required')).toBeVisible();
    expect(screen.getByText('A Finance user must decide')).toBeVisible();
    expect(
      screen.getByText('Finance approval is required because: No approved policy covers this action.')
    ).toBeVisible();
    expect(screen.queryByText('Your approval')).not.toBeInTheDocument();
  });

  it('shows when decision authority could not be evaluated', async () => {
    get.mockResolvedValue({
      data: {
        rule_checks: [],
        findings: [],
        recommendation: { disposition: 'Manual Review', confidence: 'High' },
        evidence: { completeness: 100, open_conflicts: [] },
        learned_rules: [],
        approval: null,
        handled_automatically: false,
      },
    });

    render(<CaseReviewPack caseId="case-1" />);

    expect(await screen.findByText('Policy result unavailable')).toBeVisible();
    expect(screen.getByText('No decision authority recorded')).toBeVisible();
  });

  it('shows a failed summary request and lets the user retry it', async () => {
    get.mockRejectedValueOnce(new Error('network unavailable')).mockResolvedValueOnce({
      data: {
        rule_checks: [],
        findings: [],
        recommendation: { disposition: 'Manual Review', confidence: 'High' },
        evidence: { completeness: 100, open_conflicts: [] },
        learned_rules: [],
        approval: { mode: 'needs_approval', reasons: [] },
        handled_automatically: false,
      },
    });

    render(<CaseReviewPack caseId="case-1" />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Agent review summary unavailable.'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Finance approval required')).toBeVisible();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('does not show the prior case summary while another case is loading', async () => {
    get.mockResolvedValueOnce({
      data: {
        rule_checks: [],
        findings: [],
        recommendation: { disposition: 'Auto', confidence: 'High' },
        evidence: { completeness: 100, open_conflicts: [] },
        learned_rules: [],
        approval: { mode: 'auto', reasons: [] },
        handled_automatically: true,
      },
    });
    get.mockReturnValueOnce(new Promise(() => {}));

    const view = render(<CaseReviewPack caseId="case-1" />);
    expect(await screen.findByText('Handled automatically')).toBeVisible();

    view.rerender(<CaseReviewPack caseId="case-2" />);

    expect(screen.queryByText('Handled automatically')).not.toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Review pack' })).toHaveTextContent(
      'Loading agent review summary…'
    );
    expect(get).toHaveBeenLastCalledWith('/api/agent/case-pack/case-2');
  });
});
