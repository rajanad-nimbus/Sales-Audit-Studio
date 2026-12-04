import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { CaseSteps, StepSection } from './CaseJourney';
import { ME, renderAs } from '@/test/utils';

const pack = {
  case_id: 'c1',
  exception_type: 'TRAN_OUT_BAL',
  rule_checks: [],
  findings: [],
  recommendation: null,
  evidence: { completeness: 100, open_conflicts: [] },
  learned_rules: [],
  approval: { mode: 'needs_approval', reasons: ['No automatic policy covers this scenario'] },
  handled_automatically: false,
};

const props = {
  c: {
    id: 'c1',
    status: 'In Review',
    currency: 'USD',
    total_exception_amount: '12.00',
    evidence_completeness: 100,
    investigation_status: 'Ready for Decision',
  },
  exceptions: [{ exception_type: 'TRAN_OUT_BAL', detection_rule_name: 'Out of balance' }],
  findings: [{ conclusion: 'Tender short', confidence: 'High' }],
  recommendations: [
    {
      id: 'r1',
      disposition_type: 'Escalation',
      action_class: 'Manual Review',
      confidence: 'High',
      status: 'Proposed',
      expected_workflow: '',
    },
  ],
  decisions: [],
  workflows: [],
  validations: [],
  timeline: [
    {
      id: 'e2',
      seq: 2,
      event_type: 'INVESTIGATION_COMPLETED',
      actor: 'investigation-agent',
      description: 'Investigation produced Escalation recommendation',
      created_at: '2026-12-01T10:05:00Z',
    },
    {
      id: 'e1',
      seq: 1,
      event_type: 'CASE_CREATED',
      actor: 'reconciliation-engine',
      description: 'Reconciliation raised Transaction Out of Balance',
      created_at: '2026-12-01T10:00:00Z',
    },
    {
      id: 'demo-seed',
      seq: 0,
      event_type: 'DEMO_SCENARIO_CREATED',
      actor: 'demo.seed',
      description: 'Synthetic scenario loaded: sku_not_found-pos-status-suppressed-code',
      created_at: '2026-12-01T09:55:00Z',
    },
  ],
} as unknown as Omit<React.ComponentProps<typeof CaseSteps>, 'children'>;

const view = (
  <CaseSteps {...props}>
    <StepSection phase={0} hasContent>
      <p>Rule check table</p>
    </StepSection>
    <StepSection phase={1} hasContent>
      <p>Findings list</p>
    </StepSection>
    <StepSection phase={2} hasContent={false} whenCurrent={<p>Next step card</p>}>
      <p>Policy check</p>
    </StepSection>
    <StepSection phase={3} hasContent={false}>
      <p>Workflow list</p>
    </StepSection>
  </CaseSteps>
);

describe('Case steps', () => {
  it('puts a decision-ready case in the Decision phase even without a proposed recommendation', async () => {
    await renderAs(
      <CaseSteps
        {...props}
        recommendations={[]}
        c={{ ...props.c, status: 'In Review', investigation_status: 'Ready for Decision' }}
      >
        <StepSection phase={0} hasContent>
          <p>Rule check table</p>
        </StepSection>
        <StepSection phase={1} hasContent>
          <p>Findings list</p>
        </StepSection>
        <StepSection phase={2} hasContent={false} whenCurrent={<p>Decision review action</p>}>
          <p>Decision review</p>
        </StepSection>
        <StepSection phase={3} hasContent={false}>
          <p>Workflow list</p>
        </StepSection>
      </CaseSteps>,
      ME('finance'),
      { 'GET /api/agent/case-pack/c1': pack }
    );

    const decision = screen.getByRole('region', { name: 'Decision' });
    expect(decision.className).toContain('current');
    expect(within(decision).getByText('You are here')).toBeInTheDocument();
    expect(within(decision).getByText('Decision review action')).toBeInTheDocument();
  });

  it('keeps every reached step visible and labels unreached steps without inventing content', async () => {
    await renderAs(view, ME('finance'), { 'GET /api/agent/case-pack/c1': pack });
    expect(await screen.findByText('You are here')).toBeTruthy();
    expect(screen.getByText('Next step card')).toBeTruthy();
    const detected = screen.getByRole('region', { name: 'Detected' });
    const investigated = screen.getByRole('region', { name: 'Investigated' });
    const decision = screen.getByRole('region', { name: 'Decision' });
    expect(detected.className).toContain('expanded');
    expect(investigated.className).toContain('expanded');
    expect(decision.className).toContain('expanded');
    expect(screen.getByText('Rule check table')).toBeTruthy();
    expect(screen.getByText('Findings list')).toBeTruthy();
    expect(screen.getByText('Policy check')).toBeTruthy();
    expect(within(detected).getByRole('list', { name: 'Detected activity' })).toBeTruthy();
    expect(
      within(detected).getByText('Reconciliation raised Transaction Out of Balance')
    ).toBeTruthy();
    expect(within(detected).queryByText('Scenario data loaded for review.')).toBeNull();
    expect(within(detected).queryByText(/sku_not_found-pos-status-suppressed-code/)).toBeNull();
    expect(within(investigated).getByRole('list', { name: 'Investigated activity' })).toBeTruthy();
    expect(
      within(investigated).getByText('Investigation produced Escalation recommendation')
    ).toBeTruthy();
    expect(screen.queryByText('Workflow list')).toBeNull();
    expect(screen.getByRole('region', { name: 'Action' }).className).toContain('future');
  });

  it('shows actor labels and the full activity history inline', async () => {
    await renderAs(view, ME('finance'), { 'GET /api/agent/case-pack/c1': pack });
    await screen.findByText('You are here');
    const detected = screen.getByRole('region', { name: 'Detected' });
    const investigated = screen.getByRole('region', { name: 'Investigated' });
    expect(within(detected).getByText('System')).toBeTruthy();
    expect(
      within(detected).getByText('Reconciliation raised Transaction Out of Balance')
    ).toBeTruthy();
    expect(within(investigated).getByText('Agent')).toBeTruthy();
    expect(
      within(investigated).getByText('Investigation produced Escalation recommendation')
    ).toBeTruthy();
  });
});
