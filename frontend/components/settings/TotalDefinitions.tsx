'use client';
import { sourceLabel } from '@/lib/humanize';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, money } from '@/lib/api';
import { apiError } from '@/lib/storeDays';
import { downloadBlob } from '@/lib/csv';
import { StoreSelect } from '@/components/StoreSelect';
import { useToast } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Drawer,
  Field,
  FilterField,
  MetricGrid,
  MetricTile,
  Toolbar,
} from '@/components/ui';
import type { Column } from '@/components/ui';
import { formatDateTime, formatNumber } from '@/lib/preferences';

/** One stored revision, as returned by GET /api/total-definitions. */
export type TotalRevision = {
  id: string;
  name: string;
  total_id?: string | null;
  revision: number;
  status: string;
  description: string | null;
  /** Readable name and cleaned description; the code (name) stays what formulas, the POS and exports use. */
  label?: string | null;
  short_code?: string | null;
  display_description?: string | null;
  category?: string;
  reporting_category?: string;
  over_short_group?: 'Accountable For' | 'Accounted For' | null;
  over_short_operator?: '+' | '-' | null;
  display_group?: number;
  corresponds_to_rtlog?: boolean;
  store_override_allowed?: boolean;
  hq_override_allowed?: boolean;
  system_calculated?: boolean;
  required_by_system?: boolean;
  aggregation: string;
  measure: string;
  parameters?: { realm: RestrictionRealm; field: string }[];
  rollups?: { realm: RestrictionRealm; field: string }[];
  realms?: RestrictionRealm[];
  joins?: { parent_realm: 'Transaction'; child_realm: Exclude<RestrictionRealm, 'Transaction'> }[];
  restrictions?: Restriction[];
  usages?: {
    destination_id: string;
    uar_usage_type?: 'Lottery' | 'Bank Deposit' | 'Money Order' | 'Credit Card' | null;
    uar_reference_1?: string | null;
    uar_reference_2?: string | null;
    uar_reference_3?: string | null;
  }[];
  report_usages?: ('flash_totals' | 'flash_sales_ytd')[];
  source_system: string | null;
  transaction_types: string[];
  tender_type: string | null;
  location_traits?: string[];
  level: string;
  active: boolean;
  start_date: string | null;
  end_date: string | null;
  calculation_basis: string;
  combined_total_ids: string[];
  combined_total_operators?: string[];
  combined_operator: string | null;
  updated_by: string | null;
  submitted_by?: string | null;
  submitted_at?: string | null;
  submitted_impact_fingerprint?: string | null;
  activation_group_id?: string | null;
  approved_by?: string | null;
  [field: string]: unknown;
};

type ImpactRow = {
  store_id: string;
  business_date: string;
  store_day_status: string;
  current: string | null;
  proposed: string | null;
  change: string;
  changed_totals: { name: string; current: string | null; proposed: string | null }[];
  draft_changes?: {
    definition_id: string;
    name: string;
    revision: number;
    current: string | null;
    proposed: string | null;
  }[];
  current_over_short: OverShortImpact | null;
  proposed_over_short: OverShortImpact | null;
  current_error: string | null;
  proposed_error: string | null;
  rule_changes: {
    rule_id: string;
    rule: string;
    total: string;
    threshold: string;
    current: string | null;
    proposed: string | null;
    effect: 'Newly breaches' | 'Clears';
  }[];
  would_go_stale: boolean;
  closure_requests_superseded: number;
};

type OverShortImpact = {
  accountable: string;
  accounted: string;
  variance: string;
  missing_accounted_for: boolean;
};

type Impact = {
  definition_id: string;
  revision: number;
  replaces_revision: number | null;
  date_range: { start: string | null; end: string | null };
  limit: number;
  truncated: boolean;
  fingerprint: string;
  summary: {
    store_days: number;
    changed: number;
    net_change: string;
    absolute_change: string;
    closed: number;
    would_go_stale: number;
    closure_requests_superseded: number;
    errors: number;
    rules_newly_breached: number;
    rules_cleared: number;
    over_short_changed: number;
  };
  rows: ImpactRow[];
  definitions?: {
    definition_id: string;
    name: string;
    revision: number;
    replaces_definition_id: string | null;
    replaces_revision: number | null;
  }[];
};

type CalculationPreview = {
  definition: TotalRevision;
  store_id: string;
  business_date: string;
  value: number | string;
  currency: string | null;
  record_count: number | null;
  dimensions: { dimension: string | null; rollup_key?: string | null; value: number | string }[];
};
type ExportDestination = {
  id: string;
  name: string;
  enabled: boolean;
  target_application?: 'generic' | 'ReIM' | 'RMS' | 'UAR';
  uar_usage_type?: 'Lottery' | 'Bank Deposit' | 'Money Order' | 'Credit Card';
};

/** Every revision of one total: the one in use, and a newer draft (or submission) if there is one. */
type TotalGroup = { name: string; live: TotalRevision | null; draft: TotalRevision | null };

const DRAFT = 'Worksheet';
const PENDING = 'Pending Approval';
const notLive = (row: TotalRevision) => row.status === DRAFT || row.status === PENDING;
const LEVELS = ['Store', 'Balancing', 'Register', 'Cashier', 'Tender'];
type RestrictionRealm = 'Transaction' | 'Line' | 'Tax' | 'Tender' | 'Discount';
type Restriction = {
  realm: RestrictionRealm;
  field: string;
  operator:
    | 'eq'
    | 'ne'
    | 'gt'
    | 'gte'
    | 'lt'
    | 'lte'
    | 'contains'
    | 'in'
    | 'not_in'
    | 'is_empty'
    | 'not_empty';
  value: string;
};
type TotalRealmJoin = {
  parent_realm: 'Transaction';
  child_realm: Exclude<RestrictionRealm, 'Transaction'>;
};
const restrictionFields: Record<
  RestrictionRealm,
  { key: string; label: string; numeric?: boolean }[]
> = {
  Transaction: [
    { key: 'transaction_type', label: 'Record type' },
    { key: 'transaction_subtype', label: 'Subtype' },
    { key: 'source_lineage', label: 'Source' },
    { key: 'currency', label: 'Currency' },
    { key: 'signed_amount', label: 'Signed amount', numeric: true },
    { key: 'quantity', label: 'Quantity', numeric: true },
    { key: 'register_id', label: 'Register' },
    { key: 'store_area', label: 'Store area', numeric: true },
    { key: 'cashier_id', label: 'Cashier' },
    { key: 'salesperson_id', label: 'Salesperson' },
    { key: 'channel_id', label: 'Channel' },
    { key: 'tender_type', label: 'Tender type' },
    { key: 'detail_status', label: 'Detail status' },
    { key: 'return_reason', label: 'Return reason' },
    { key: 'transaction_number', label: 'Transaction number' },
    { key: 'business_date', label: 'Business date' },
  ],
  Line: [
    { key: 'item_code', label: 'Item code' },
    { key: 'voucher_kind', label: 'Voucher kind' },
    { key: 'item_type', label: 'Item type' },
    { key: 'item_status', label: 'Item status' },
    { key: 'item_voucher_kind', label: 'Voucher kind from item code' },
    { key: 'quantity', label: 'Line quantity', numeric: true },
    { key: 'unit_price', label: 'Unit price', numeric: true },
    { key: 'gross_amount', label: 'Gross amount', numeric: true },
    { key: 'net_retail', label: 'Net retail', numeric: true },
    { key: 'tax_code', label: 'Tax code' },
    { key: 'tax_amount', label: 'Tax amount', numeric: true },
    { key: 'return_reason', label: 'Return reason' },
  ],
  Tax: [
    { key: 'tax_code', label: 'Tax code' },
    { key: 'tax_name', label: 'Tax name' },
    { key: 'rate', label: 'Tax rate', numeric: true },
    { key: 'taxable_amount', label: 'Taxable amount', numeric: true },
    { key: 'tax_amount', label: 'Tax amount', numeric: true },
  ],
  Tender: [
    { key: 'tender_type', label: 'Tender type' },
    { key: 'client_tender_code', label: 'Client tender code' },
    { key: 'amount', label: 'Amount', numeric: true },
    { key: 'reference', label: 'Reference' },
    { key: 'authorization', label: 'Authorization' },
  ],
  Discount: [
    { key: 'kind', label: 'Kind' },
    { key: 'code', label: 'Code' },
    { key: 'description', label: 'Description' },
    { key: 'amount', label: 'Amount', numeric: true },
  ],
};
const totalRealmRelationships: {
  realm: RestrictionRealm;
  label: string;
  relationship: string;
}[] = [
  {
    realm: 'Transaction',
    label: 'Transaction header',
    relationship: 'Base record: one header for each transaction.',
  },
  {
    realm: 'Line',
    label: 'Item lines',
    relationship: 'Each line belongs to one transaction; a transaction can have many lines.',
  },
  {
    realm: 'Tax',
    label: 'Tax details',
    relationship: 'Each tax row belongs to one transaction; a transaction can have many tax rows.',
  },
  {
    realm: 'Tender',
    label: 'Tender details',
    relationship: 'Each tender belongs to one transaction; a transaction can have many tenders.',
  },
  {
    realm: 'Discount',
    label: 'Discount details',
    relationship:
      'Each discount belongs to one transaction; a transaction can have many discounts.',
  },
];
const totalRealmOrder = totalRealmRelationships.map((item) => item.realm);
const totalRealmJoins = (realms: RestrictionRealm[]): TotalRealmJoin[] =>
  totalRealmOrder
    .filter(
      (realm): realm is Exclude<RestrictionRealm, 'Transaction'> =>
        realm !== 'Transaction' && realms.includes(realm)
    )
    .map((realm) => ({ parent_realm: 'Transaction', child_realm: realm }));
const realmsForTotal = (total: TotalRevision | null): RestrictionRealm[] => {
  const referenced = [
    ...(total?.parameters ?? []).map((item) => item.realm),
    ...(total?.rollups ?? []).map((item) => item.realm),
    ...(total?.restrictions ?? []).map((item) => item.realm),
  ];
  const stored = total?.realms ?? [];
  return totalRealmOrder.filter(
    (realm) => realm === 'Transaction' || stored.includes(realm) || referenced.includes(realm)
  );
};
// Fields the server owns; everything else is carried into the next revision unchanged.
const SERVER_FIELDS = [
  'id',
  'revision',
  'status',
  'updated_by',
  'updated_at',
  'submitted_by',
  'submitted_at',
  'submitted_impact_fingerprint',
  'activation_group_id',
  'approved_by',
  'approved_at',
];

const number = (v: string | number | null) =>
  v === null ? '—' : formatNumber(Number(v), { maximumFractionDigits: 2 });
const measuredValue = (v: string | number) => formatNumber(Number(v), { maximumFractionDigits: 4 });
const signed = (v: string | number) => (Number(v) > 0 ? `+${number(v)}` : number(v));
const detail = (e: any, fallback: string) => e?.response?.data?.detail ?? fallback;

function groupRevisions(revisions: TotalRevision[]): TotalGroup[] {
  const byName = new Map<string, TotalRevision[]>();
  for (const row of revisions) byName.set(row.name, [...(byName.get(row.name) ?? []), row]);
  return [...byName.entries()]
    .map(([name, rows]) => {
      const sorted = [...rows].sort((a, b) => b.revision - a.revision);
      const live = sorted.find((row) => !notLive(row)) ?? null;
      const latest = sorted[0];
      const draft = notLive(latest) ? latest : null;
      return { name, live, draft };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
}

const suggestTotalId = (name: string) =>
  name
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, '')
    .slice(0, 10);

function calculation(row: TotalRevision, references: TotalRevision[] = []) {
  if (row.calculation_basis !== 'Combined') {
    const measureParameter = row.parameters?.[0];
    if (measureParameter) {
      return `${row.aggregation} of ${measureParameter.realm}.${measureParameter.field}${row.rollups?.length ? ` · grouped by ${row.rollups.map((item) => `${item.realm}.${item.field}`).join(', ')}` : ''}`;
    }
    return `${row.aggregation} of ${row.measure.toLowerCase()}${row.rollups?.length ? ` · grouped by ${row.rollups.map((item) => `${item.realm}.${item.field}`).join(', ')}` : ''}`;
  }
  const operators = row.combined_total_operators?.length
    ? row.combined_total_operators
    : [row.combined_operator || '?'];
  if (!row.combined_total_ids?.length) return `Combined (${operators.join(' ')})`;
  const signs =
    operators.length === row.combined_total_ids.length ? operators : ['+', ...operators];
  const names = new Map(references.map((total) => [total.id, total.label || total.name]));
  return (
    row.combined_total_ids
      .map(
        (id, index) =>
          `${index > 0 || signs[0] === '-' ? `${signs[index] ?? '?'} ` : ''}${names.get(id) ?? 'Unavailable total'}`
      )
      .join(' ') +
    (row.rollups?.length
      ? ` · grouped by ${row.rollups.map((item) => `${item.realm}.${item.field}`).join(', ')}`
      : '')
  );
}

function filter(row: TotalRevision) {
  return [...row.transaction_types, row.tender_type].filter(Boolean).join(', ') || 'All records';
}

function restrictionSummary(row: TotalRevision) {
  if (!Array.isArray(row.restrictions) || row.restrictions.length === 0) return 'None';
  return (row.restrictions as Restriction[])
    .map((item) => {
      const operator = item.operator.replaceAll('_', ' ');
      const value = ['is_empty', 'not_empty'].includes(item.operator) ? '' : ` ${item.value}`;
      return `${item.realm}.${item.field} ${operator}${value}`;
    })
    .join(' AND ');
}

function dates(row: TotalRevision) {
  if (!row.start_date && !row.end_date) return 'Always';
  return `${row.start_date ?? 'Start'} to ${row.end_date ?? 'open-ended'}`;
}

function locationTraits(row: TotalRevision | null) {
  const traits = row?.location_traits;
  return Array.isArray(traits) && traits.every((trait) => typeof trait === 'string')
    ? [...traits].sort()
    : [];
}

type TotalState = 'live' | 'retired' | 'worksheet' | 'pending';
const TOTAL_STATES: [TotalState, string][] = [
  ['worksheet', 'Worksheet (draft)'],
  ['pending', 'Awaiting approval'],
  ['live', 'Live'],
  ['retired', 'Retired'],
];

/** A total matches when its text, status and level match on any of its revisions. */
function matchesSearch(
  group: TotalGroup,
  revisions: TotalRevision[],
  search: string,
  state: TotalState | '',
  level: string
) {
  const needle = search.trim().toLowerCase();
  const rows = revisions.filter((row) => row.name === group.name);
  if (
    needle &&
    !rows.some((row) =>
      [row.name, row.label, row.short_code, row.total_id, row.description, row.display_description]
        .filter(Boolean)
        .some((text) => String(text).toLowerCase().includes(needle))
    )
  )
    return false;
  if (level && !rows.some((row) => row.level === level)) return false;
  if (!state) return true;
  return {
    worksheet: group.draft?.status === DRAFT,
    pending: group.draft?.status === PENDING,
    live: !!group.live?.active,
    retired: !!group.live && !group.live.active,
  }[state];
}

export function TotalDefinitions({
  revisions,
  onChanged,
  locationTraitOptions = [],
}: {
  revisions: TotalRevision[];
  onChanged: () => Promise<void>;
  locationTraitOptions?: string[];
}) {
  const toast = useToast();
  const { me } = useMe();
  const groups = useMemo(() => groupRevisions(revisions), [revisions]);
  const [search, setSearch] = useState('');
  const [stateFilter, setStateFilter] = useState<TotalState | ''>('');
  const [levelFilter, setLevelFilter] = useState('');
  const visibleGroups = useMemo(
    () =>
      groups.filter((group) => matchesSearch(group, revisions, search, stateFilter, levelFilter)),
    [groups, revisions, search, stateFilter, levelFilter]
  );
  const filtering = Boolean(search.trim() || stateFilter || levelFilter);
  const totalsById = revisions;
  const canEdit = me?.role === 'finance';
  const canReview = me?.role === 'finance' || me?.role === 'it';
  const [openName, setOpenName] = useState<string | null>(null);
  const [groupReviewId, setGroupReviewId] = useState<string | null>(null);
  const [groupReviewOpen, setGroupReviewOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [packageError, setPackageError] = useState<string | null>(null);
  const [packagePreview, setPackagePreview] = useState<{
    fileName: string;
    bundle: Record<string, unknown>;
    result: {
      valid: boolean;
      preview_token: string | null;
      errors: { row: number; message: string }[];
      counts: { worksheets: number; skipped_protected: number };
      definitions: {
        row: number;
        name: string;
        source_revision: number;
        target_revision: number;
        action: string;
      }[];
    };
  } | null>(null);
  const [importing, setImporting] = useState(false);
  const packageInput = useRef<HTMLInputElement>(null);
  const open = groups.find((group) => group.name === openName) ?? null;
  const drafts = groups.filter((group) => group.draft?.status === DRAFT).length;
  const worksheetDrafts = groups.flatMap((group) =>
    group.draft?.status === DRAFT ? [group.draft] : []
  );
  const availableTotals = groups.flatMap((group) => [
    ...(group.live?.active ? [group.live] : []),
    ...(group.draft?.status === DRAFT && group.draft.active ? [group.draft] : []),
  ]);
  const awaiting = groups.filter((group) => group.draft?.status === PENDING).length;

  const downloadDefinitionPackage = async () => {
    setExporting(true);
    setPackageError(null);
    try {
      const { data } = await api.get('/api/total-definitions/package');
      const date = new Date().toISOString().slice(0, 10);
      downloadBlob(
        `audit-total-definitions-${date}.json`,
        new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' })
      );
      toast('Total definition snapshot downloaded.', 'success');
    } catch {
      setPackageError('Could not download total definitions.');
    } finally {
      setExporting(false);
    }
  };

  const previewDefinitionPackage = async (file?: File) => {
    if (!file) return;
    setImporting(true);
    setPackageError(null);
    setPackagePreview(null);
    try {
      if (file.size > 2_000_000) throw new Error('Snapshots must be smaller than 2 MB.');
      const bundle = JSON.parse(await file.text()) as Record<string, unknown>;
      const { data } = await api.post('/api/total-definitions/package/preview', bundle);
      setPackagePreview({ fileName: file.name, bundle, result: data });
    } catch (cause) {
      setPackageError(
        cause instanceof SyntaxError
          ? 'The selected file is not valid JSON.'
          : cause instanceof Error && !('response' in cause)
            ? cause.message
            : apiError(cause, 'Could not preview this total definition snapshot.')
      );
    } finally {
      setImporting(false);
      if (packageInput.current) packageInput.current.value = '';
    }
  };

  const applyDefinitionPackage = async () => {
    if (!packagePreview?.result.valid || !packagePreview.result.preview_token) return;
    setImporting(true);
    setPackageError(null);
    try {
      const { data } = await api.post('/api/total-definitions/package/apply', {
        ...packagePreview.bundle,
        preview_token: packagePreview.result.preview_token,
      });
      setPackagePreview(null);
      await onChanged();
      toast(`Imported ${data.imported.length} total worksheet(s).`, 'success');
    } catch (cause) {
      setPackageError(
        apiError(cause, 'Could not import this snapshot. Preview it again and retry.')
      );
    } finally {
      setImporting(false);
    }
  };

  return (
    <Card title="Audit total definitions">
      {packageError && (
        <Alert tone="error" onDismiss={() => setPackageError(null)}>
          {packageError}
        </Alert>
      )}
      <p>
        Live revisions are calculated during Store Day re-totaling. A change is saved as a draft and
        only goes live after its impact on store days is previewed, submitted, and approved by a
        second Finance user.
      </p>
      <div className="cluster mt-sm">
        {canEdit && (
          <Button size="sm" variant="primary" onClick={() => setCreating(true)}>
            New total
          </Button>
        )}
        {canReview && (
          <Button
            size="sm"
            variant="secondary"
            disabled={!revisions.length || exporting}
            onClick={() => void downloadDefinitionPackage()}
          >
            {exporting ? 'Preparing snapshot…' : 'Download all revisions'}
          </Button>
        )}
        {canReview && worksheetDrafts.length >= 2 && (
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setGroupReviewId(null);
              setGroupReviewOpen(true);
            }}
          >
            Review related drafts together
          </Button>
        )}
        {canReview && (
          <Button
            size="sm"
            variant="secondary"
            disabled={importing}
            onClick={() => packageInput.current?.click()}
          >
            {importing ? 'Preparing import…' : 'Import snapshot'}
          </Button>
        )}
        <input
          ref={packageInput}
          type="file"
          accept=".json,application/json"
          className="sr-only"
          aria-label="Choose an audit total definitions snapshot"
          onChange={(event) => void previewDefinitionPackage(event.currentTarget.files?.[0])}
        />
        {drafts > 0 && (
          <span className="page-sub">
            {drafts} draft{drafts === 1 ? '' : 's'} waiting to be previewed and submitted.
          </span>
        )}
        {awaiting > 0 && <span className="page-sub">{awaiting} awaiting a second approver.</span>}
      </div>
      {packagePreview && (
        <div className="stack-sm mt-md">
          <h3>Import preview: {packagePreview.fileName}</h3>
          <p>
            {packagePreview.result.counts.worksheets} worksheet(s) will be created.{' '}
            {packagePreview.result.counts.skipped_protected} system-required definition(s) will be
            skipped. All imported totals remain inactive until reviewed and approved.
          </p>
          {packagePreview.result.errors.length > 0 && (
            <Alert tone="error">
              {packagePreview.result.errors.map((item) => (
                <div key={`${item.row}-${item.message}`}>
                  Row {item.row}: {item.message}
                </div>
              ))}
            </Alert>
          )}
          {packagePreview.result.definitions.length > 0 && (
            <DataTable
              rows={packagePreview.result.definitions}
              rowKey={(row) => `${row.row}-${row.name}`}
              columns={[
                { key: 'name', header: 'Total', primary: true, render: (row) => row.name },
                {
                  key: 'revision',
                  header: 'Revisions',
                  render: (row) => `${row.source_revision} → ${row.target_revision}`,
                },
                { key: 'action', header: 'Action', render: (row) => row.action },
              ]}
            />
          )}
          <div className="cluster">
            <Button
              size="sm"
              variant="primary"
              disabled={!packagePreview.result.valid || importing || !canEdit}
              onClick={() => void applyDefinitionPackage()}
            >
              {importing ? 'Importing…' : 'Create worksheets'}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={importing}
              onClick={() => setPackagePreview(null)}
            >
              Cancel
            </Button>
            {!canEdit && (
              <span className="page-sub">Finance role is required to create worksheets.</span>
            )}
          </div>
        </div>
      )}
      <div className="mt-md">
        <Toolbar count={`${visibleGroups.length} of ${groups.length} totals`}>
          <FilterField label="Search">
            <input
              type="search"
              placeholder="Name, Total ID or description"
              aria-label="Search totals"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </FilterField>
          <FilterField label="Status">
            <select
              aria-label="Filter by status"
              value={stateFilter}
              onChange={(e) => setStateFilter(e.target.value as TotalState | '')}
            >
              <option value="">All</option>
              {TOTAL_STATES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Level">
            <select
              aria-label="Filter by balancing level"
              value={levelFilter}
              onChange={(e) => setLevelFilter(e.target.value)}
            >
              <option value="">All</option>
              {LEVELS.map((level) => (
                <option key={level} value={level}>
                  {level}
                </option>
              ))}
            </select>
          </FilterField>
          {filtering && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setSearch('');
                setStateFilter('');
                setLevelFilter('');
              }}
            >
              Clear
            </Button>
          )}
        </Toolbar>
        <DataTable
          className="total-definitions-table"
          rows={visibleGroups}
          rowKey={(group) => group.name}
          onRowClick={(group) => setOpenName(group.name)}
          emptyTitle={filtering ? 'No totals match this search.' : 'No totals defined.'}
          columns={[
            {
              key: 'name',
              header: 'Total',
              primary: true,
              width: '20%',
              render: (g) => (
                <span className="audit-control-cell">
                  <strong>{(g.draft ?? g.live)!.label || g.name}</strong>
                  {(g.draft ?? g.live)!.display_description && (
                    <small>{(g.draft ?? g.live)!.display_description}</small>
                  )}
                  <small>
                    {(g.draft ?? g.live)!.short_code && (g.draft ?? g.live)!.short_code !== g.name
                      ? `${(g.draft ?? g.live)!.short_code} · `
                      : ''}
                    Total ID {(g.draft ?? g.live)!.total_id || '—'}
                  </small>
                </span>
              ),
            },
            {
              key: 'calculation_source',
              header: 'Calculation and source',
              width: '26%',
              render: (g) => (
                <span className="audit-control-cell">
                  <strong>{calculation((g.draft ?? g.live)!, totalsById)}</strong>
                  <small>Source {sourceLabel((g.draft ?? g.live)!.source_system) || 'Any'}</small>
                </span>
              ),
            },
            {
              key: 'scope',
              header: 'Scope',
              width: '17%',
              render: (g) => {
                const count = Array.isArray((g.draft ?? g.live)!.restrictions)
                  ? ((g.draft ?? g.live)!.restrictions as unknown[]).length
                  : 0;
                return (
                  <span className="audit-control-cell">
                    <strong>{(g.draft ?? g.live)!.level}</strong>
                    <small>
                      {count ? `${count} condition${count === 1 ? '' : 's'}` : 'No restrictions'}
                    </small>
                  </span>
                );
              },
            },
            {
              key: 'usage',
              header: 'Usage',
              width: '22%',
              render: (g) => {
                const total = (g.draft ?? g.live)!;
                const usages = total.usages ?? [];
                const reports = total.report_usages ?? [];
                const reportNames = reports.map((usage) =>
                  usage === 'flash_totals' ? 'Flash Totals' : 'Flash Sales YTD'
                );
                return usages.length ? (
                  <span className="audit-control-cell">
                    <strong>
                      {usages.length} export destination{usages.length === 1 ? '' : 's'}
                    </strong>
                    <small>
                      Flash reports {reportNames.length ? reportNames.join(', ') : 'None'}
                    </small>
                  </span>
                ) : (
                  <span className="audit-control-cell">
                    <strong>All export destinations</strong>
                    <small>
                      Flash reports {reportNames.length ? reportNames.join(', ') : 'None'}
                    </small>
                  </span>
                );
              },
            },
            {
              key: 'state',
              header: 'Revision',
              width: '15%',
              nowrap: true,
              render: (g) => (
                <span className="cluster">
                  {g.live ? (
                    <Badge size="sm" variant={g.live.active ? 'success' : 'secondary'}>
                      {g.live.active ? 'Live' : 'Retired'} r{g.live.revision}
                    </Badge>
                  ) : (
                    <Badge size="sm" variant="secondary">
                      Not live
                    </Badge>
                  )}
                  {g.draft && (
                    <Badge size="sm" variant="warning">
                      {g.draft.status === PENDING ? 'Awaiting approval' : 'Draft'} r
                      {g.draft.revision}
                    </Badge>
                  )}
                </span>
              ),
            },
          ]}
        />
      </div>
      {open && (
        <TotalDrawer
          key={open.name}
          group={open}
          availableTotals={availableTotals}
          locationTraitOptions={locationTraitOptions}
          onClose={() => setOpenName(null)}
          onChanged={onChanged}
          onReviewGroup={(id) => {
            setGroupReviewId(id);
            setGroupReviewOpen(true);
          }}
        />
      )}
      {groupReviewOpen && (
        <ActivationGroupReview
          groupId={groupReviewId ?? undefined}
          worksheetDrafts={worksheetDrafts}
          onClose={() => setGroupReviewOpen(false)}
          onChanged={onChanged}
        />
      )}
      {creating && (
        <Drawer title="New total" onClose={() => setCreating(false)}>
          <DraftForm
            base={null}
            availableTotals={availableTotals}
            locationTraitOptions={locationTraitOptions}
            onCancel={() => setCreating(false)}
            onSaved={async (saved) => {
              await onChanged();
              setCreating(false);
              setOpenName(saved.name);
            }}
          />
        </Drawer>
      )}
    </Card>
  );
}

function TotalDrawer({
  group,
  availableTotals,
  locationTraitOptions,
  onClose,
  onChanged,
  onReviewGroup,
}: {
  group: TotalGroup;
  availableTotals: TotalRevision[];
  locationTraitOptions: string[];
  onClose: () => void;
  onChanged: () => Promise<void>;
  onReviewGroup: (id: string) => void;
}) {
  const toast = useToast();
  const { me } = useMe();
  const canEdit = me?.role === 'finance';
  const canReview = me?.role === 'finance' || me?.role === 'it';
  const [editing, setEditing] = useState(false);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [busy, setBusy] = useState<
    'preview' | 'submit' | 'activate' | 'return' | 'delete' | 'retire' | null
  >(null);
  const [error, setError] = useState<string | null>(null);
  const [returnReason, setReturnReason] = useState('');
  const [testStore, setTestStore] = useState('');
  const [testDate, setTestDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [calculationPreview, setCalculationPreview] = useState<CalculationPreview | null>(null);
  const [calculationBusy, setCalculationBusy] = useState(false);
  const [calculationError, setCalculationError] = useState<string | null>(null);
  const draft = group.draft;
  const previewTarget = draft ?? group.live;
  const pending = draft?.status === PENDING;
  const activationGroupId = draft?.activation_group_id;
  // The approver must be someone other than the editor and the submitter.
  const ownSubmission =
    canEdit &&
    pending &&
    !!me?.user &&
    (me.user === draft?.submitted_by || me.user === draft?.updated_by);
  // A preview only authorises the draft it was run for.
  const preview = impact && draft && impact.definition_id === draft.id ? impact : null;
  const moved = pending && !!preview && preview.fingerprint !== draft?.submitted_impact_fingerprint;

  const runPreview = async () => {
    if (!draft) return;
    setBusy('preview');
    setError(null);
    try {
      const { data } = await api.post<Impact>(`/api/total-definitions/${draft.id}/impact`);
      setImpact(data);
    } catch (e) {
      setError(detail(e, 'Could not preview the impact.'));
    } finally {
      setBusy(null);
    }
  };

  const runCalculationPreview = async () => {
    if (!previewTarget || !testStore || !testDate) return;
    setCalculationBusy(true);
    setCalculationError(null);
    setCalculationPreview(null);
    try {
      const { data } = await api.get<CalculationPreview>(
        `/api/total-definitions/${previewTarget.id}/preview`,
        { params: { store_id: testStore, business_date: testDate } }
      );
      setCalculationPreview(data);
    } catch (cause) {
      setCalculationError(
        detail(cause, 'Could not calculate this total for the selected Store Day.')
      );
    } finally {
      setCalculationBusy(false);
    }
  };

  const decide = async (
    step: 'submit' | 'activate',
    done: string,
    failed: string
  ): Promise<void> => {
    if (!draft || !preview) return;
    setBusy(step);
    setError(null);
    try {
      await api.post(`/api/total-definitions/${draft.id}/${step}`, {
        impact_fingerprint: preview.fingerprint,
      });
      setImpact(null);
      await onChanged();
      toast(done, 'success');
    } catch (e: any) {
      // A changed impact makes the reviewed preview worthless; make the user look again.
      if (e?.response?.status === 409) setImpact(null);
      setError(detail(e, failed));
    } finally {
      setBusy(null);
    }
  };

  const deleteWorksheet = async () => {
    if (!draft || draft.status !== DRAFT) return;
    if (
      !window.confirm(
        `Delete worksheet r${draft.revision} of ${group.name}? It stays in the revision history.`
      )
    )
      return;
    setBusy('delete');
    setError(null);
    try {
      await api.delete(`/api/total-definitions/${draft.id}`);
      setImpact(null);
      await onChanged();
      toast(`${group.name} worksheet r${draft.revision} was deleted.`, 'success');
    } catch (e) {
      setError(detail(e, 'Could not delete the worksheet.'));
    } finally {
      setBusy(null);
    }
  };

  // Retiring is a change like any other: a draft that clears "In use", then the usual impact
  // preview, submission and second approval.
  const retire = async () => {
    const live = group.live;
    if (!live || draft) return;
    setBusy('retire');
    setError(null);
    try {
      const carried = Object.fromEntries(
        Object.entries(live).filter(([key]) => !SERVER_FIELDS.includes(key))
      );
      await api.put(`/api/total-definitions/${live.id}`, {
        ...carried,
        active: false,
        status: DRAFT,
      });
      setImpact(null);
      await onChanged();
      toast(
        `A retire draft for ${group.name} was saved. Preview its impact and submit it.`,
        'success'
      );
    } catch (e) {
      setError(detail(e, 'Could not start retiring this total.'));
    } finally {
      setBusy(null);
    }
  };

  const sendBack = async () => {
    if (!draft) return;
    setBusy('return');
    setError(null);
    try {
      await api.post(`/api/total-definitions/${draft.id}/return`, { rationale: returnReason });
      setImpact(null);
      setReturnReason('');
      await onChanged();
      toast(`${group.name} revision ${draft.revision} was returned to draft.`, 'success');
    } catch (e) {
      setError(detail(e, 'Could not return the submission.'));
    } finally {
      setBusy(null);
    }
  };

  if (editing) {
    return (
      <Drawer
        title={draft ? `Edit draft of ${group.name}` : `New draft of ${group.name}`}
        onClose={onClose}
      >
        <DraftForm
          base={draft ?? group.live}
          availableTotals={availableTotals}
          locationTraitOptions={locationTraitOptions}
          onCancel={() => setEditing(false)}
          onSaved={async () => {
            setImpact(null);
            setCalculationPreview(null);
            await onChanged();
            setEditing(false);
          }}
        />
      </Drawer>
    );
  }

  const shown = draft ?? group.live;
  return (
    <Drawer
      title={
        shown?.label && shown.label !== group.name
          ? `${shown.label} (${shown.short_code || group.name})`
          : group.name
      }
      onClose={onClose}
      footer={
        <div className="cluster">
          {canEdit && (
            <Button size="sm" onClick={() => setEditing(true)}>
              {pending ? 'Revise' : draft ? 'Edit draft' : 'Start a draft'}
            </Button>
          )}
          {canEdit && draft?.status === DRAFT && (
            <Button
              size="sm"
              variant="secondary"
              disabled={busy !== null}
              onClick={() => void deleteWorksheet()}
            >
              {busy === 'delete' ? 'Deleting…' : 'Delete worksheet'}
            </Button>
          )}
          {canEdit && !draft && group.live?.active && !group.live.required_by_system && (
            <Button
              size="sm"
              variant="secondary"
              disabled={busy !== null}
              onClick={() => void retire()}
            >
              {busy === 'retire' ? 'Starting…' : 'Retire this total'}
            </Button>
          )}
          {draft && canReview && (
            <>
              {pending && activationGroupId ? (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => onReviewGroup(activationGroupId)}
                >
                  Review activation group
                </Button>
              ) : (
                <Button size="sm" disabled={busy !== null} onClick={() => void runPreview()}>
                  {busy === 'preview'
                    ? 'Previewing…'
                    : preview
                      ? 'Preview again'
                      : 'Preview impact'}
                </Button>
              )}
              {pending && !activationGroupId && !ownSubmission && canEdit ? (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!preview || moved || busy !== null || preview.summary.errors > 0}
                  onClick={() =>
                    void decide(
                      'activate',
                      `${group.name} revision ${draft.revision} is live.`,
                      'Could not approve the submission.'
                    )
                  }
                >
                  {busy === 'activate' ? 'Approving…' : `Approve & activate r${draft.revision}`}
                </Button>
              ) : !pending && canEdit ? (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!preview || busy !== null || preview.summary.errors > 0}
                  onClick={() =>
                    void decide(
                      'submit',
                      `${group.name} revision ${draft.revision} is waiting for a second approver.`,
                      'Could not submit the draft.'
                    )
                  }
                >
                  {busy === 'submit' ? 'Submitting…' : `Submit r${draft.revision} for approval`}
                </Button>
              ) : null}
            </>
          )}
        </div>
      }
    >
      <div className="stack">
        {error && (
          <Alert tone="error" onDismiss={() => setError(null)}>
            {error}
          </Alert>
        )}
        {draft && (
          <RevisionSummary
            title={`${pending ? 'Submitted' : 'Draft'} r${draft.revision}`}
            row={draft}
            compare={group.live}
            references={availableTotals}
          />
        )}
        <RevisionSummary
          title={group.live ? `Live r${group.live.revision}` : 'Not live yet'}
          row={group.live}
          references={availableTotals}
        />
        {previewTarget && canReview && (
          <section className="stack stack-sm">
            <h3>Test calculation</h3>
            <p className="hint">
              Read-only calculation using current Store Day data and this saved revision. Save the
              worksheet first if you have changed its fields.
            </p>
            {calculationError && (
              <Alert tone="error" onDismiss={() => setCalculationError(null)}>
                {calculationError}
              </Alert>
            )}
            <div className="form-row">
              <FilterField label="Store">
                <StoreSelect
                  value={testStore}
                  label="Test store"
                  onChange={(value) => {
                    setTestStore(value);
                    setCalculationPreview(null);
                  }}
                />
              </FilterField>
              <Field label="Business date">
                <input
                  type="date"
                  value={testDate}
                  onChange={(event) => {
                    setTestDate(event.target.value);
                    setCalculationPreview(null);
                  }}
                />
              </Field>
              <Button
                size="sm"
                disabled={calculationBusy || !testStore || !testDate}
                onClick={() => void runCalculationPreview()}
              >
                {calculationBusy ? 'Calculating…' : 'Calculate total'}
              </Button>
            </div>
            {calculationPreview && (
              <>
                <MetricGrid>
                  <MetricTile
                    label="Calculated value"
                    value={
                      calculationPreview.currency
                        ? money(calculationPreview.value, calculationPreview.currency)
                        : measuredValue(calculationPreview.value)
                    }
                  />
                  <MetricTile
                    label="Records counted"
                    value={formatNumber(calculationPreview.record_count ?? 0)}
                  />
                  <MetricTile
                    label="Revision"
                    value={`r${calculationPreview.definition.revision}`}
                  />
                </MetricGrid>
                <DataTable
                  columns={
                    [
                      {
                        key: 'dimension',
                        header: previewTarget.level === 'Store' ? 'Total' : previewTarget.level,
                        primary: true,
                        render: (row) => row.dimension ?? 'Whole store',
                      },
                      {
                        key: 'rollup_key',
                        header: 'Roll-up group',
                        render: (row) => {
                          if (!row.rollup_key) return '—';
                          try {
                            return (JSON.parse(row.rollup_key) as [string, string, unknown][])
                              .map(([realm, field, value]) => `${realm}.${field}: ${value ?? '—'}`)
                              .join(' · ');
                          } catch {
                            return row.rollup_key;
                          }
                        },
                      },
                      {
                        key: 'value',
                        header: 'Value',
                        numeric: true,
                        render: (row) =>
                          calculationPreview.currency
                            ? money(row.value, calculationPreview.currency)
                            : measuredValue(row.value),
                      },
                    ] satisfies Column<CalculationPreview['dimensions'][number]>[]
                  }
                  rows={calculationPreview.dimensions}
                  rowKey={(row) => `${row.dimension ?? 'store'}|${row.rollup_key ?? ''}`}
                  emptyTitle="No matching records"
                  emptyHint="The selected filters produced no parameter values for this Store Day."
                />
              </>
            )}
          </section>
        )}
        {pending && activationGroupId && (
          <Alert tone="info">
            This worksheet is part of a related total activation group. Review and approve or return
            every member together so combined formulas stay on matching revisions.
          </Alert>
        )}
        {pending && !activationGroupId && (
          <Alert tone={ownSubmission ? 'info' : 'warning'}>
            Submitted by {draft?.submitted_by ?? 'someone'}
            {draft?.submitted_at ? ` on ${formatDateTime(draft.submitted_at)}` : ''}.{' '}
            {ownSubmission
              ? 'Another Finance user must review the impact and approve it.'
              : 'Preview the impact; you can approve it only if it is unchanged since submission.'}
          </Alert>
        )}
        {moved && (
          <Alert tone="error">
            The impact has changed since this was submitted. Return it so the editor can review the
            new impact and submit again.
          </Alert>
        )}
        {pending && !activationGroupId && !ownSubmission && canEdit && (
          <div className="form-row">
            <div className="grow">
              <Field label="Return to draft">
                <input
                  value={returnReason}
                  onChange={(e) => setReturnReason(e.target.value)}
                  placeholder="Why it is not ready"
                />
              </Field>
            </div>
            <Button
              size="sm"
              disabled={busy !== null || !returnReason.trim()}
              onClick={() => void sendBack()}
            >
              {busy === 'return' ? 'Returning…' : 'Return'}
            </Button>
          </div>
        )}
        {draft && !preview && canReview && !activationGroupId && (
          <p className="hint">
            {pending && ownSubmission
              ? 'Preview the current impact for your submitted revision. Another Finance user must approve it.'
              : `Preview the impact to see every store day this ${pending ? 'submission' : 'draft'} would change. ${pending ? 'Approval' : 'Submission'} stays disabled until you have.`}
          </p>
        )}
        {preview && <ImpactReport impact={preview} />}
      </div>
    </Drawer>
  );
}

type ActivationGroupInfo = {
  id: string;
  status: string;
  member_definition_ids: string[];
  impact_fingerprint: string;
  submitted_by: string;
  definitions: TotalRevision[];
};

function ActivationGroupReview({
  groupId,
  worksheetDrafts,
  onClose,
  onChanged,
}: {
  groupId?: string;
  worksheetDrafts: TotalRevision[];
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { me } = useMe();
  const toast = useToast();
  const canEdit = me?.role === 'finance';
  const canReview = canEdit || me?.role === 'it';
  const [selectedIds, setSelectedIds] = useState<string[]>(() =>
    worksheetDrafts.map((draft) => draft.id)
  );
  const [group, setGroup] = useState<ActivationGroupInfo | null>(null);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [returnReason, setReturnReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pending = group?.status === PENDING;
  const members = pending ? (group?.definitions ?? []) : worksheetDrafts;
  const ownSubmission =
    canEdit &&
    !!me?.user &&
    (group?.submitted_by === me.user || members.some((draft) => draft.updated_by === me.user));

  useEffect(() => {
    if (!groupId) {
      setSelectedIds(worksheetDrafts.map((draft) => draft.id));
      return;
    }
    let mounted = true;
    api
      .get<ActivationGroupInfo>(`/api/total-definitions/activation-groups/${groupId}`)
      .then(({ data }) => {
        if (mounted) {
          setGroup(data);
          setSelectedIds(data.member_definition_ids);
        }
      })
      .catch((cause) => {
        if (mounted) setError(detail(cause, 'Could not load this activation group.'));
      });
    return () => {
      mounted = false;
    };
  }, [groupId, worksheetDrafts]);

  const runPreview = async () => {
    if (selectedIds.length < 2) return;
    setBusy(true);
    setError(null);
    try {
      const { data } = await api.post<Impact>(
        '/api/total-definitions/activation-groups/preview-impact',
        { definition_ids: selectedIds }
      );
      setImpact(data);
    } catch (cause) {
      setImpact(null);
      setError(detail(cause, 'Could not preview these total revisions together.'));
    } finally {
      setBusy(false);
    }
  };

  const submit = async () => {
    if (!impact || impact.summary.errors > 0 || selectedIds.length < 2) return;
    setBusy(true);
    setError(null);
    try {
      await api.post('/api/total-definitions/activation-groups/submit', {
        definition_ids: selectedIds,
        impact_fingerprint: impact.fingerprint,
      });
      await onChanged();
      toast('Related total revisions submitted for approval.', 'success');
      onClose();
    } catch (cause) {
      if ((cause as { response?: { status?: number } })?.response?.status === 409) setImpact(null);
      setError(detail(cause, 'Could not submit these total revisions.'));
    } finally {
      setBusy(false);
    }
  };

  const approve = async () => {
    if (!group || !impact || ownSubmission || impact.summary.errors > 0) return;
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/total-definitions/activation-groups/${group.id}/activate`, {
        impact_fingerprint: impact.fingerprint,
      });
      await onChanged();
      toast('Related total revisions activated together.', 'success');
      onClose();
    } catch (cause) {
      if ((cause as { response?: { status?: number } })?.response?.status === 409) setImpact(null);
      setError(detail(cause, 'Could not approve the activation group.'));
    } finally {
      setBusy(false);
    }
  };

  const returnGroup = async () => {
    if (!group || !returnReason.trim() || ownSubmission) return;
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/total-definitions/activation-groups/${group.id}/return`, {
        rationale: returnReason,
      });
      await onChanged();
      toast('The related total revisions were returned together.', 'success');
      onClose();
    } catch (cause) {
      setError(detail(cause, 'Could not return this activation group.'));
    } finally {
      setBusy(false);
    }
  };

  const selection = (
    <fieldset className="stack stack-sm" disabled={pending}>
      <legend>Drafts in this activation</legend>
      {members.map((draft) => (
        <label className="cluster" key={draft.id}>
          <input
            type="checkbox"
            checked={selectedIds.includes(draft.id)}
            onChange={(event) => {
              setImpact(null);
              setSelectedIds((current) =>
                event.target.checked
                  ? [...current, draft.id]
                  : current.filter((id) => id !== draft.id)
              );
            }}
          />
          {draft.name} · r{draft.revision}
          {draft.calculation_basis === 'Combined' && ' · combined'}
        </label>
      ))}
      <p className="hint">
        Include related revisions whose combined-total references must move together. The selected
        worksheets are previewed as one configuration and activated atomically after a second
        Finance user approves them.
      </p>
    </fieldset>
  );

  return (
    <Drawer
      title={pending ? 'Review total activation group' : 'Review related total drafts together'}
      onClose={onClose}
      footer={
        <div className="cluster">
          <Button
            size="sm"
            variant="secondary"
            disabled={busy || !canReview || selectedIds.length < 2}
            onClick={() => void runPreview()}
          >
            {busy ? 'Working…' : impact ? 'Preview again' : 'Preview group impact'}
          </Button>
          {!groupId && canEdit && (
            <Button
              size="sm"
              variant="primary"
              disabled={!impact || impact.summary.errors > 0 || busy}
              onClick={() => void submit()}
            >
              Submit selected drafts together
            </Button>
          )}
          {pending && canEdit && !ownSubmission && (
            <>
              <Button
                size="sm"
                variant="primary"
                disabled={!impact || impact.summary.errors > 0 || busy}
                onClick={() => void approve()}
              >
                Approve & activate group
              </Button>
              <Field label="Reason to return the group">
                <input
                  value={returnReason}
                  maxLength={2000}
                  onChange={(event) => setReturnReason(event.target.value)}
                  placeholder="Why the related revisions are not ready"
                />
              </Field>
              <Button
                size="sm"
                disabled={!returnReason.trim() || busy}
                onClick={() => void returnGroup()}
              >
                Return entire group
              </Button>
            </>
          )}
          {pending && ownSubmission && (
            <span className="page-sub">A different Finance user must review this group.</span>
          )}
        </div>
      }
    >
      <div className="stack">
        {error && <Alert tone="error">{error}</Alert>}
        {groupId && !group && !error && <p className="hint">Loading activation group…</p>}
        {group && group.status !== PENDING && (
          <Alert tone="warning">
            This group is {group.status.toLowerCase()} and cannot be changed.
          </Alert>
        )}
        {selection}
        {impact && <ImpactReport impact={impact} />}
        {impact && impact.summary.errors > 0 && (
          <Alert tone="error">
            Fix the combined-total calculation errors before submitting or approving this group.
          </Alert>
        )}
      </div>
    </Drawer>
  );
}

function RevisionSummary({
  title,
  row,
  compare,
  references,
}: {
  title: string;
  row: TotalRevision | null;
  compare?: TotalRevision | null;
  references: TotalRevision[];
}) {
  if (!row) {
    return (
      <section>
        <h3>{title}</h3>
        <p className="hint">This total has never been activated, so no store day uses it.</p>
      </section>
    );
  }
  const items: [string, (r: TotalRevision) => string][] = [
    ['Total ID', (r) => r.total_id || '—'],
    ['Calculation', (r) => calculation(r, references)],
    ['Total type', (r) => r.category || 'Miscellaneous'],
    ['Reporting category', (r) => r.reporting_category || 'Miscellaneous'],
    ['Display group', (r) => String(r.display_group ?? 0)],
    ['POS value declared', (r) => (r.corresponds_to_rtlog ? 'Yes' : 'No')],
    ['Store reported entry allowed', (r) => (r.store_override_allowed ? 'Yes' : 'No')],
    ['HQ reported entry allowed', (r) => (r.hq_override_allowed ? 'Yes' : 'No')],
    ['System calculated', (r) => (r.system_calculated === false ? 'No' : 'Yes')],
    ['System required', (r) => (r.required_by_system ? 'Yes' : 'No')],
    [
      'Over/Short group',
      (r) =>
        r.category === 'Over/Short'
          ? `${r.over_short_group ?? 'Missing group'} · ${r.over_short_operator ?? 'Missing operator'}`
          : 'Not part of Over/Short',
    ],
    ['Source', (r) => sourceLabel(r.source_system) || 'Any'],
    ['Records', filter],
    ['Store location traits', (r) => locationTraits(r).join(', ') || 'All stores'],
    ['Dataset restrictions', restrictionSummary],
    ['Level', (r) => r.level],
    ['Effective', dates],
    ['In use', (r) => (r.active ? 'Yes' : 'No, retired')],
  ];
  return (
    <section>
      <h3>{title}</h3>
      {row.description && <p>{row.description}</p>}
      <dl className="kv">
        {items.map(([label, value]) => {
          const changed = compare && value(compare) !== value(row);
          return (
            <div key={label} style={{ display: 'contents' }}>
              <dt>{label}</dt>
              <dd>
                {value(row)}
                {changed && (
                  <>
                    {' '}
                    <Badge size="sm" variant="info">
                      was {value(compare)}
                    </Badge>
                  </>
                )}
              </dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}

function ImpactReport({ impact }: { impact: Impact }) {
  const [showAll, setShowAll] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const { summary } = impact;
  const key = (row: ImpactRow) => `${row.store_id}|${row.business_date}`;
  const overShortChanged = (row: ImpactRow) => {
    const current = row.current_over_short;
    const proposed = row.proposed_over_short;
    if (!current || !proposed) return current !== proposed;
    return (
      Number(current.accountable) !== Number(proposed.accountable) ||
      Number(current.accounted) !== Number(proposed.accounted) ||
      Number(current.variance) !== Number(proposed.variance) ||
      current.missing_accounted_for !== proposed.missing_accounted_for
    );
  };
  const hasDetail = (row: ImpactRow) =>
    Boolean(
      row.proposed_error ||
      row.changed_totals.length ||
      row.rule_changes.length ||
      overShortChanged(row)
    );
  const changed = (row: ImpactRow) =>
    Number(row.change) !== 0 ||
    (row.draft_changes?.some((change) => Number(change.current) !== Number(change.proposed)) ??
      false) ||
    row.changed_totals.length > 0 ||
    row.rule_changes.length > 0 ||
    overShortChanged(row) ||
    row.proposed_error !== row.current_error;
  const rows = impact.rows
    .filter((row) => showAll || changed(row))
    .sort((a, b) => Math.abs(Number(b.change)) - Math.abs(Number(a.change)));
  const hasUnresolvedCombinedReference = impact.rows.some((row) =>
    /combined total .* references an inactive or ineffective revision/i.test(
      row.proposed_error ?? ''
    )
  );
  const range = impact.date_range;

  return (
    <section className="stack stack-sm">
      <h3>
        {impact.definitions && impact.definitions.length > 1
          ? `Impact of activating ${impact.definitions.length} total revisions together`
          : `Impact of activating r${impact.revision}`}
      </h3>
      <p className="page-sub">
        Store days from {range.start ?? 'the first'} to {range.end ?? 'the latest'}
        {impact.replaces_revision ? `, compared with live r${impact.replaces_revision}` : ''}. Both
        sides are recalculated from the same transactions.
      </p>
      {impact.truncated && (
        <Alert tone="warning">
          Only the first {impact.limit} store days are shown. The change reaches further than this
          preview.
        </Alert>
      )}
      {summary.errors > 0 && (
        <Alert tone="error">
          {summary.errors} store day{summary.errors === 1 ? '' : 's'} would fail to calculate. Fix
          the draft before activating it.
        </Alert>
      )}
      {hasUnresolvedCombinedReference && (
        <Alert tone="warning">
          A combined total still points to the old revision. Create a worksheet for that combined
          total, select this draft as its operand, then review both drafts together.
        </Alert>
      )}
      <MetricGrid>
        <MetricTile
          label="Store days changed"
          value={`${summary.changed} of ${summary.store_days}`}
        />
        <MetricTile label="Net change" value={signed(summary.net_change)} />
        <MetricTile label="Closed days hit" value={summary.closed} />
        <MetricTile label="Days to re-total" value={summary.would_go_stale} />
        <MetricTile label="Closure requests voided" value={summary.closure_requests_superseded} />
        <MetricTile label="Rules newly breached" value={summary.rules_newly_breached} />
        <MetricTile label="Rules cleared" value={summary.rules_cleared} />
        <MetricTile label="Over/Short changed" value={summary.over_short_changed} />
      </MetricGrid>
      {summary.rules_newly_breached > 0 && (
        <Alert tone="warning">
          After the next re-total, {summary.rules_newly_breached} audit rule result
          {summary.rules_newly_breached === 1 ? '' : 's'} would newly fail and raise a case.
        </Alert>
      )}
      <DataTable
        rows={rows}
        rowKey={key}
        onRowClick={(row) =>
          hasDetail(row) && setExpanded((open) => (open === key(row) ? null : key(row)))
        }
        expandedKey={expanded}
        emptyTitle={showAll ? 'No store days in range.' : 'No store day changes.'}
        emptyHint={showAll ? undefined : 'Activating this draft leaves every value as it is.'}
        columns={[
          {
            key: 'day',
            header: 'Store day',
            primary: true,
            render: (row) => (
              <>
                {row.store_id} · {row.business_date}
                {row.store_day_status === 'Closed' && (
                  <>
                    {' '}
                    <Badge size="sm" variant="secondary">
                      Closed
                    </Badge>
                  </>
                )}
              </>
            ),
          },
          {
            key: 'value',
            header: 'Live → draft',
            numeric: true,
            nowrap: true,
            render: (row) =>
              row.proposed_error ? (
                <span title={row.proposed_error}>
                  <Badge size="sm" variant="error">
                    Fails
                  </Badge>
                </span>
              ) : (
                `${number(row.current)} → ${number(row.proposed)}`
              ),
          },
          {
            key: 'change',
            header: 'Change',
            numeric: true,
            render: (row) => signed(row.change),
          },
          {
            key: 'rules',
            header: 'Audit rules',
            render: (row) =>
              row.rule_changes.length === 0 ? (
                '—'
              ) : (
                <span className="cluster">
                  {row.rule_changes.map((r) => (
                    <Badge
                      key={r.rule_id}
                      size="sm"
                      variant={r.effect === 'Newly breaches' ? 'error' : 'success'}
                    >
                      {r.effect === 'Newly breaches' ? 'Fails' : 'Clears'}: {r.rule}
                    </Badge>
                  ))}
                </span>
              ),
          },
        ]}
        renderDetail={(row) =>
          hasDetail(row) ? (
            <div className="hint">
              {row.proposed_error && <p>{row.proposed_error}</p>}
              {(row.draft_changes?.length ?? 0) > 1 &&
                row.draft_changes?.map((change) => (
                  <p key={change.definition_id}>
                    {change.name} r{change.revision}: {number(change.current)} →{' '}
                    {number(change.proposed)}
                  </p>
                ))}
              {row.changed_totals.map((total) => (
                <p key={total.name}>
                  Also changes {total.name}: {number(total.current)} → {number(total.proposed)}
                </p>
              ))}
              {overShortChanged(row) && (
                <>
                  <p>
                    Over/Short variance:{' '}
                    {row.current_over_short
                      ? `${number(row.current_over_short.variance)} → `
                      : 'not configured → '}
                    {row.proposed_over_short
                      ? number(row.proposed_over_short.variance)
                      : 'not configured'}
                  </p>
                  {row.proposed_over_short && (
                    <p>
                      Draft balance: accountable {number(row.proposed_over_short.accountable)} −
                      accounted {number(row.proposed_over_short.accounted)} ={' '}
                      {number(row.proposed_over_short.variance)}
                    </p>
                  )}
                  {row.proposed_over_short?.missing_accounted_for && (
                    <p>
                      No Accounted For total is configured. The displayed variance is incomplete and
                      must not be treated as a balanced result.
                    </p>
                  )}
                </>
              )}
              {row.rule_changes.map((r) => (
                <p key={r.rule_id}>
                  {r.rule} {r.effect.toLowerCase()}: {r.total} {number(r.current)} →{' '}
                  {number(r.proposed)} against a threshold of {number(r.threshold)}
                </p>
              ))}
            </div>
          ) : null
        }
      />
      <div>
        <Button size="sm" variant="ghost" onClick={() => setShowAll((value) => !value)}>
          {showAll ? 'Show changed store days only' : 'Show unchanged store days too'}
        </Button>
      </div>
    </section>
  );
}

/** Edit form for the next draft revision; fields it does not show are carried over as they are. */
function DraftForm({
  base,
  availableTotals,
  locationTraitOptions,
  onCancel,
  onSaved,
}: {
  base: TotalRevision | null;
  availableTotals: TotalRevision[];
  locationTraitOptions: string[];
  onCancel: () => void;
  onSaved: (saved: TotalRevision) => Promise<void>;
}) {
  const [form, setForm] = useState({
    name: base?.name ?? '',
    total_id: base?.total_id ?? suggestTotalId(base?.name ?? ''),
    description: base?.description ?? '',
    category: base?.category ?? 'Miscellaneous',
    reporting_category: base?.reporting_category ?? 'Miscellaneous',
    over_short_group: base?.over_short_group ?? '',
    over_short_operator: base?.over_short_operator ?? '',
    display_group: String(base?.display_group ?? 0),
    corresponds_to_rtlog: base?.corresponds_to_rtlog ?? false,
    store_override_allowed: base?.store_override_allowed ?? false,
    hq_override_allowed: base?.hq_override_allowed ?? false,
    system_calculated: base?.system_calculated ?? true,
    aggregation: base?.aggregation ?? 'Sum',
    measure: base?.measure ?? 'Amount',
    source_system: base?.source_system ?? '',
    transaction_types: (base?.transaction_types ?? []).join(', '),
    tender_type: base?.tender_type ?? '',
    location_traits: Array.isArray(base?.location_traits) ? base.location_traits : [],
    level: base?.level ?? 'Store',
    start_date: base?.start_date ?? '',
    end_date: base?.end_date ?? '',
    active: base?.active ?? true,
    calculation_basis: base?.calculation_basis ?? 'Raw',
    combined_total_ids: base?.combined_total_ids ?? [],
    combined_total_operators: base?.combined_total_operators?.length
      ? base.combined_total_operators
      : base?.combined_operator
        ? Array(Math.max(0, (base.combined_total_ids?.length ?? 0) - 1)).fill(
            base.combined_operator
          )
        : [],
    parameters: (Array.isArray(base?.parameters) ? base.parameters : []) as {
      realm: RestrictionRealm;
      field: string;
    }[],
    rollups: (Array.isArray(base?.rollups) ? base.rollups : []) as {
      realm: RestrictionRealm;
      field: string;
    }[],
    realms: realmsForTotal(base),
    joins: totalRealmJoins(realmsForTotal(base)),
    usages: (Array.isArray(base?.usages) ? base.usages : []) as {
      destination_id: string;
      uar_usage_type?: 'Lottery' | 'Bank Deposit' | 'Money Order' | 'Credit Card' | null;
      uar_reference_1?: string | null;
      uar_reference_2?: string | null;
      uar_reference_3?: string | null;
    }[],
    report_usages: (Array.isArray(base?.report_usages) ? base.report_usages : []) as (
      'flash_totals' | 'flash_sales_ytd'
    )[],
    restrictions: (Array.isArray(base?.restrictions) ? base.restrictions : []) as Restriction[],
  });
  const [totalIdTouched, setTotalIdTouched] = useState(Boolean(base?.total_id));
  const [destinations, setDestinations] = useState<ExportDestination[]>([]);
  const [destinationsLoaded, setDestinationsLoaded] = useState(false);
  const [destinationsError, setDestinationsError] = useState<string | null>(null);
  useEffect(() => {
    api
      .get<ExportDestination[]>('/api/exports/destinations')
      .then(({ data }) => {
        setDestinations(data);
        setDestinationsLoaded(true);
        setDestinationsError(null);
      })
      .catch((cause) => setDestinationsError(detail(cause, 'Could not load export destinations.')));
  }, []);
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [unsavedPreview, setUnsavedPreview] = useState<{ snapshot: string; impact: Impact } | null>(
    null
  );
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const combined = form.calculation_basis === 'Combined';
  const overShort = form.category.trim().toLowerCase() === 'over/short';
  const realmIsReferenced = (realm: RestrictionRealm) =>
    form.parameters.some((item) => item.realm === realm) ||
    form.rollups.some((item) => item.realm === realm) ||
    form.restrictions.some((item) => item.realm === realm);
  const setRealmSelected = (realm: RestrictionRealm, selected: boolean) => {
    if (realm === 'Transaction') return;
    const realms = selected
      ? totalRealmOrder.filter((item) => form.realms.includes(item) || item === realm)
      : form.realms.filter((item) => item !== realm);
    setForm({ ...form, realms, joins: totalRealmJoins(realms) });
  };
  const componentChoices = availableTotals.filter(
    (total) =>
      total.name !== form.name &&
      total.level === form.level &&
      JSON.stringify(total.rollups ?? []) === JSON.stringify(form.rollups)
  );
  const hasLeadingSign = form.combined_total_operators.length === form.combined_total_ids.length;
  const formulaSigns = hasLeadingSign
    ? form.combined_total_operators
    : ['+', ...form.combined_total_operators];
  const formulaValid =
    !combined ||
    (form.combined_total_ids.length >= 2 &&
      form.combined_total_ids.every((id) => componentChoices.some((total) => total.id === id)) &&
      (hasLeadingSign ||
        form.combined_total_operators.length === form.combined_total_ids.length - 1));
  const restrictionsValid = form.restrictions.every(
    (restriction) =>
      ['is_empty', 'not_empty'].includes(restriction.operator) ||
      restriction.value.trim().length > 0
  );
  const parameter = form.parameters[0];
  const validRollupRealms = combined
    ? Object.keys(restrictionFields)
    : [...new Set(['Transaction', parameter?.realm ?? 'Transaction'])];
  const rollupOptions = validRollupRealms.flatMap((realm) =>
    restrictionFields[realm as RestrictionRealm].map((field) => ({
      value: `${realm}.${field.key}`,
      label: `${realm} · ${field.label}`,
    }))
  );
  const parameterFields = parameter ? restrictionFields[parameter.realm] : [];
  const parameterField = parameterFields.find((field) => field.key === parameter?.field);
  const parameterValid =
    !parameter || form.aggregation === 'Count' || parameterField?.numeric === true;
  const overShortValid =
    !overShort || (Boolean(form.over_short_group) && Boolean(form.over_short_operator));
  const displayGroupNumber = Number(form.display_group);
  const displayGroupValid =
    Number.isInteger(displayGroupNumber) &&
    displayGroupNumber >= 0 &&
    displayGroupNumber <= 2_147_483_647;
  const effectiveDatesValid =
    !form.start_date || !form.end_date || form.start_date <= form.end_date;
  const configuredRealms = new Set<RestrictionRealm>(form.realms);
  const parameterOptions = Object.entries(restrictionFields)
    .filter(([realm]) => form.realms.includes(realm as RestrictionRealm))
    .flatMap(([realm, fields]) =>
      fields
        .filter((field) => form.aggregation === 'Count' || field.numeric)
        .map((field) => ({
          value: `${realm}.${field.key}`,
          label: `${realm} · ${field.label}`,
        }))
    );
  const addComponent = () => {
    const next = componentChoices.find((total) => !form.combined_total_ids.includes(total.id));
    if (!next || form.combined_total_ids.length >= 20) return;
    setForm({
      ...form,
      combined_total_ids: [...form.combined_total_ids, next.id],
      combined_total_operators:
        form.combined_total_ids.length > 0
          ? [...form.combined_total_operators, '+']
          : form.combined_total_operators,
    });
  };
  const moveComponent = (index: number, offset: -1 | 1) => {
    const target = index + offset;
    if (target < 0 || target >= form.combined_total_ids.length) return;
    const identifiers = [...form.combined_total_ids];
    [identifiers[index], identifiers[target]] = [identifiers[target], identifiers[index]];
    setForm({ ...form, combined_total_ids: identifiers });
  };
  const removeLastComponent = () => {
    if (form.combined_total_ids.length <= 1) return;
    setForm({
      ...form,
      combined_total_ids: form.combined_total_ids.slice(0, -1),
      combined_total_operators: form.combined_total_operators.slice(0, -1),
    });
  };
  const set = (field: keyof typeof form) => (e: React.ChangeEvent<any>) =>
    setForm({ ...form, [field]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });

  const carried = Object.fromEntries(
    Object.entries(base ?? {}).filter(([key]) => !SERVER_FIELDS.includes(key))
  );
  const body = {
    ...carried,
    ...form,
    name: form.name.trim(),
    total_id: form.total_id.trim(),
    description: form.description.trim() || null,
    category: overShort ? 'Over/Short' : form.category.trim(),
    over_short_group: overShort ? form.over_short_group : null,
    over_short_operator: overShort ? form.over_short_operator : null,
    display_group: displayGroupNumber,
    source_system: form.source_system.trim() || null,
    tender_type: form.tender_type.trim() || null,
    transaction_types: form.transaction_types
      .split(',')
      .map((type) => type.trim())
      .filter(Boolean),
    location_traits: form.location_traits,
    start_date: form.start_date || null,
    end_date: form.end_date || null,
    calculation_basis: form.calculation_basis,
    parameters: combined ? [] : form.parameters,
    realms: combined ? [] : form.realms,
    joins: combined ? [] : form.joins,
    rollups: form.rollups,
    usages: form.usages,
    report_usages: form.report_usages,
    combined_total_ids: combined ? form.combined_total_ids : [],
    combined_total_operators: combined ? form.combined_total_operators : [],
    restrictions: combined
      ? []
      : form.restrictions.map((item) => ({
          ...item,
          value: ['is_empty', 'not_empty'].includes(item.operator) ? null : item.value,
        })),
    combined_operator:
      combined && form.combined_total_ids.length === 2
        ? (formulaSigns[1] ?? base?.combined_operator ?? null)
        : null,
    status: DRAFT,
  };
  const bodySnapshot = JSON.stringify(body);
  const valid = Boolean(
    form.name.trim() &&
    /^[A-Z0-9]{1,10}$/.test(form.total_id.trim()) &&
    form.category.trim() &&
    formulaValid &&
    restrictionsValid &&
    parameterValid &&
    overShortValid &&
    displayGroupValid &&
    effectiveDatesValid
  );

  const previewUnsaved = async () => {
    setPreviewing(true);
    setPreviewError(null);
    try {
      const { data } = await api.post<Impact>('/api/total-definitions/preview-impact', body);
      setUnsavedPreview({ snapshot: bodySnapshot, impact: data });
    } catch (cause) {
      setPreviewError(
        detail(
          cause,
          'Could not preview this worksheet. Save related worksheets and preview them together as an activation group.'
        )
      );
    } finally {
      setPreviewing(false);
    }
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const { data } = base
        ? await api.put<TotalRevision>(`/api/total-definitions/${base.id}`, body)
        : await api.post<TotalRevision>('/api/total-definitions', body);
      await onSaved(data);
    } catch (e) {
      setError(detail(e, 'Could not save the draft.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="stack">
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      {previewError && (
        <Alert tone="error" onDismiss={() => setPreviewError(null)}>
          {previewError}
        </Alert>
      )}
      <p className="hint">
        Saving creates a draft revision. Nothing changes on any store day until the draft is
        previewed, submitted, and approved by a second Finance user.
      </p>
      {!base && (
        <Field label="Name">
          <input
            value={form.name}
            onChange={(event) =>
              setForm({
                ...form,
                name: event.target.value,
                ...(!totalIdTouched ? { total_id: suggestTotalId(event.target.value) } : {}),
              })
            }
          />
        </Field>
      )}
      <Field
        label="Total ID"
        hint={
          base
            ? 'Stable identifier; later revisions keep this ID.'
            : 'Up to 10 letters or numbers. This ID stays stable across revisions.'
        }
      >
        <input
          value={form.total_id}
          maxLength={10}
          required
          disabled={Boolean(base)}
          onChange={(event) => {
            setTotalIdTouched(true);
            setForm({ ...form, total_id: event.target.value.toUpperCase() });
          }}
        />
      </Field>
      <Field label="Description">
        <textarea rows={2} value={form.description} onChange={set('description')} />
      </Field>
      <Field
        label="Total type"
        hint="Miscellaneous stays outside Over/Short. Over/Short totals require a group and operator."
      >
        <select
          value={form.category}
          onChange={(event) => {
            const category = event.target.value;
            setForm({
              ...form,
              category,
              ...(category.trim().toLowerCase() === 'over/short'
                ? {}
                : { over_short_group: '', over_short_operator: '' }),
            });
          }}
        >
          <option value="Miscellaneous">Miscellaneous</option>
          <option value="Over/Short">Over/Short</option>
          {!['Miscellaneous', 'Over/Short'].includes(form.category) && (
            <option value={form.category}>Other · {form.category}</option>
          )}
        </select>
      </Field>
      <Field
        label="Reporting category"
        hint="Business grouping such as Sales, Tax, Tender Type, or Transaction Type."
      >
        <input
          value={form.reporting_category}
          maxLength={50}
          onChange={set('reporting_category')}
        />
      </Field>
      {overShort && (
        <div className="form-row">
          <Field label="O/S group">
            <select value={form.over_short_group} onChange={set('over_short_group')} required>
              <option value="">Choose a group</option>
              <option>Accountable For</option>
              <option>Accounted For</option>
            </select>
          </Field>
          <Field label="O/S operator">
            <select value={form.over_short_operator} onChange={set('over_short_operator')} required>
              <option value="">Choose an operator</option>
              <option value="+">Add (+)</option>
              <option value="-">Subtract (−)</option>
            </select>
          </Field>
        </div>
      )}
      <Field
        label="Display group"
        hint="Totals display by this group number, then alphabetically within the group."
      >
        <input
          type="number"
          min={0}
          max={2_147_483_647}
          step={1}
          value={form.display_group}
          onChange={set('display_group')}
        />
      </Field>
      <fieldset className="stack stack-sm">
        <legend>Value source</legend>
        <p className="hint">
          POS-declared values can be compared with calculated totals. This app does not capture
          Store/HQ-entered values.
        </p>
        <label className="cluster">
          <input
            type="checkbox"
            checked={form.corresponds_to_rtlog}
            onChange={set('corresponds_to_rtlog')}
          />
          POS value declared for this total
        </label>
        <label className="cluster">
          <input
            type="checkbox"
            checked={form.store_override_allowed}
            onChange={set('store_override_allowed')}
          />
          Allow Store reported value entry
        </label>
        <label className="cluster">
          <input
            type="checkbox"
            checked={form.hq_override_allowed}
            onChange={set('hq_override_allowed')}
          />
          Allow HQ reported value entry
        </label>
        <label className="cluster">
          <input
            type="checkbox"
            checked={form.system_calculated}
            onChange={set('system_calculated')}
          />
          System calculates this total
        </label>
      </fieldset>
      <Field label="Calculation basis">
        <select
          value={form.calculation_basis}
          onChange={(event) =>
            setForm({
              ...form,
              calculation_basis: event.target.value,
              ...(event.target.value === 'Combined'
                ? { parameters: [], restrictions: [], realms: [], joins: [] }
                : {
                    realms: ['Transaction'],
                    joins: [],
                    rollups: form.rollups.filter((item) => item.realm === 'Transaction'),
                  }),
            })
          }
        >
          <option value="Raw">Raw transaction data</option>
          <option value="Combined">Formula from other totals</option>
        </select>
      </Field>
      {combined ? (
        <fieldset className="stack stack-sm">
          <legend>Combined-total formula</legend>
          <div className="form-row">
            <Field label="Aggregation">
              <select value={form.aggregation} onChange={set('aggregation')}>
                <option>Sum</option>
                <option>Count</option>
              </select>
            </Field>
            <Field label="Measure">
              <select value={form.measure} onChange={set('measure')}>
                <option>Amount</option>
                <option>Tax</option>
              </select>
            </Field>
          </div>
          <p className="hint">
            Choose 2 to 20 compatible active totals or worksheets. If you select another worksheet,
            submit both drafts together so the formula and its referenced revision go live at once.
            Operators are evaluated left to right.
          </p>
          {form.combined_total_ids.map((id, index) => {
            const selected = componentChoices.find((total) => total.id === id);
            return (
              <div className="form-row" key={`${index}-${id}`}>
                <Field label={index === 0 ? 'First total sign' : `Operator ${index}`}>
                  <select
                    value={formulaSigns[index] ?? '+'}
                    onChange={(event) => {
                      const signs = [...formulaSigns];
                      signs[index] = event.target.value;
                      setForm({
                        ...form,
                        combined_total_operators: signs[0] === '+' ? signs.slice(1) : signs,
                      });
                    }}
                  >
                    <option value="+">Add (+)</option>
                    <option value="-">Subtract (−)</option>
                  </select>
                </Field>
                <Field label={`Total ${index + 1}`}>
                  <select
                    value={id}
                    onChange={(event) => {
                      const identifiers = [...form.combined_total_ids];
                      identifiers[index] = event.target.value;
                      setForm({ ...form, combined_total_ids: identifiers });
                    }}
                  >
                    {!selected && <option value={id}>Unavailable or retired total</option>}
                    {componentChoices.map((total) => (
                      <option
                        key={total.id}
                        value={total.id}
                        disabled={total.id !== id && form.combined_total_ids.includes(total.id)}
                      >
                        {total.name} · {total.level} · r{total.revision}
                        {total.status === DRAFT ? ' · draft' : ''}
                      </option>
                    ))}
                  </select>
                </Field>
                <div className="cluster" aria-label={`Reorder total ${index + 1}`}>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Move total ${index + 1} up`}
                    disabled={index === 0}
                    onClick={() => moveComponent(index, -1)}
                  >
                    ↑
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Move total ${index + 1} down`}
                    disabled={index === form.combined_total_ids.length - 1}
                    onClick={() => moveComponent(index, 1)}
                  >
                    ↓
                  </Button>
                </div>
              </div>
            );
          })}
          {componentChoices.length < 2 && (
            <Alert tone="warning">At least two other live totals are required for a formula.</Alert>
          )}
          <div className="cluster">
            <Button
              size="sm"
              variant="secondary"
              disabled={
                form.combined_total_ids.length >= 20 ||
                componentChoices.length <= form.combined_total_ids.length
              }
              onClick={addComponent}
            >
              Add total
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={form.combined_total_ids.length <= 2}
              onClick={removeLastComponent}
            >
              Remove last total
            </Button>
          </div>
        </fieldset>
      ) : (
        <>
          <fieldset className="stack stack-sm">
            <legend>Data realms and joins</legend>
            <p className="hint">
              Transaction is the base realm. Detail realms link back to that transaction. Conditions
              in separate detail realms are checked independently, so matching lines and tenders do
              not multiply one another or the transaction amount.
            </p>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 15rem), 1fr))',
                gap: 'var(--space-sm)',
              }}
            >
              {totalRealmRelationships.map((item) => {
                const selected = configuredRealms.has(item.realm);
                const referenced = realmIsReferenced(item.realm);
                return (
                  <div
                    key={item.realm}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 'var(--space-xs)',
                      padding: 'var(--space-sm)',
                      border: '1px solid var(--border)',
                      borderRadius: 'var(--radius-md)',
                      background: 'var(--bg-secondary)',
                    }}
                  >
                    <div className="cluster" style={{ justifyContent: 'space-between' }}>
                      <label className="cluster" style={{ cursor: 'pointer' }}>
                        <input
                          type="checkbox"
                          checked={selected}
                          disabled={item.realm === 'Transaction' || (selected && referenced)}
                          onChange={(event) => setRealmSelected(item.realm, event.target.checked)}
                        />
                        <strong>{item.label}</strong>
                      </label>
                      <Badge variant={selected ? 'primary' : 'secondary'} size="sm">
                        {item.realm === 'Transaction'
                          ? 'Base'
                          : selected
                            ? 'Selected'
                            : 'Available'}
                      </Badge>
                    </div>
                    <small className="page-sub">{item.relationship}</small>
                    {item.realm !== 'Transaction' && selected && (
                      <small className="act-sub">Join path: {item.realm} → Transaction</small>
                    )}
                    {selected && referenced && item.realm !== 'Transaction' && (
                      <small className="act-sub">
                        Remove its selected fields before deselecting this realm.
                      </small>
                    )}
                  </div>
                );
              })}
            </div>
          </fieldset>
          <div className="form-row">
            <Field label="Aggregation">
              <select
                value={form.aggregation}
                onChange={(event) =>
                  setForm({
                    ...form,
                    aggregation: event.target.value,
                    measure: event.target.value === 'Count' ? 'Amount' : form.measure,
                    parameters:
                      event.target.value === 'Sum' && parameter && !parameterField?.numeric
                        ? []
                        : form.parameters,
                  })
                }
              >
                <option>Sum</option>
                <option>Count</option>
              </select>
            </Field>
            <Field
              label="Parameter to sum or count"
              hint="Leave on default to use transaction amount or tax."
            >
              <select
                value={parameter ? `${parameter.realm}.${parameter.field}` : ''}
                onChange={(event) => {
                  const [realm, field] = event.target.value.split('.');
                  setForm({
                    ...form,
                    measure: event.target.value ? 'Amount' : form.measure,
                    parameters: event.target.value
                      ? [{ realm: realm as RestrictionRealm, field }]
                      : [],
                    rollups: form.rollups.filter(
                      (item) => item.realm === 'Transaction' || item.realm === realm
                    ),
                  });
                }}
              >
                <option value="">Default transaction amount or tax</option>
                {parameterOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </Field>
            {!parameter && (
              <Field label="Default measure">
                <select value={form.measure} onChange={set('measure')}>
                  <option>Amount</option>
                  {form.aggregation === 'Sum' && <option>Tax</option>}
                </select>
              </Field>
            )}
          </div>
          {!parameterValid && (
            <Alert tone="error">Sum requires a numeric parameter. Choose another field.</Alert>
          )}
          <Field label="Source system" hint="Leave empty for any source.">
            <input value={form.source_system} onChange={set('source_system')} />
          </Field>
          <Field label="Transaction types" hint="Comma-separated, for example Sale, Return.">
            <input value={form.transaction_types} onChange={set('transaction_types')} />
          </Field>
          <Field label="Tender type" hint="Leave empty for every tender.">
            <input value={form.tender_type} onChange={set('tender_type')} />
          </Field>
          {locationTraitOptions.length > 0 && (
            <fieldset className="stack stack-sm">
              <legend>Store location traits</legend>
              <p className="hint">
                Any selected trait includes the store; leave empty for all stores.
              </p>
              <div className="cluster" role="group" aria-label="Total store location traits">
                {locationTraitOptions.map((trait) => (
                  <label className="inline-actions" key={trait}>
                    <input
                      type="checkbox"
                      checked={form.location_traits.includes(trait)}
                      onChange={(event) =>
                        setForm({
                          ...form,
                          location_traits: event.target.checked
                            ? [...form.location_traits, trait]
                            : form.location_traits.filter((value) => value !== trait),
                        })
                      }
                    />
                    {trait}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <fieldset className="stack stack-sm">
            <legend>Dataset restrictions</legend>
            <p className="hint">
              Conditions in each selected realm use AND. Each related realm must have at least one
              matching record; detail records from separate realms are not multiplied into the
              total.
            </p>
            {form.restrictions.map((restriction, index) => {
              const realmFields = restrictionFields[restriction.realm];
              const selectedField = realmFields.find((field) => field.key === restriction.field);
              const operators = selectedField?.numeric
                ? ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'is_empty', 'not_empty']
                : ['eq', 'ne', 'contains', 'in', 'not_in', 'is_empty', 'not_empty'];
              return (
                <div className="form-row" key={`restriction-${index}`}>
                  <Field label={`Realm ${index + 1}`}>
                    <select
                      value={restriction.realm}
                      onChange={(event) => {
                        const realm = event.target.value as RestrictionRealm;
                        const next = [...form.restrictions];
                        next[index] = {
                          realm,
                          field: restrictionFields[realm][0].key,
                          operator: restrictionFields[realm][0].numeric ? 'gt' : 'eq',
                          value: '',
                        };
                        setForm({ ...form, restrictions: next });
                      }}
                    >
                      {form.realms.map((realm) => (
                        <option key={realm}>{realm}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Field">
                    <select
                      value={restriction.field}
                      onChange={(event) => {
                        const field = realmFields.find((item) => item.key === event.target.value)!;
                        const next = [...form.restrictions];
                        next[index] = {
                          ...restriction,
                          field: field.key,
                          operator: field.numeric ? 'gt' : 'eq',
                          value: '',
                        };
                        setForm({ ...form, restrictions: next });
                      }}
                    >
                      {realmFields.map((field) => (
                        <option key={field.key} value={field.key}>
                          {field.label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Condition">
                    <select
                      value={restriction.operator}
                      onChange={(event) => {
                        const next = [...form.restrictions];
                        next[index] = {
                          ...restriction,
                          operator: event.target.value as Restriction['operator'],
                          value: '',
                        };
                        setForm({ ...form, restrictions: next });
                      }}
                    >
                      {operators.map((operator) => (
                        <option key={operator} value={operator}>
                          {operator.replaceAll('_', ' ')}
                        </option>
                      ))}
                    </select>
                  </Field>
                  {!['is_empty', 'not_empty'].includes(restriction.operator) && (
                    <Field label="Value">
                      <input
                        type={selectedField?.numeric ? 'number' : 'text'}
                        step="any"
                        placeholder={
                          ['in', 'not_in'].includes(restriction.operator)
                            ? 'Comma-separated values'
                            : undefined
                        }
                        value={restriction.value}
                        onChange={(event) => {
                          const next = [...form.restrictions];
                          next[index] = { ...restriction, value: event.target.value };
                          setForm({ ...form, restrictions: next });
                        }}
                      />
                    </Field>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() =>
                      setForm({
                        ...form,
                        restrictions: form.restrictions.filter((_, i) => i !== index),
                      })
                    }
                  >
                    Remove
                  </Button>
                </div>
              );
            })}
            <Button
              size="sm"
              variant="secondary"
              disabled={form.restrictions.length >= 100}
              onClick={() =>
                (() => {
                  const realm = form.realms.find((item) => item !== 'Transaction') ?? 'Transaction';
                  const field = restrictionFields[realm][0];
                  setForm({
                    ...form,
                    restrictions: [
                      ...form.restrictions,
                      {
                        realm,
                        field: field.key,
                        operator: field.numeric ? 'gt' : 'eq',
                        value: '',
                      },
                    ],
                  });
                })()
              }
            >
              Add restriction
            </Button>
          </fieldset>
        </>
      )}
      <fieldset className="stack stack-sm">
        <legend>Roll-up groups</legend>
        <p className="hint">
          Split this total into up to three groups. The balancing level remains the store, register,
          cashier, or tender dimension used for reconciliation.
        </p>
        {form.rollups.map((rollup, index) => (
          <div className="form-row" key={`rollup-${index}`}>
            <Field label={`Group field ${index + 1}`}>
              <select
                value={`${rollup.realm}.${rollup.field}`}
                onChange={(event) => {
                  const [realm, field] = event.target.value.split('.') as [
                    RestrictionRealm,
                    string,
                  ];
                  const next = [...form.rollups];
                  next[index] = { realm, field };
                  setForm({ ...form, rollups: next });
                }}
              >
                {rollupOptions.map((option) => (
                  <option
                    key={option.value}
                    value={option.value}
                    disabled={form.rollups.some(
                      (selected, selectedIndex) =>
                        selectedIndex !== index &&
                        `${selected.realm}.${selected.field}` === option.value
                    )}
                  >
                    {option.label}
                  </option>
                ))}
              </select>
            </Field>
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                setForm({ ...form, rollups: form.rollups.filter((_, i) => i !== index) })
              }
            >
              Remove
            </Button>
          </div>
        ))}
        <Button
          size="sm"
          variant="secondary"
          disabled={
            form.rollups.length >= 3 ||
            rollupOptions.every((item) =>
              form.rollups.some((selected) => `${selected.realm}.${selected.field}` === item.value)
            )
          }
          onClick={() => {
            const next = rollupOptions.find(
              (item) =>
                !form.rollups.some(
                  (selected) => `${selected.realm}.${selected.field}` === item.value
                )
            );
            if (!next) return;
            const [realm, field] = next.value.split('.') as [RestrictionRealm, string];
            setForm({ ...form, rollups: [...form.rollups, { realm, field }] });
          }}
        >
          Add group field
        </Button>
      </fieldset>
      <fieldset className="stack stack-sm">
        <legend>Export usage</legend>
        <p className="hint">
          Choose which destinations receive this audited total. Account mapping is handled by the
          receiving financial system.
        </p>
        {destinationsError && <Alert tone="warning">{destinationsError}</Alert>}
        {!destinationsLoaded && !destinationsError && <p className="hint">Loading destinations…</p>}
        {destinations.map((destination) => {
          const usage = form.usages.find((item) => item.destination_id === destination.id);
          const updateUsage = (
            field: 'uar_reference_1' | 'uar_reference_2' | 'uar_reference_3',
            value: string
          ) =>
            setForm({
              ...form,
              usages: form.usages.map((item) =>
                item.destination_id === destination.id ? { ...item, [field]: value || null } : item
              ),
            });
          return (
            <div className="stack stack-sm" key={destination.id}>
              <label className="cluster">
                <input
                  type="checkbox"
                  checked={Boolean(usage)}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      usages: event.target.checked
                        ? [
                            ...form.usages,
                            {
                              destination_id: destination.id,
                              ...(destination.target_application === 'UAR'
                                ? { uar_usage_type: destination.uar_usage_type ?? null }
                                : {}),
                            },
                          ]
                        : form.usages.filter((item) => item.destination_id !== destination.id),
                    })
                  }
                />
                {destination.name}
                {!destination.enabled ? ' · disabled' : ''}
              </label>
              {usage && destination.target_application === 'UAR' && (
                <div className="cluster">
                  <p className="hint" role="note">
                    UAR usage: {destination.uar_usage_type ?? 'not configured'}
                  </p>
                  <p className="hint">
                    A reference can use {'{bank_id}'}, {'{bank_name}'}, {'{bank_account_reference}'}{' '}
                    or {'{bank_account_type}'}, filled in from each store&apos;s consolidating bank
                    account.
                  </p>
                  {([1, 2, 3] as const).map((number) => {
                    const field = `uar_reference_${number}` as const;
                    return (
                      <Field key={field} label={`UAR reference ${number} for ${destination.name}`}>
                        <input
                          value={usage[field] ?? ''}
                          onChange={(event) => updateUsage(field, event.target.value)}
                          maxLength={100}
                          placeholder="Optional reference"
                        />
                      </Field>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        {destinationsLoaded &&
          form.usages
            .filter(
              (usage) =>
                !destinations.some((destination) => destination.id === usage.destination_id)
            )
            .map((usage) => (
              <Alert key={usage.destination_id} tone="warning">
                A configured destination is unavailable ({usage.destination_id}). Remove it before
                saving this revision.
              </Alert>
            ))}
      </fieldset>
      <fieldset className="stack stack-sm">
        <legend>Flash report usage</legend>
        <p className="hint">
          Include this calculated total in the selected Flash reports. Only current, non-stale
          store-day totals are reported.
        </p>
        {(
          [
            ['flash_totals', 'Flash Totals'],
            ['flash_sales_ytd', 'Flash Sales Year to Date'],
          ] as const
        ).map(([usage, label]) => (
          <label className="cluster" key={usage}>
            <input
              type="checkbox"
              checked={form.report_usages.includes(usage)}
              onChange={(event) =>
                setForm({
                  ...form,
                  report_usages: event.target.checked
                    ? [...form.report_usages, usage]
                    : form.report_usages.filter((item) => item !== usage),
                })
              }
            />
            {label}
          </label>
        ))}
      </fieldset>
      <Field label="Balancing level">
        <select value={form.level} onChange={set('level')}>
          {LEVELS.map((level) => (
            <option key={level}>{level}</option>
          ))}
        </select>
        <small className="hint">
          Balancing uses the system-wide level configured in System Options.
        </small>
      </Field>
      <div className="form-row">
        <Field label="Effective from">
          <input type="date" value={form.start_date} onChange={set('start_date')} />
        </Field>
        <Field label="Effective to">
          <input
            type="date"
            value={form.end_date}
            onChange={set('end_date')}
            aria-invalid={!effectiveDatesValid}
            aria-describedby={!effectiveDatesValid ? 'total-effective-date-error' : undefined}
          />
        </Field>
      </div>
      {!effectiveDatesValid && (
        <p id="total-effective-date-error" className="hint" role="alert">
          Effective to must be on or after Effective from.
        </p>
      )}
      <label className="cluster">
        <input type="checkbox" checked={form.active} onChange={set('active')} />
        In use. Clear this to retire the total when the draft is activated.
      </label>
      <div className="cluster">
        <Button
          size="sm"
          variant="secondary"
          disabled={!valid || saving || previewing}
          onClick={() => void previewUnsaved()}
        >
          {previewing ? 'Previewing…' : 'Preview unsaved impact'}
        </Button>
        <Button
          size="sm"
          variant="primary"
          disabled={saving || previewing || !valid}
          onClick={() => void save()}
        >
          {saving ? 'Saving…' : 'Save draft'}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
      {unsavedPreview && unsavedPreview.snapshot === bodySnapshot && (
        <section className="stack" aria-label="Unsaved impact preview">
          <Alert tone="info">
            Read-only preview. Saving this worksheet creates a new version; preview its saved impact
            before submitting it for approval.
          </Alert>
          <ImpactReport impact={unsavedPreview.impact} />
        </section>
      )}
      {unsavedPreview && unsavedPreview.snapshot !== bodySnapshot && (
        <p className="hint">
          The worksheet changed since this preview. Preview again to refresh it.
        </p>
      )}
    </div>
  );
}
