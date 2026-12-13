'use client';

import { humanizeKey, investigationStatusLabel, statusLabel } from '@/lib/humanize';
import { formatBusinessDate, formatNumber } from '@/lib/preferences';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Case, caseMoney } from '@/lib/api';
import { isFinancePostingReference } from '@/lib/caseOwnership';
import { dayPath } from '@/lib/storeDays';
import { Badge, DataTable } from '@/components/ui';
import type { Column } from '@/components/ui';

const STATUS_TONE: Record<string, string> = {
  Open: 'badge-secondary',
  'In Investigation': 'badge-info',
  'In Review': 'badge-warning',
  Resolving: 'badge-primary',
  'Pending Validation': 'badge-primary',
  Closed: 'badge-success',
};
const INVESTIGATION_STATUS_TONE: Record<string, string> = {
  Pending: 'badge-secondary',
  'In Progress': 'badge-info',
  Investigated: 'badge-info',
  'In Investigation': 'badge-info',
  'Awaiting Evidence': 'badge-warning',
  'Needs Review': 'badge-warning',
  Conflict: 'badge-error',
  'Escalation Required': 'badge-error',
  'Ready for Decision': 'badge-primary',
  'Pending Validation': 'badge-primary',
  Validating: 'badge-primary',
  Resolved: 'badge-success',
  'Auto-Resolved': 'badge-success',
  'Evidence Overridden': 'badge-success',
};

export const PriorityBadge = ({ p }: { p: string }) => (
  <span
    className={`badge badge-sm ${p === 'Critical' || p === 'High' ? 'badge-error' : 'badge-secondary'}`}
  >
    {statusLabel(String(p))}
  </span>
);

export const StatusBadge = ({ s }: { s: string }) => (
  <span className={`badge badge-sm ${STATUS_TONE[s] ?? 'badge-secondary'}`}>
    {statusLabel(String(s))}
  </span>
);

export const InvestigationStatusBadge = ({ status }: { status: string }) => (
  <span
    className={`badge badge-sm ${INVESTIGATION_STATUS_TONE[status] ?? 'badge-secondary'}`}
    title={`Investigation status: ${investigationStatusLabel(status)}`}
  >
    Investigation: {investigationStatusLabel(status)}
  </span>
);

export const Evidence = ({ pct }: { pct: number }) => {
  const value = Math.max(0, Math.min(100, Math.round(pct)));
  return (
    <span className="ev-cell" title={`Evidence completeness: ${value}%`}>
      <span
        className={`ev-bar ${value >= 100 ? 'full' : ''}`}
        role="progressbar"
        aria-label="Evidence completeness"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value}
      >
        <i style={{ width: `${value}%` }} />
      </span>
      <span>{value}%</span>
    </span>
  );
};

const caseCurrencyAmount = (amount: string, currency: string | null | undefined) => (
  <>
    <span className="case-queue-amount">
      {currency ? caseMoney(amount, currency) : formatNumber(Number(amount))}
    </span>
    <small className="case-queue-currency">{currency || 'Currency unknown'}</small>
  </>
);

export function caseNextAction(c: Case) {
  if (isFinancePostingReference(c.case_type)) return 'Open audited totals exports';
  if (c.investigation_status === 'Escalation Required') return 'Review overdue evidence escalation';
  if (c.investigation_status === 'Awaiting Evidence') return 'Await source data';
  if (c.investigation_status === 'In Progress') return 'Investigation in progress';
  if (c.amount_needs_review) return 'Review corrected amounts';
  if (c.status === 'Closed') return 'Review case record';
  if (c.status === 'Pending Validation') return 'Validate the outcome';
  if (c.status === 'Resolving') return 'Run approved action';
  if (c.status === 'In Review') return 'Review recommendation';
  if (c.status === 'In Investigation') return 'Review findings';
  return 'Start investigation';
}

export type SortKey =
  | 'case_number'
  | 'case_type'
  | 'store_id'
  | 'total_exception_amount'
  | 'total_exposure'
  | 'evidence_completeness'
  | 'priority'
  | 'status';
export interface SortState {
  key: SortKey;
  dir: 'asc' | 'desc';
}

const COLUMNS: Column<Case>[] = [
  {
    key: 'case_number',
    header: 'Case',
    sortKey: 'case_number',
    primary: true,
    width: '17%',
    stopRowClick: true,
    render: (c) => (
      <span className="case-queue-id">
        <Link href={`/cases/${c.id}`} title={c.case_number}>
          {c.case_number}
        </Link>
        <small>
          {isFinancePostingReference(c.case_type) ? 'Finance reference' : 'Business date'}{' '}
          {isFinancePostingReference(c.case_type) || !c.business_date ? (
            formatBusinessDate(c.business_date, { dateStyle: 'medium' })
          ) : (
            <Link
              href={`${dayPath({ store_id: c.store_id, business_date: c.business_date })}?tab=cases`}
              aria-label={`Open Store Day ${c.store_id} on ${c.business_date}`}
            >
              {formatBusinessDate(c.business_date, { dateStyle: 'medium' })}
            </Link>
          )}
        </small>
      </span>
    ),
    csvValue: (c) => `${c.case_number} · ${c.business_date}`,
  },
  {
    key: 'owner',
    header: 'Owner',
    width: '10%',
    render: (c) => (isFinancePostingReference(c.case_type) ? '—' : (c.assigned_to ?? 'Unassigned')),
    csvValue: (c) =>
      isFinancePostingReference(c.case_type) ? '' : (c.assigned_to ?? 'Unassigned'),
  },
  {
    key: 'case_type',
    header: 'Type',
    sortKey: 'case_type',
    width: '9%',
    render: (c) =>
      isFinancePostingReference(c.case_type)
        ? 'Finance posting reference'
        : humanizeKey(c.case_type),
    csvValue: (c) =>
      isFinancePostingReference(c.case_type)
        ? 'Finance posting reference'
        : humanizeKey(c.case_type),
  },
  {
    key: 'next_action',
    header: 'Next step',
    stopRowClick: true,
    width: '13%',
    render: (c) =>
      isFinancePostingReference(c.case_type) ? (
        <span className="case-queue-action">
          <Link href="/exports?dataset=audited_totals">Open audited totals exports</Link>
          <small>Posting and ledger reconciliation are handled in Finance.</small>
        </span>
      ) : (
        <span className="case-queue-action">
          <b>{caseNextAction(c)}</b>
          <span className="cluster" style={{ gap: 'var(--space-xs)', flexWrap: 'wrap' }}>
            <small>
              {c.investigation_status === 'Escalation Required'
                ? 'Analyst follow-up required'
                : c.amount_needs_review
                  ? 'Finance review required'
                  : statusLabel(c.status)}
            </small>
            {c.sla_state === 'breached' && (
              <Badge variant="error" size="sm">
                SLA overdue
              </Badge>
            )}
            {c.sla_state === 'at_risk' && (
              <Badge variant="warning" size="sm">
                SLA due soon
              </Badge>
            )}
          </span>
        </span>
      ),
    csvValue: (c) => caseNextAction(c),
  },
  {
    key: 'store_id',
    header: 'Store',
    sortKey: 'store_id',
    width: '14%',
    render: (c) => (
      <span className="case-queue-store" title={c.store_id}>
        {c.store_id}
      </span>
    ),
    csvValue: (c) => c.store_id,
  },
  {
    key: 'total_exception_amount',
    header: 'Exception',
    sortKey: 'total_exception_amount',
    numeric: true,
    width: '7%',
    render: (c) =>
      isFinancePostingReference(c.case_type)
        ? '—'
        : c.amount_needs_review
          ? 'Review required'
          : caseCurrencyAmount(c.total_exception_amount, c.currency),
    csvValue: (c) =>
      isFinancePostingReference(c.case_type)
        ? ''
        : c.amount_needs_review
          ? 'Review required'
          : `${c.currency ?? ''} ${c.total_exception_amount}`.trim(),
  },
  {
    key: 'total_exposure',
    header: 'Exposure',
    sortKey: 'total_exposure',
    numeric: true,
    width: '7%',
    render: (c) =>
      isFinancePostingReference(c.case_type)
        ? '—'
        : c.amount_needs_review
          ? 'Review required'
          : caseCurrencyAmount(c.total_exposure, c.currency),
    csvValue: (c) =>
      isFinancePostingReference(c.case_type)
        ? ''
        : c.amount_needs_review
          ? 'Review required'
          : `${c.currency ?? ''} ${c.total_exposure}`.trim(),
  },
  {
    key: 'evidence_completeness',
    header: 'Evidence',
    sortKey: 'evidence_completeness',
    numeric: true,
    width: '7%',
    render: (c) =>
      isFinancePostingReference(c.case_type) ? '—' : <Evidence pct={c.evidence_completeness} />,
    csvValue: (c) => (isFinancePostingReference(c.case_type) ? '' : c.evidence_completeness),
  },
  {
    key: 'priority',
    header: 'Priority',
    sortKey: 'priority',
    width: '7%',
    render: (c) =>
      isFinancePostingReference(c.case_type) ? (
        <span className="badge badge-secondary badge-sm">External</span>
      ) : (
        <PriorityBadge p={c.priority} />
      ),
    csvValue: (c) => (isFinancePostingReference(c.case_type) ? 'External' : c.priority),
  },
  {
    key: 'status',
    header: 'Status',
    sortKey: 'status',
    width: '9%',
    render: (c) =>
      isFinancePostingReference(c.case_type) ? (
        <span className="badge badge-secondary badge-sm">Reference only</span>
      ) : (
        <StatusBadge s={c.status} />
      ),
    csvValue: (c) => (isFinancePostingReference(c.case_type) ? 'Reference only' : c.status),
  },
];

export function CaseTable({
  cases,
  sort,
  onSort,
  footer,
  failed,
  toolbar,
}: {
  cases: Case[];
  sort?: SortState;
  onSort?: (k: SortKey) => void;
  footer?: React.ReactNode;
  failed?: boolean;
  toolbar?: React.ReactNode;
}) {
  const router = useRouter();
  return (
    <DataTable
      className="case-queue-table"
      columns={COLUMNS}
      rows={cases}
      rowKey={(c) => c.id}
      onRowClick={(c) => router.push(`/cases/${c.id}`)}
      sort={sort}
      onSort={onSort && ((k) => onSort(k as SortKey))}
      emptyTitle="No cases found"
      emptyHint={<p>Nothing matches this view.</p>}
      footer={footer}
      failed={failed}
      toolbar={toolbar}
    />
  );
}
