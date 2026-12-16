'use client';

import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { apiError } from '@/lib/storeDays';
import { codeLabel, humanizeKey } from '@/lib/humanize';
import ControlsTable from '@/components/settings/ControlsTable';
import { Alert, Badge, Card, FilterField, Toolbar } from '@/components/ui';
import { RuleManagementNotice } from '@/components/settings/RuleManagementNotice';

type Condition = { field: string; operator: string; value: string | null };
type TransactionRule = {
  id: string;
  name: string;
  error_code: string;
  record_type: string | null;
  conditions: Condition[];
  match_mode: 'Match' | 'No Match';
  evaluation_scope: 'Transaction' | 'TransactionLine' | 'StoreDayAbsence';
  description?: string | null;
  start_date: string | null;
  end_date: string | null;
  location_traits: string[];
  execution_order: number;
  stop_processing: boolean;
  status: string;
  revision: number;
  approved_by?: string | null;
  ontology_release: string | number | null;
};

const operatorLabels: Record<string, string> = {
  eq: 'equals',
  ne: 'does not equal',
  gt: 'is greater than',
  gte: 'is at least',
  lt: 'is less than',
  lte: 'is at most',
  contains: 'contains',
  is_empty: 'is empty',
  not_empty: 'is present',
  after_store_local_intake_date: "is after the Store's local received date",
  gt_transaction_amount: 'is greater than the transaction amount',
};
const fieldLabels: Record<string, string> = {
  signed_amount: 'Transaction amount',
  client_tender_code: 'Tender type',
  item_code: 'Product code',
  unit_price: 'Selling price',
  discount_total: 'Total discounts',
};

function conditionLabel(condition: Condition): string {
  const field = fieldLabels[condition.field] ?? humanizeKey(condition.field);
  const operator = operatorLabels[condition.operator] ?? humanizeKey(condition.operator);
  return `${field} ${operator}${condition.value == null ? '' : ` ${condition.value}`}`;
}

export function TransactionRules() {
  const [rules, setRules] = useState<TransactionRule[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [scopeFilter, setScopeFilter] = useState('');
  const needle = search.trim().toLowerCase();
  const shown = rules.filter(
    (rule) =>
      (!scopeFilter || rule.evaluation_scope === scopeFilter) &&
      (!needle ||
        [rule.name, rule.id, rule.description, rule.error_code, rule.record_type].some((text) =>
          (text ?? '').toLowerCase().includes(needle)
        ))
  );
  const unscopedAbsenceRules = rules.filter(
    (rule) => rule.evaluation_scope === 'StoreDayAbsence' && rule.location_traits.length === 0
  );

  const load = useCallback(async () => {
    try {
      const { data } = await api.get<TransactionRule[]>('/api/transaction-audit-rules');
      setRules(data);
      setError(null);
    } catch (cause) {
      setError(apiError(cause, 'Could not load transaction rules.'));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Card title="Transaction audit rules">
      <RuleManagementNotice />
      <p className="hint">
        Rules are shown from the current approved Ontology Studio release. Execution order, error
        mapping, scope, and rule conditions are enforced by the approved rule definition.
      </p>
      {unscopedAbsenceRules.length > 0 && (
        <Alert tone="warning">
          <b>Review Store Day absence rules with all-store scope</b>
          <p>
            These rules check every store day for a missing record. A POS-only day may be flagged
            when no matching online order is expected. Confirm each rule’s location traits with its
            rule owner before relying on the finding.
          </p>
          <ul>
            {unscopedAbsenceRules.map((rule) => (
              <li key={rule.id}>
                {rule.name} · expects {rule.record_type ?? 'a matching transaction'}
              </li>
            ))}
          </ul>
        </Alert>
      )}
      {error && <Alert tone="error">{error}</Alert>}
      <Toolbar count={`${shown.length} of ${rules.length} rules`}>
        <FilterField label="Search">
          <input
            type="search"
            placeholder="Name, error, record or description"
            aria-label="Search transaction rules"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </FilterField>
        <FilterField label="Scope">
          <select
            aria-label="Filter by scope"
            value={scopeFilter}
            onChange={(e) => setScopeFilter(e.target.value)}
          >
            <option value="">All</option>
            <option value="Transaction">Each transaction</option>
            <option value="TransactionLine">Each Sale item line</option>
            <option value="StoreDayAbsence">Store Day absence</option>
          </select>
        </FilterField>
      </Toolbar>
      <ControlsTable
        widths={['18%', '18%', '16%', '23%', '13%', '12%']}
        headers={[
          'Rule and record',
          'Scope and locations',
          'Effective window',
          'Finding conditions',
          'Execution',
          'Approved release',
        ]}
        rows={shown.map((rule) => [
          <div key={`${rule.id}-rule`} className="audit-control-cell">
            <strong>{rule.name}</strong>
            <small>{rule.record_type ?? 'All record types'}</small>
            {rule.description && <small>{rule.description}</small>}
          </div>,
          <div key={`${rule.id}-scope`} className="audit-control-cell">
            <strong>
              {rule.evaluation_scope === 'StoreDayAbsence'
                ? 'Store Day absence'
                : rule.evaluation_scope === 'TransactionLine'
                  ? 'Each Sale item line'
                  : 'Each transaction'}
            </strong>
            <small>
              {rule.location_traits.length ? rule.location_traits.join(', ') : 'All stores'}
            </small>
          </div>,
          <span key={`${rule.id}-window`}>
            {rule.start_date ?? 'Any date'} – {rule.end_date ?? 'Ongoing'}
          </span>,
          <div key={`${rule.id}-finding`} className="audit-control-cell">
            <strong>{codeLabel(rule.error_code)}</strong>
            <small>
              {rule.evaluation_scope === 'StoreDayAbsence'
                ? 'No matching record'
                : rule.match_mode === 'Match'
                  ? 'Match'
                  : 'No match'}
              {rule.conditions.length > 0 &&
                ` · ${rule.conditions.map(conditionLabel).join(' AND ')}`}
            </small>
          </div>,
          <div key={`${rule.id}-execution`} className="audit-control-cell">
            <strong>Order {rule.execution_order}</strong>
            <small>
              {rule.stop_processing ? 'Stop later rules on breach' : 'Continue after breach'}
            </small>
          </div>,
          <div key={`${rule.id}-release`} className="audit-control-cell">
            <Badge variant={rule.status === 'Active' ? 'success' : 'secondary'} size="sm">
              {rule.status}
            </Badge>
            <small>Revision {rule.revision}</small>
            {rule.approved_by && <small>Approved by {rule.approved_by}</small>}
            <small>
              {rule.ontology_release == null
                ? 'Current approved release'
                : `Release ${rule.ontology_release}`}
            </small>
          </div>,
        ])}
        emptyTitle={
          rules.length
            ? 'No transaction rules match this search'
            : 'No transaction rules in the approved release'
        }
        emptyHint="After rules are approved in Ontology Studio, refresh this view to see the active definitions."
      />
    </Card>
  );
}
