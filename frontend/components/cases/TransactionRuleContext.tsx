import type { TimelineItem } from '@/lib/api';
import { humanizeKey } from '@/lib/humanize';

type AgentActivity = Extract<
  NonNullable<TimelineItem['specialist_activity']>,
  { step_statuses?: unknown }
>;
type AgentStep = NonNullable<AgentActivity['step_statuses']>[number];
type RuleContext = NonNullable<
  NonNullable<AgentStep['observation']>['configured_transaction_rule_context']
>;

const OPERATOR_LABELS: Record<string, string> = {
  eq: 'equals',
  ne: 'does not equal',
  gt: 'is greater than',
  gte: 'is at least',
  lt: 'is less than',
  lte: 'is at most',
  is_empty: 'is empty',
  not_empty: 'is present',
  gt_transaction_amount: 'is greater than the transaction amount',
};

type RuleFinding = NonNullable<RuleContext['findings']>[number];
type CurrentRule = NonNullable<RuleFinding['current_rules']>[number];
type RuleCondition = NonNullable<CurrentRule['conditions']>[number];

function conditionLabel(condition: RuleCondition) {
  const operator = condition.operator
    ? (OPERATOR_LABELS[condition.operator] ?? humanizeKey(condition.operator))
    : 'condition';
  const field = condition.field?.trim() ? humanizeKey(condition.field) : 'Field';
  return `${field} ${operator}${condition.value == null ? '' : ` ${condition.value}`}`;
}

function currentStatusLabel(status?: string): string {
  switch (status) {
    case 'matching_rule_id_and_error_code':
      return 'Rule ID and error code match';
    case 'same_error_code_different_rule_id':
      return 'Current rule ID differs';
    case 'no_current_rule_for_error_code':
      return 'No current rule for this code';
    case 'unavailable':
      return 'Current rule release unavailable';
    default:
      return status ? status.replaceAll('_', ' ') : 'Not recorded';
  }
}

export function TransactionRuleContext({ context }: { context: RuleContext }) {
  if (!context) return null;
  const findings = context.findings ?? [];

  return (
    <section
      className="case-transaction-rule-context"
      aria-label="Configured transaction rule context"
    >
      <b>Current approved transaction-rule context</b>
      <p>
        {context.release_id ? `Release ${context.release_id}` : 'Current release unavailable'}
        {context.case_scope?.store_id ? ` · Store ${context.case_scope.store_id}` : ''}
        {context.case_scope?.business_date ? ` · ${context.case_scope.business_date}` : ''}
      </p>
      {context.reason && <p>{context.reason}</p>}
      <div className="table-scroll">
        <table className="data-table case-transaction-rule-table">
          <thead>
            <tr>
              <th scope="col">Finding and recorded detection</th>
              <th scope="col">Current approved rule</th>
              <th scope="col">Conditions and scope</th>
              <th scope="col">Historical applicability</th>
            </tr>
          </thead>
          <tbody>
            {findings.length === 0 ? (
              <tr>
                <td colSpan={4}>No unclassified rule findings were returned for this case.</td>
              </tr>
            ) : (
              findings.flatMap((finding) => {
                const rules = finding.current_rules?.length ? finding.current_rules : [undefined];
                return rules.map((rule, index) => (
                  <tr
                    key={`${finding.exception_source_record_id ?? finding.exception_type}-${rule?.source_record_id ?? index}`}
                  >
                    <td>
                      <b>{finding.exception_type ?? 'Unknown finding'}</b>
                      <br />
                      {finding.detected_rule_name ||
                        finding.detected_rule_id ||
                        'Detection rule not recorded'}
                      <br />
                      <span>{currentStatusLabel(finding.current_rule_status)}</span>
                    </td>
                    <td>
                      {rule ? (
                        <>
                          <b>{rule.name ?? 'Unnamed rule'}</b>
                          <br />
                          {rule.rule_id ?? 'Rule ID not recorded'}
                          {rule.revision != null ? ` · revision ${rule.revision}` : ''}
                          <br />
                          {rule.enabled === false || rule.status?.toLowerCase() !== 'active'
                            ? `Current status: ${rule.status ?? 'disabled'}`
                            : 'Current status: active'}
                        </>
                      ) : (
                        'No matching current rule definition'
                      )}
                    </td>
                    <td>
                      {rule ? (
                        <>
                          <span>
                            {rule.conditions?.length
                              ? rule.conditions.map(conditionLabel).join(' · ')
                              : 'Condition not recorded'}
                          </span>
                          <br />
                          <span>
                            {rule.record_type ?? 'All record types'} ·{' '}
                            {rule.evaluation_scope ?? 'Scope not recorded'}
                            {rule.start_date || rule.end_date
                              ? ` · ${rule.start_date ?? 'Any date'} to ${rule.end_date ?? 'Ongoing'}`
                              : ' · Any date'}
                            {rule.location_traits?.length
                              ? ` · Traits: ${rule.location_traits.join(', ')}`
                              : ''}
                          </span>
                          <br />
                          <span>
                            Order {rule.execution_order ?? 'not recorded'}
                            {rule.stop_processing ? ' · Stops later rules' : ''}
                          </span>
                        </>
                      ) : (
                        'Current condition unavailable'
                      )}
                    </td>
                    <td>
                      {context.historical_revision_warning ??
                        'The current definition does not establish which rule revision was applied at detection.'}
                    </td>
                  </tr>
                ));
              })
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
