'use client';
import Link from 'next/link';
import { describeValidationErrors } from '@/lib/humanize';
import { formatNumber } from '@/lib/preferences';
import { useCallback, useEffect, useState } from 'react';
import { api, money } from '@/lib/api';
import { useToast } from '@/components/Feedback';
import { StoreSelect } from '@/components/StoreSelect';
import ControlsTable from '@/components/settings/ControlsTable';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Field,
  FilterField,
  MetricGrid,
  MetricTile,
  Tabs,
} from '@/components/ui';
import type { Column } from '@/components/ui';
import { SettingsSection } from '@/components/settings/SettingsSection';
import { AuditRulePackages } from '@/components/settings/AuditRulePackages';
import { TransactionRules } from '@/components/settings/TransactionRules';
import { RuleManagementNotice } from '@/components/settings/RuleManagementNotice';
import { TotalDefinitions, type TotalRevision } from '@/components/settings/TotalDefinitions';
import { ErrorDefinitionPackages } from '@/components/settings/ErrorDefinitionPackages';
import { useMe } from '@/components/MeProvider';
type Rule = {
  id: string;
  name: string;
  total_name: string;
  start_date: string | null;
  end_date: string | null;
  location_traits: string[];
  execution_order: number;
  stop_processing: boolean;
  balance_level: 'Store' | 'Register' | 'Cashier';
  comparison: 'ABS_GT' | 'GT' | 'GTE' | 'LT' | 'LTE' | 'EQ' | 'NE';
  threshold: string;
  threshold_currency: string | null;
  severity: string;
  owner: string | null;
  status: 'Worksheet' | 'Submitted' | 'Active' | 'Disabled';
  revision: number;
  submitted_by: string | null;
  approved_by: string | null;
};
type RulePreview = {
  rule_name: string;
  total_name: string;
  comparison: Rule['comparison'];
  threshold: string;
  threshold_currency: string | null;
  date_from: string;
  date_to: string;
  effective_start_date: string | null;
  effective_end_date: string | null;
  location_traits: string[];
  execution_order: number;
  stop_processing: boolean;
  balance_level: 'Store' | 'Register' | 'Cashier';
  evaluated: number;
  would_breach: number;
  sample_limit: number;
  samples: {
    store_id: string;
    business_date: string;
    currency: string;
    dimension: string | null;
    observed: string;
    would_breach: boolean;
  }[];
};
type Retention = {
  id: string;
  dataset: string;
  retain_days: number;
  archive_before_purge: boolean;
};
type RetentionRun = {
  id: string;
  dataset: string;
  eligible_records: number;
  archived_records: number;
  purged_records: number;
  status: string;
  created_at: string;
};
const tabs = ['Totals & rules', 'Transaction rules', 'Error codes'] as const;
type Tab = (typeof tabs)[number];
const RULE_AUTHORING_DISABLED = true;
const RULES_UNAVAILABLE_MESSAGE =
  'Sales Audit rules are unavailable. Check System Health for the approved-release status before retrying audit or re-total actions.';
const controlLoadError = (error: unknown) => {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (
    typeof detail === 'string' &&
    /Sales Audit configuration is unavailable|Ontology context refresh failed/i.test(detail)
  )
    return RULES_UNAVAILABLE_MESSAGE;
  return typeof detail === 'string' ? detail : 'Unable to load control configuration.';
};
const comparisonLabels: Record<Rule['comparison'], string> = {
  ABS_GT: 'absolute value >',
  GT: '>',
  GTE: '≥',
  LT: '<',
  LTE: '≤',
  EQ: '=',
  NE: '≠',
};
const shiftBusinessDate = (value: string, days: number) => {
  if (!value) return undefined;
  const date = new Date(`${value}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
};
export default function ControlsPage() {
  const toast = useToast();
  const { me } = useMe();
  const [tab, setTab] = useState<Tab>('Totals & rules');
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('tab');
    if (requested && tabs.includes(requested as Tab)) setTab(requested as Tab);
  }, []);
  const [ruleDraft, setRuleDraft] = useState({
    name: '',
    total_name: '',
    start_date: '',
    end_date: '',
    location_traits: [] as string[],
    execution_order: 100,
    stop_processing: false,
    balance_level: 'Store' as Rule['balance_level'],
    comparison: 'ABS_GT' as Rule['comparison'],
    threshold: '0.00',
    threshold_currency: 'USD',
    severity: 'Medium',
    owner: '',
  });
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [previewRule, setPreviewRule] = useState<Rule | null>(null);
  const [previewStore, setPreviewStore] = useState('');
  const [previewFrom, setPreviewFrom] = useState(() => {
    const start = new Date();
    start.setDate(start.getDate() - 29);
    return start.toISOString().slice(0, 10);
  });
  const [previewTo, setPreviewTo] = useState(() => new Date().toISOString().slice(0, 10));
  const [previewData, setPreviewData] = useState<RulePreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const canPreviewRules = me?.role === 'finance' || me?.role === 'it';
  const [locationTraitOptions, setLocationTraitOptions] = useState<string[]>([]);
  const [totals, setTotals] = useState<TotalRevision[]>([]),
    [rules, setRules] = useState<Rule[]>([]),
    [error, setError] = useState<string | null>(null),
    [notice, setNotice] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [b, c] = await Promise.all([
        api.get('/api/total-definitions'),
        api.get('/api/audit-rules'),
      ]);
      setTotals(b.data);
      setRules(c.data);
      setError(null);
    } catch (e: any) {
      setError(controlLoadError(e));
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (!me || !['finance', 'it', 'admin'].includes(me.role)) return;
    api
      .get('/api/foundation/location-traits')
      .then(({ data }) => setLocationTraitOptions(data.items))
      .catch(() => setLocationTraitOptions([]));
  }, [me]);
  const save = async (action: () => Promise<unknown>, message: string) => {
    try {
      await action();
      await load();
      toast(message, 'success');
      return true;
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Unable to save configuration.');
      return false;
    }
  };
  const createRule = () =>
    save(
      () =>
        editingRuleId
          ? api.put(`/api/audit-rules/${editingRuleId}`, {
              ...ruleDraft,
              start_date: ruleDraft.start_date || null,
              end_date: ruleDraft.end_date || null,
              threshold: ruleDraft.threshold,
              threshold_currency: ruleDraft.threshold_currency || null,
              owner: ruleDraft.owner || null,
            })
          : api.post('/api/audit-rules', {
              ...ruleDraft,
              start_date: ruleDraft.start_date || null,
              end_date: ruleDraft.end_date || null,
              threshold: ruleDraft.threshold,
              threshold_currency: ruleDraft.threshold_currency || null,
              owner: ruleDraft.owner || null,
            }),
      editingRuleId ? 'Audit rule worksheet updated.' : 'Audit rule worksheet created.'
    ).then((created) => {
      if (created) {
        setRuleDraft({
          ...ruleDraft,
          name: '',
          start_date: '',
          end_date: '',
          location_traits: [],
          execution_order: 100,
          stop_processing: false,
          balance_level: 'Store',
          threshold: '0.00',
          owner: '',
        });
        setEditingRuleId(null);
      }
    });
  const editRule = (rule: Rule) => {
    setEditingRuleId(rule.id);
    setRuleDraft({
      name: rule.name,
      total_name: rule.total_name,
      start_date: rule.start_date ?? '',
      end_date: rule.end_date ?? '',
      location_traits: rule.location_traits ?? [],
      execution_order: rule.execution_order,
      stop_processing: rule.stop_processing,
      balance_level: rule.balance_level,
      comparison: rule.comparison,
      threshold: rule.threshold,
      threshold_currency: rule.threshold_currency ?? '',
      severity: rule.severity,
      owner: rule.owner ?? '',
    });
  };
  const ruleAction = (rule: Rule, action: 'submit' | 'approve' | 'disable' | 'reject') =>
    save(
      () =>
        action === 'reject'
          ? api.post(`/api/audit-rules/${rule.id}/reject`, {
              rationale: window.prompt('Why is this rule being returned?') ?? '',
            })
          : api.post(`/api/audit-rules/${rule.id}/${action}`),
      `Rule ${action === 'submit' ? 'submitted' : action === 'approve' ? 'approved' : action === 'disable' ? 'disabled' : 'returned to worksheet'}.`
    );
  const runRulePreview = async () => {
    if (!previewRule) return;
    setPreviewBusy(true);
    setError(null);
    try {
      const { data } = await api.get(`/api/audit-rules/${previewRule.id}/preview`, {
        params: {
          date_from: previewFrom,
          date_to: previewTo,
          ...(previewStore ? { store_id: previewStore } : {}),
        },
      });
      setPreviewData(data);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Could not test this worksheet rule.');
    } finally {
      setPreviewBusy(false);
    }
  };
  const previewColumns: Column<RulePreview['samples'][number]>[] = [
    {
      key: 'store',
      header: 'Store',
      primary: true,
      render: (row) => row.store_id,
      csvValue: (row) => row.store_id,
    },
    {
      key: 'date',
      header: 'Business date',
      render: (row) => row.business_date,
      csvValue: (row) => row.business_date,
    },
    {
      key: 'dimension',
      header: previewRule?.balance_level ?? 'Balance level',
      render: (row) => row.dimension ?? 'Whole store',
      csvValue: (row) => row.dimension ?? 'Whole store',
    },
    {
      key: 'observed',
      header: 'Observed total',
      numeric: true,
      render: (row) =>
        previewRule?.threshold_currency
          ? money(row.observed, row.currency)
          : `${row.observed} count`,
      csvValue: (row) =>
        previewRule?.threshold_currency
          ? `${row.observed} ${row.currency}`
          : `${row.observed} count`,
    },
    {
      key: 'outcome',
      header: 'Rule result',
      render: (row) => (
        <Badge variant={row.would_breach ? 'error' : 'success'} size="sm">
          {row.would_breach ? 'Would trigger' : 'Within threshold'}
        </Badge>
      ),
      csvValue: (row) => (row.would_breach ? 'Would trigger' : 'Within threshold'),
    },
  ];
  const isConfiguredTarget = ruleDraft.total_name.startsWith('Configured: ');
  const configuredTargetName = ruleDraft.total_name.replace(/^Configured: /, '');
  const configuredTarget = isConfiguredTarget
    ? totals.find(
        (total) => total.name === configuredTargetName && total.status === 'Active' && total.active
      )
    : undefined;
  const supportedBalanceLevels: Rule['balance_level'][] = configuredTarget
    ? ['Store', 'Register', 'Cashier'].includes(configuredTarget.level)
      ? [configuredTarget.level as Rule['balance_level']]
      : []
    : configuredTargetName === 'POS Net'
      ? ['Store', 'Register']
      : ['Store'];
  return (
    <SettingsSection
      title="Sales Audit controls"
      description="Governed controls used when Store Days are recalculated. Stores, products and other reference data are under Store Day Audit → Foundation Data."
    >
      <Tabs
        value={tab}
        onChange={(id) => setTab(id as Tab)}
        items={tabs.map((t) => ({ id: t, label: t }))}
      />
      {error && (
        <Alert
          tone="error"
          onDismiss={() => setError(null)}
          action={
            error === RULES_UNAVAILABLE_MESSAGE ? (
              <Link href="/diagnostics/health">Open System Health</Link>
            ) : undefined
          }
        >
          {error}
        </Alert>
      )}
      {notice && (
        <Alert tone="info" onDismiss={() => setNotice(null)}>
          {notice}
        </Alert>
      )}
      {tab === 'Totals & rules' && (
        <>
          <TotalDefinitions
            revisions={totals}
            onChanged={load}
            locationTraitOptions={locationTraitOptions}
          />
          <Card title="Threshold rules">
            <p>These total rules are read from the current approved Ontology Studio release.</p>
            <RuleManagementNotice />
            {!RULE_AUTHORING_DISABLED && (me?.role === 'finance' || me?.role === 'admin') && (
              <div className="rule-form">
                <fieldset className="rule-group">
                  <legend>What to check</legend>
                  <div className="profile-form">
                    <Field label="Rule name">
                      <input
                        aria-label="Rule name"
                        placeholder="Rule name"
                        value={ruleDraft.name}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, name: e.target.value })}
                      />
                    </Field>
                    <Field label="Target total">
                      <input
                        aria-label="Target total"
                        placeholder="Target total name"
                        list="audit-rule-total-names"
                        value={ruleDraft.total_name}
                        onChange={(e) => {
                          const value = e.target.value;
                          const targetName = value.replace(/^Configured: /, '');
                          const target = value.startsWith('Configured: ')
                            ? totals.find(
                                (total) =>
                                  total.name === targetName &&
                                  total.status === 'Active' &&
                                  total.active
                              )
                            : undefined;
                          const level =
                            target && ['Store', 'Register', 'Cashier'].includes(target.level)
                              ? (target.level as Rule['balance_level'])
                              : 'Store';
                          setRuleDraft({ ...ruleDraft, total_name: value, balance_level: level });
                        }}
                      />
                    </Field>
                    <datalist id="audit-rule-total-names">
                      {[
                        'POS Net',
                        'OVRSHT_S',
                        'SALES_POS',
                        'RETURNS_POS',
                        'SALES_ECOM',
                        'RETURNS_ECOM',
                        'TAX_POS',
                        'TAX_ECOM',
                        'TEND_CASH',
                        'TEND_CARD',
                        'TEND_VOUCHER',
                        'TEND_GIFTCARD',
                        'TEND_STORECREDIT',
                      ].map((name) => (
                        <option key={name} value={name} />
                      ))}
                      {[
                        ...new Set(
                          totals.filter((t) => t.status === 'Active' && t.active).map((t) => t.name)
                        ),
                      ].map((name) => (
                        <option key={name} value={name} />
                      ))}
                      {totals
                        .filter(
                          (t) =>
                            t.status === 'Active' &&
                            t.active &&
                            ['Store', 'Register', 'Cashier'].includes(t.level)
                        )
                        .map((t) => (
                          <option key={`configured:${t.id}`} value={`Configured: ${t.name}`} />
                        ))}
                    </datalist>
                    <Field
                      label="Balance level"
                      hint="Rules run once for each total at this level. Register and Cashier require a total defined at the same level."
                    >
                      <select
                        value={ruleDraft.balance_level}
                        onChange={(event) =>
                          setRuleDraft({
                            ...ruleDraft,
                            balance_level: event.target.value as Rule['balance_level'],
                          })
                        }
                      >
                        {(['Store', 'Register', 'Cashier'] as const).map((level) => (
                          <option
                            key={level}
                            value={level}
                            disabled={!supportedBalanceLevels.includes(level)}
                          >
                            {level}
                          </option>
                        ))}
                      </select>
                    </Field>
                  </div>
                </fieldset>
                <fieldset className="rule-group">
                  <legend>When it breaches</legend>
                  <div className="profile-form">
                    <Field
                      label="Comparison"
                      hint="Signed operators compare the total as calculated. Absolute value checks both directions."
                    >
                      <select
                        aria-label="Threshold comparison"
                        value={ruleDraft.comparison}
                        onChange={(e) =>
                          setRuleDraft({
                            ...ruleDraft,
                            comparison: e.target.value as Rule['comparison'],
                          })
                        }
                      >
                        {(Object.keys(comparisonLabels) as Rule['comparison'][]).map((operator) => (
                          <option key={operator} value={operator}>
                            {comparisonLabels[operator]}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Threshold">
                      <input
                        aria-label="Threshold amount"
                        type="number"
                        min="0"
                        step="0.01"
                        value={ruleDraft.threshold}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, threshold: e.target.value })}
                      />
                    </Field>
                    <Field label="Currency" hint="Leave blank to count instead of sum.">
                      <input
                        aria-label="Currency"
                        maxLength={3}
                        placeholder="USD"
                        value={ruleDraft.threshold_currency}
                        onChange={(e) =>
                          setRuleDraft({
                            ...ruleDraft,
                            threshold_currency: e.target.value.toUpperCase(),
                          })
                        }
                      />
                    </Field>
                    <Field label="Severity">
                      <select
                        aria-label="Severity"
                        value={ruleDraft.severity}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, severity: e.target.value })}
                      >
                        {['Low', 'Medium', 'High', 'Critical'].map((v) => (
                          <option key={v}>{v}</option>
                        ))}
                      </select>
                    </Field>
                  </div>
                </fieldset>
                <fieldset className="rule-group">
                  <legend>When it applies</legend>
                  <div className="profile-form">
                    <Field
                      label="Effective from"
                      hint="Leave blank to include earlier business dates."
                    >
                      <input
                        type="date"
                        value={ruleDraft.start_date}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, start_date: e.target.value })}
                      />
                    </Field>
                    <Field label="Effective through" hint="Leave blank for no end date.">
                      <input
                        type="date"
                        min={ruleDraft.start_date || undefined}
                        value={ruleDraft.end_date}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, end_date: e.target.value })}
                      />
                    </Field>
                  </div>
                  <Field
                    label="Apply to location traits"
                    hint="A rule applies when a store has any selected trait. Leave empty to apply to all stores."
                  >
                    <div className="cluster" role="group" aria-label="Location traits">
                      {locationTraitOptions.length ? (
                        locationTraitOptions.map((trait) => (
                          <label key={trait} className="inline-actions">
                            <input
                              type="checkbox"
                              checked={ruleDraft.location_traits.includes(trait)}
                              onChange={(event) =>
                                setRuleDraft({
                                  ...ruleDraft,
                                  location_traits: event.target.checked
                                    ? [...ruleDraft.location_traits, trait]
                                    : ruleDraft.location_traits.filter((value) => value !== trait),
                                })
                              }
                            />
                            {trait}
                          </label>
                        ))
                      ) : (
                        <span className="hint">
                          No active store location traits are configured.
                        </span>
                      )}
                    </div>
                  </Field>
                </fieldset>
                <fieldset className="rule-group">
                  <legend>Order and ownership</legend>
                  <div className="profile-form">
                    <Field
                      label="Execution order"
                      hint="Lower numbers run first. Rules with the same order run by name."
                    >
                      <input
                        type="number"
                        min="0"
                        max="100000"
                        step="1"
                        value={ruleDraft.execution_order}
                        onChange={(e) =>
                          setRuleDraft({ ...ruleDraft, execution_order: Number(e.target.value) })
                        }
                      />
                    </Field>
                    <Field label="Owner">
                      <input
                        aria-label="Rule owner"
                        placeholder="Optional"
                        value={ruleDraft.owner}
                        onChange={(e) => setRuleDraft({ ...ruleDraft, owner: e.target.value })}
                      />
                    </Field>
                  </div>
                  <label className="check-row rule-stop">
                    <input
                      type="checkbox"
                      checked={ruleDraft.stop_processing}
                      onChange={(e) =>
                        setRuleDraft({ ...ruleDraft, stop_processing: e.target.checked })
                      }
                    />
                    <span>
                      Stop later threshold rules on breach
                      <small className="hint">
                        Later rules will not run for the store day once this one triggers.
                      </small>
                    </span>
                  </label>
                </fieldset>
                <div className="row-actions">
                  <Button
                    onClick={createRule}
                    disabled={!ruleDraft.name.trim() || !ruleDraft.total_name.trim()}
                  >
                    {editingRuleId ? 'Save worksheet changes' : 'Create worksheet'}
                  </Button>
                  {editingRuleId && (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setEditingRuleId(null);
                        setRuleDraft({
                          name: '',
                          total_name: '',
                          start_date: '',
                          end_date: '',
                          location_traits: [],
                          execution_order: 100,
                          stop_processing: false,
                          balance_level: 'Store',
                          comparison: 'ABS_GT',
                          threshold: '0.00',
                          threshold_currency: 'USD',
                          severity: 'Medium',
                          owner: '',
                        });
                      }}
                    >
                      Cancel edit
                    </Button>
                  )}
                </div>
              </div>
            )}
            <ControlsTable
              widths={['14%', '18%', '20%', '13%', '13%', '12%', '10%']}
              rowKeys={rules.map((rule) => rule.id)}
              headers={[
                'Rule',
                'Target and threshold',
                'Balance and scope',
                'Evaluation',
                'Severity and owner',
                'Revision and approval',
                'Workflow',
              ]}
              rows={rules.map((x) => [
                <strong key={`${x.id}-name`} className="audit-control-rule-name">
                  {x.name}
                </strong>,
                <div key={`${x.id}-target`} className="audit-control-cell">
                  <strong>{x.total_name}</strong>
                  <small>
                    {comparisonLabels[x.comparison]}{' '}
                    {x.threshold_currency
                      ? money(x.threshold, x.threshold_currency)
                      : `${x.threshold} count`}
                  </small>
                </div>,
                <div key={`${x.id}-scope`} className="audit-control-cell">
                  <strong>{x.balance_level}</strong>
                  <small>
                    {x.start_date ?? 'Any date'} – {x.end_date ?? 'Ongoing'}
                  </small>
                  <small>
                    {x.location_traits.length ? x.location_traits.join(', ') : 'All stores'}
                  </small>
                </div>,
                <div key={`${x.id}-evaluation`} className="audit-control-cell">
                  <strong>Order {x.execution_order}</strong>
                  <small>
                    {x.stop_processing ? 'Stop later rules on breach' : 'Continue after breach'}
                  </small>
                </div>,
                <div key={`${x.id}-owner`} className="audit-control-cell">
                  <Badge variant={x.severity === 'Critical' ? 'error' : 'warning'} size="sm">
                    {x.severity}
                  </Badge>
                  <small>{x.owner || 'Unassigned'}</small>
                </div>,
                <div key={`${x.id}-revision`} className="audit-control-cell">
                  <Badge variant={x.status === 'Active' ? 'success' : 'secondary'} size="sm">
                    {x.status}
                  </Badge>
                  <small>Revision {x.revision}</small>
                  {x.approved_by && <small>Approved by {x.approved_by}</small>}
                </div>,
                <div key={`${x.id}-workflow`} className="audit-control-cell">
                  <small>Ontology Studio</small>
                  {canPreviewRules && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        setPreviewRule(x);
                        setPreviewData(null);
                        setPreviewStore('');
                      }}
                    >
                      Preview
                    </Button>
                  )}
                </div>,
              ])}
            />
            <AuditRulePackages />
          </Card>
          {canPreviewRules && previewRule && (
            <Card title={`Preview approved rule · ${previewRule.name}`}>
              <p>
                Compare current, non-stale Store Day totals with this approved rule. The preview is
                read-only and does not create cases or change totals.
              </p>
              <p className="hint">
                Effective window: {previewRule.start_date ?? 'Any date'} through{' '}
                {previewRule.end_date ?? 'Ongoing'}.
              </p>
              {previewRule.location_traits.length > 0 && (
                <p className="hint">
                  This rule applies to {previewRule.location_traits.join(', ')}. Choose a store with
                  one of these traits to run the preview.
                </p>
              )}
              <p className="hint">
                Evaluates {previewRule.balance_level} totals at order {previewRule.execution_order}
                {previewRule.stop_processing
                  ? ' and stops later configured threshold rules if it triggers.'
                  : '; later configured threshold rules continue.'}
              </p>
              <div className="cfg-form">
                <FilterField label="Store">
                  <StoreSelect
                    value={previewStore}
                    emptyLabel="All stores"
                    onChange={(value) => {
                      setPreviewStore(value);
                      setPreviewData(null);
                    }}
                  />
                </FilterField>
                <Field label="From business date">
                  <input
                    type="date"
                    value={previewFrom}
                    min={shiftBusinessDate(previewTo, -365)}
                    max={previewTo || undefined}
                    onChange={(event) => {
                      setPreviewFrom(event.target.value);
                      setPreviewData(null);
                    }}
                  />
                </Field>
                <Field label="Through business date">
                  <input
                    type="date"
                    value={previewTo}
                    min={previewFrom || undefined}
                    max={shiftBusinessDate(previewFrom, 365)}
                    onChange={(event) => {
                      setPreviewTo(event.target.value);
                      setPreviewData(null);
                    }}
                  />
                </Field>
                <div className="cfg-actions">
                  <Button
                    variant="primary"
                    disabled={
                      previewBusy ||
                      !previewFrom ||
                      !previewTo ||
                      previewFrom > previewTo ||
                      (previewRule.location_traits.length > 0 && !previewStore)
                    }
                    onClick={() => void runRulePreview()}
                  >
                    {previewBusy ? 'Testing…' : 'Run preview'}
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setPreviewRule(null);
                      setPreviewData(null);
                    }}
                  >
                    Close preview
                  </Button>
                  <span className="hint">Up to 366 days. Only current totals are evaluated.</span>
                </div>
              </div>
              {previewData && (
                <>
                  <MetricGrid>
                    <MetricTile
                      label="Balances evaluated"
                      value={formatNumber(previewData.evaluated)}
                    />
                    <MetricTile
                      label="Would trigger"
                      value={formatNumber(previewData.would_breach)}
                    />
                    <MetricTile
                      label="Rule threshold"
                      value={
                        previewData.threshold_currency
                          ? money(previewData.threshold, previewData.threshold_currency)
                          : `${previewData.threshold} count`
                      }
                    />
                  </MetricGrid>
                  {previewData.evaluated > previewData.sample_limit && (
                    <p className="hint">
                      Showing the 50 most recent totals; counts include the full selected range.
                    </p>
                  )}
                  <DataTable
                    columns={previewColumns}
                    rows={previewData.samples}
                    rowKey={(row) =>
                      `${row.store_id}:${row.business_date}:${row.currency}:${row.dimension ?? 'store'}`
                    }
                    emptyTitle="No current totals in this range"
                    emptyHint="Recalculate the selected Store Days, then run the preview again."
                    csvFileName="variance-rule-preview-visible.csv"
                  />
                </>
              )}
            </Card>
          )}
        </>
      )}
      {tab === 'Transaction rules' && <TransactionRules />}
      {tab === 'Error codes' && <ErrorDefinitionPackages />}
    </SettingsSection>
  );
}
