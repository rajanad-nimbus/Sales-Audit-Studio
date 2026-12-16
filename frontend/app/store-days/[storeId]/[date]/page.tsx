'use client';

import { actorLabel } from '@/lib/activityUtil';
import {
  codeLabel,
  datasetLabel,
  auditOriginLabel,
  auditStatusLabel,
  humanizeCodesInText,
  humanizeKey,
  plural,
  sourceLabel,
  tidyPlurals,
} from '@/lib/humanize';
import { Fragment, use, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { formatMdy, totalCodes, totalLabel, totalReference } from '@/lib/displayFormat';
import { api, caseMoney, money } from '@/lib/api';
import { formatBusinessDate, formatDateTime, formatNumber } from '@/lib/preferences';
import { downloadCsv } from '@/lib/csv';
import { SkeletonRows, useToast } from '@/components/Feedback';
import { CaseLink, useMe } from '@/components/MeProvider';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  FilterField,
  MetricGrid,
  MetricTile,
  Modal,
  PageHeader,
  Pager,
  Segmented,
  Tabs,
  Toolbar,
} from '@/components/ui';
import { OverShortTotals } from '@/components/totals/OverShortTotals';
import type { Column, CsvColumn } from '@/components/ui';
import {
  apiError,
  dayApi,
  dayStatusVariant,
  formatRollupKey,
  outcomeVariant,
  qualityVariant,
  readinessVariant,
  storeDayBlockerAction,
  storeDayStatusLabel,
} from '@/lib/storeDays';
import type {
  Closure,
  DayCase,
  EvidenceOverride,
  HistoryItem,
  Readiness,
  Reopen,
  StoreDay,
  StoreDayAgentStep,
  Total,
} from '@/lib/storeDays';

type DetailTab =
  | 'totals'
  | 'overshort'
  | 'analysis'
  | 'closure'
  | 'cases'
  | 'errors'
  | 'history'
  | 'io'
  | 'missing';

interface DayIoLog {
  controls: {
    source_system: string;
    source_record_id: string;
    delivery_id: string;
    status: string;
    received_at: string;
    record_count: number | null;
    received_count: number | null;
    feed_status: string | null;
    amount: string | number | null;
    currency: string;
    refund_count: number | null;
    refund_amount: string | number | null;
  }[];
  imports: {
    source_system: string;
    delivery_id: string;
    received_at: string;
    store_day_records: number;
    delivery_records: number;
    delivery_processed: number;
    delivery_quarantined: number;
  }[];
  exports: {
    batch_id: string;
    destination: string;
    dataset: string;
    status: string;
    created_at: string;
    sent_at: string | null;
    acked_at: string | null;
    batch_records: number;
    store_day_records: number;
    error: string | null;
    response_ref: string | null;
    retries: number;
  }[];
}
const isPartialControlFeed = (row: DayIoLog['controls'][number]) =>
  row.feed_status?.trim().toUpperCase() === 'PARTIAL' ||
  (row.received_count != null && row.record_count != null && row.received_count < row.record_count);

interface SequenceGapRegister {
  register_id: string;
  missing: number[];
  count: number;
  dismissed: { number: number; reason: string; actor: string; decided_at: string }[];
}
interface SequenceGapPagination {
  page: number;
  page_size: number;
  total: number;
  pages: number;
}
interface DayAuditError {
  id: string;
  code: string;
  family: string;
  detection_origin: string;
  detection_rule_id: string;
  detection_rule_name: string | null;
  severity: string;
  confidence: string;
  close_impact: string;
  close_blocker_reason: string | null;
  status: string;
  override_authority: 'Store' | 'HQ' | 'Both';
  amount: string;
  exposure: string;
  currency: string | null;
  created_at: string;
  case_id: string;
  case_number: string;
  case_status: string;
  transaction_ids?: string[];
  correctable_transaction_id?: string | null;
  override_reason: string | null;
  override_requested_by: string | null;
  override_requested_at: string | null;
  override_approved_by: string | null;
  override_approved_at: string | null;
}
interface DayAuditErrorPage {
  items: DayAuditError[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

const DAY_ERROR_CSV_COLUMNS: CsvColumn<DayAuditError>[] = [
  {
    key: 'error',
    header: 'Audit error',
    csvValue: (item) =>
      `${codeLabel(item.code)} (${item.code}) · ${item.family} · ${auditOriginLabel(item.detection_origin)}`,
  },
  {
    key: 'transactions',
    header: 'Transaction ID',
    csvValue: (item) =>
      item.transaction_ids?.length ? item.transaction_ids.join(', ') : 'No linked transaction',
  },
  {
    key: 'case',
    header: 'Case',
    csvValue: (item) => `${item.case_number} (${item.case_status})`,
  },
  { key: 'status', header: 'Error status', csvValue: (item) => item.status },
  { key: 'severity', header: 'Severity', csvValue: (item) => item.severity },
  {
    key: 'rule',
    header: 'Detection rule',
    csvValue: (item) => item.detection_rule_name ?? item.detection_rule_id,
  },
  { key: 'amount', header: 'Amount', csvValue: (item) => item.amount },
  { key: 'exposure', header: 'Exposure', csvValue: (item) => item.exposure },
  {
    key: 'close-impact',
    header: 'Audit impact',
    csvValue: (item) =>
      item.close_blocker_reason
        ? `${auditImpactLabel(item.close_impact)} · ${item.close_blocker_reason}`
        : auditImpactLabel(item.close_impact),
  },
  {
    key: 'override-review',
    header: 'Override review',
    csvValue: (item) =>
      item.override_requested_by
        ? [
            item.override_approved_by
              ? `Approved by ${item.override_approved_by}${item.override_approved_at ? ` at ${formatDateTime(item.override_approved_at, { dateStyle: 'medium', timeStyle: 'short' })}` : ''}`
              : `Awaiting Finance · requested by ${item.override_requested_by}${item.override_requested_at ? ` at ${formatDateTime(item.override_requested_at, { dateStyle: 'medium', timeStyle: 'short' })}` : ''}`,
            item.override_reason,
          ]
            .filter(Boolean)
            .join(' · ')
        : '',
  },
  { key: 'created', header: 'Raised', csvValue: (item) => item.created_at },
];

const HISTORY_PAGE = 15;
const auditImpactLabel = (impact: string | null | undefined) => {
  if (impact === 'Yes' || impact === 'Blocks close') return 'Holds audit completion';
  if (impact === 'No') return 'No audit hold';
  if (impact === 'Not assessed') return 'Audit impact not assessed';
  if (impact === 'None') return 'Audit impact not set';
  return impact ? `Audit impact: ${impact}` : 'Audit impact not provided';
};
const totalKey = (t: Total) =>
  `${t.name}|${t.level}|${t.dimension ?? ''}|${t.rollup_key ?? ''}|${t.currency}`;
const hasVariance = (t: Total) => t.variance_amount !== null && Number(t.variance_amount) !== 0;
const isCalculatedMissing = (t: Total) =>
  t.comparison_status === 'MISSING_CALCULATED' || t.comparison_status === 'MISSING_BOTH';
const isDeclaredMissing = (t: Total) =>
  t.comparison_status === 'MISSING_DECLARED' || t.comparison_status === 'MISSING_BOTH';
const comparisonStatusLabel = (status?: string | null) =>
  status === 'MISSING_BOTH'
    ? 'Both sources unavailable'
    : status === 'MISSING_CALCULATED'
      ? 'Calculated source unavailable'
      : status === 'MISSING_DECLARED'
        ? 'Declared source unavailable'
        : 'Comparison unavailable';
const signed = (n: number, currency: string) => `${n > 0 ? '+' : ''}${money(n, currency)}`;
const totalSetupFlags = (total: Total) =>
  [
    total.reporting_category || total.category || null,
    total.corresponds_to_rtlog === null || total.corresponds_to_rtlog === undefined
      ? null
      : `POS value: ${total.corresponds_to_rtlog ? 'Yes' : 'No'}`,
    total.system_calculated === null || total.system_calculated === undefined
      ? null
      : `System Calc: ${total.system_calculated ? 'Yes' : 'No'}`,
    total.required_by_system ? 'System required' : null,
  ]
    .filter(Boolean)
    .join(' · ');
const needsExplaining = (t: Total) =>
  (t.outcome === 'Needs reason' || t.outcome === 'Needs case') && !t.resolved;

interface TotalGroup {
  key: string;
  title: string;
  hint: string;
  rows: Total[];
  /** Rows carry a declared amount, so they show declared, variance and tolerance. */
  compared: boolean;
  /** What a breakdown's rows are split by (Register, Tender ...), or null for store figures. */
  dimension: string | null;
}

/** How the whole-store totals are split, in reading order. */
const STORE_CATEGORIES = [
  { key: 'sales', category: 'Sales', title: 'Sales', hint: 'Sales for the whole store day.' },
  {
    key: 'returns',
    category: 'Returns',
    title: 'Returns',
    hint: 'Returns for the whole store day.',
  },
  { key: 'tender', category: 'Tender', title: 'Tender', hint: 'What customers paid with.' },
  { key: 'tax', category: 'Tax', title: 'Tax', hint: 'Tax collected on sales.' },
  {
    key: 'cash',
    category: 'Over/Short',
    title: 'Cash and over/short',
    hint: 'Cash and card counts that feed over/short.',
  },
  {
    key: 'misc',
    category: 'Miscellaneous',
    title: 'Miscellaneous',
    hint: 'Other configured store totals.',
  },
];

/** Comparisons first, then store figures, then one group per breakdown level. */
function groupTotals(totals: Total[]): TotalGroup[] {
  const byDisplayGroup = (a: Total, b: Total) =>
    (a.display_group ?? 0) - (b.display_group ?? 0) || a.name.localeCompare(b.name);
  const compared = totals.filter((t) => t.declared_amount !== null).sort(byDisplayGroup);
  const storeRows = totals.filter((t) => t.declared_amount === null && t.level === 'Store');
  const storeCategories = STORE_CATEGORIES.map((c) => ({
    ...c,
    rows: storeRows.filter((t) => (t.category ?? '') === c.category).sort(byDisplayGroup),
  }));
  const otherStore = storeRows
    .filter((t) => !STORE_CATEGORIES.some((c) => c.category === (t.category ?? '')))
    .sort(byDisplayGroup);
  const levels = Array.from(
    new Set(
      totals.filter((t) => t.declared_amount === null && t.level !== 'Store').map((t) => t.level)
    )
  ).sort();
  const groups: TotalGroup[] = [
    {
      key: 'compared',
      title: 'Balancing',
      hint: 'Calculated totals checked against a declared or control figure.',
      rows: compared,
      compared: true,
      dimension: null,
    },
    ...storeCategories.map((c) => ({
      key: `store-${c.key}`,
      title: c.title,
      hint: c.hint,
      rows: c.rows,
      compared: false,
      dimension: null,
    })),
    {
      key: 'store-other',
      title: 'Other store totals',
      hint: 'Calculated for the whole store day.',
      rows: otherStore,
      compared: false,
      dimension: null,
    },
    ...levels.map((level) => ({
      key: `level-${level}`,
      title: `By ${level.toLowerCase()}`,
      hint: `Calculated for each ${level.toLowerCase()}.`,
      rows: totals
        .filter((t) => t.declared_amount === null && t.level === level)
        .sort(
          (a, b) =>
            byDisplayGroup(a, b) ||
            (a.dimension ?? '').localeCompare(b.dimension ?? '') ||
            (a.rollup_key ?? '').localeCompare(b.rollup_key ?? '')
        ),
      compared: false,
      dimension: level,
    })),
  ];
  return groups.filter((g) => g.rows.length > 0);
}

export default function StoreDayDetailPage({
  params,
}: {
  params: Promise<{ storeId: string; date: string }>;
}) {
  const { storeId: rawStore, date } = use(params);
  const storeId = decodeURIComponent(rawStore);
  const toast = useToast();
  const { me } = useMe();
  const [day, setDay] = useState<StoreDay | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [totals, setTotals] = useState<Total[]>([]);
  const [prevTotals, setPrevTotals] = useState<{ version: number; rows: Total[] } | null>(null);
  const [versions, setVersions] = useState<number[]>([]);
  const [version, setVersion] = useState<number | null>(null);
  const [totalsGroup, setTotalsGroup] = useState<string>('all');
  const [blockers, setBlockers] = useState<string[]>([]);
  const [cases, setCases] = useState<DayCase[]>([]);
  const [closures, setClosures] = useState<Closure[]>([]);
  const [agentActivity, setAgentActivity] = useState<StoreDayAgentStep[]>([]);
  const [agentActivityTruncated, setAgentActivityTruncated] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [ioLog, setIoLog] = useState<DayIoLog>({ controls: [], imports: [], exports: [] });
  const [ioLoading, setIoLoading] = useState(false);
  const [ioError, setIoError] = useState('');
  const [gapReasons, setGapReasons] = useState<Record<string, string>>({});
  const [gapNotice, setGapNotice] = useState('');
  const [gapRanges, setGapRanges] = useState<
    Record<string, { from: string; to: string; reason: string }>
  >({});
  const [gapRangeBusy, setGapRangeBusy] = useState('');
  const [gapBusyKeys, setGapBusyKeys] = useState<string[]>([]);
  const gapBusyKeysRef = useRef(new Set<string>());
  const gapLoadSequence = useRef(0);
  const ioLoadSequence = useRef(0);
  const [overrides, setOverrides] = useState<EvidenceOverride[]>([]);
  const [rationale, setRationale] = useState('');
  const [reviewRationale, setReviewRationale] = useState('');
  const [evidenceBasis, setEvidenceBasis] = useState('');
  const [busy, setBusy] = useState(false);
  const [auditRefreshBusy, setAuditRefreshBusy] = useState(false);
  const [bankReconcileBusy, setBankReconcileBusy] = useState(false);
  const [bankSettlementDate, setBankSettlementDate] = useState(date);
  const [bankReconcileSummary, setBankReconcileSummary] = useState('');
  useEffect(() => {
    setBankSettlementDate(date);
    setBankReconcileSummary('');
  }, [date]);
  const [removeOpen, setRemoveOpen] = useState(false);
  const [retotalOpen, setRetotalOpen] = useState(false);
  const [retotalReason, setRetotalReason] = useState('');
  const [removeReason, setRemoveReason] = useState('');
  const [removeConfirmation, setRemoveConfirmation] = useState('');
  const [tab, setTab] = useState<DetailTab>('totals');
  const [linkCopied, setLinkCopied] = useState(false);
  const [onlyVariance, setOnlyVariance] = useState(false);
  const [historyType, setHistoryType] = useState('');
  const [historyQ, setHistoryQ] = useState('');
  const [historyEventTypes, setHistoryEventTypes] = useState<string[]>([]);
  const [historyPagination, setHistoryPagination] = useState({ total: 0, page: 1, pages: 1 });
  const [historyMoreBusy, setHistoryMoreBusy] = useState(false);
  const historyMoreBusyRef = useRef(false);
  const historyMoreRequestId = useRef(0);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [quality, setQuality] = useState<{ state: string; detail: string } | null>(null);
  const [reopens, setReopens] = useState<Reopen[]>([]);
  const [reopenBlockedBy, setReopenBlockedBy] = useState<string[]>([]);
  const [intradayAvailable, setIntradayAvailable] = useState(false);
  const [gaps, setGaps] = useState<SequenceGapRegister[]>([]);
  const [gapsLoading, setGapsLoading] = useState(false);
  const [gapsError, setGapsError] = useState('');
  const detailLoadSequence = useRef(0);
  const [gapPagination, setGapPagination] = useState<SequenceGapPagination>({
    page: 1,
    page_size: 100,
    total: 0,
    pages: 1,
  });
  const [dayErrors, setDayErrors] = useState<DayAuditErrorPage | null>(null);
  const [statusHistory, setStatusHistory] = useState<{
    start_date: string;
    end_date: string;
    items: {
      business_date: string;
      data_status: string;
      audit_status: string;
      not_loaded: boolean;
      partially_loaded: boolean;
      not_audited: boolean;
    }[];
    not_loaded_days: number;
    partially_loaded_days: number;
    not_audited_days: number;
  } | null>(null);
  const [statusHistoryLoading, setStatusHistoryLoading] = useState(false);
  const [statusHistoryError, setStatusHistoryError] = useState('');
  const statusHistorySequence = useRef(0);
  const [errorHistory, setErrorHistory] = useState<{
    start_date: string;
    end_date: string;
    items: { business_date: string; code: string; occurrences: number }[];
  } | null>(null);
  const [errorHistoryError, setErrorHistoryError] = useState('');
  const errorHistorySequence = useRef(0);
  const [dayErrorsView, setDayErrorsView] = useState<'open' | 'all'>('open');
  const [dayErrorsQuery, setDayErrorsQuery] = useState('');
  const [dayErrorsPage, setDayErrorsPage] = useState(1);
  const [dayErrorsLoading, setDayErrorsLoading] = useState(false);
  const [dayErrorsError, setDayErrorsError] = useState('');
  const dayErrorsSequence = useRef(0);
  const [explaining, setExplaining] = useState<Total | null>(null);
  const [explainReason, setExplainReason] = useState('');
  const [explainCase, setExplainCase] = useState('');
  const [explainCorrection, setExplainCorrection] = useState('');

  const loadSequenceGaps = useCallback(
    async (page = 1, pageSize = 100) => {
      const sequence = ++gapLoadSequence.current;
      setGapsLoading(true);
      setGapsError('');
      setGaps([]);
      setGapPagination({ page, page_size: pageSize, total: 0, pages: 1 });
      try {
        const { data } = await api.get<{
          registers: SequenceGapRegister[];
          pagination: SequenceGapPagination;
        }>(`${dayApi({ store_id: storeId, business_date: date })}/sequence-gaps`, {
          params: { page, page_size: pageSize },
        });
        if (sequence !== gapLoadSequence.current) return;
        setGaps(data.registers);
        setGapPagination(data.pagination);
      } catch (e) {
        if (sequence !== gapLoadSequence.current) return;
        setGaps([]);
        setGapPagination({ page, page_size: pageSize, total: 0, pages: 1 });
        setGapsError(apiError(e, 'Could not load missing transaction numbers.'));
      } finally {
        if (sequence === gapLoadSequence.current) setGapsLoading(false);
      }
    },
    [storeId, date]
  );

  const loadIoLog = useCallback(async () => {
    const detailSequence = detailLoadSequence.current;
    const requestSequence = ++ioLoadSequence.current;
    setIoLoading(true);
    setIoError('');
    setIoLog({ controls: [], imports: [], exports: [] });
    try {
      const { data } = await api.get<DayIoLog>(
        `${dayApi({ store_id: storeId, business_date: date })}/io-log`
      );
      if (
        detailSequence !== detailLoadSequence.current ||
        requestSequence !== ioLoadSequence.current
      ) {
        return;
      }
      setIoLog(data);
    } catch (e) {
      if (
        detailSequence !== detailLoadSequence.current ||
        requestSequence !== ioLoadSequence.current
      ) {
        return;
      }
      setIoError(apiError(e, 'Could not load this Store Day’s import/export log.'));
    } finally {
      if (
        detailSequence === detailLoadSequence.current &&
        requestSequence === ioLoadSequence.current
      ) {
        setIoLoading(false);
      }
    }
  }, [storeId, date]);

  const loadDayErrors = useCallback(async () => {
    const sequence = ++dayErrorsSequence.current;
    setDayErrorsLoading(true);
    setDayErrorsError('');
    setDayErrors(null);
    try {
      const dayPath = dayApi({ store_id: storeId, business_date: date });
      const { data } = await api.get<DayAuditErrorPage>(`${dayPath}/errors`, {
        params: {
          status: dayErrorsView,
          q: dayErrorsQuery.trim() || undefined,
          page: dayErrorsPage,
          page_size: 50,
        },
      });
      if (sequence === dayErrorsSequence.current) setDayErrors(data);
    } catch (e) {
      if (sequence !== dayErrorsSequence.current) return;
      setDayErrors(null);
      setDayErrorsError(apiError(e, 'Could not load the Store Day error list.'));
    } finally {
      if (sequence === dayErrorsSequence.current) setDayErrorsLoading(false);
    }
  }, [storeId, date, dayErrorsView, dayErrorsQuery, dayErrorsPage]);

  const loadErrorHistory = useCallback(async () => {
    const sequence = ++errorHistorySequence.current;
    setErrorHistoryError('');
    setErrorHistory(null);
    try {
      const { data } = await api.get<NonNullable<typeof errorHistory>>(
        `${dayApi({ store_id: storeId, business_date: date })}/error-history`
      );
      if (sequence === errorHistorySequence.current) setErrorHistory(data);
    } catch (e) {
      if (sequence !== errorHistorySequence.current) return;
      setErrorHistory(null);
      setErrorHistoryError(apiError(e, 'Could not load Error History.'));
    }
  }, [storeId, date]);

  const loadStatusHistory = useCallback(async () => {
    const sequence = ++statusHistorySequence.current;
    setStatusHistoryLoading(true);
    setStatusHistoryError('');
    try {
      const { data } = await api.get<NonNullable<typeof statusHistory>>(
        `${dayApi({ store_id: storeId, business_date: date })}/status-history`
      );
      if (sequence === statusHistorySequence.current) setStatusHistory(data);
    } catch (e) {
      if (sequence !== statusHistorySequence.current) return;
      setStatusHistory(null);
      setStatusHistoryError(apiError(e, 'Could not load Store Status History.'));
    } finally {
      if (sequence === statusHistorySequence.current) setStatusHistoryLoading(false);
    }
  }, [storeId, date]);

  useEffect(() => {
    if (tab !== 'errors') return;
    const timer = window.setTimeout(() => {
      void loadDayErrors();
      void loadErrorHistory();
    }, 180);
    return () => {
      window.clearTimeout(timer);
      dayErrorsSequence.current += 1;
      errorHistorySequence.current += 1;
    };
  }, [tab, loadDayErrors, loadErrorHistory]);

  useEffect(() => {
    if (tab !== 'analysis') return;
    void loadStatusHistory();
    return () => {
      statusHistorySequence.current += 1;
    };
  }, [tab, loadStatusHistory]);

  const load = useCallback(
    async (v?: number, historyFilters?: { q?: string; eventType?: string }) => {
      const sequence = ++detailLoadSequence.current;
      historyMoreRequestId.current += 1;
      historyMoreBusyRef.current = false;
      setHistoryMoreBusy(false);
      const ref = { store_id: storeId, business_date: date };
      setLoading(true);
      setError(null);
      setDay(null);
      setTotals([]);
      setPrevTotals(null);
      setVersions([]);
      setVersion(null);
      setBlockers([]);
      setCases([]);
      setClosures([]);
      setAgentActivity([]);
      setAgentActivityTruncated(false);
      setHistory([]);
      setHistoryPagination({ total: 0, page: 1, pages: 1 });
      setHistoryEventTypes([]);
      setIoLog({ controls: [], imports: [], exports: [] });
      setIoLoading(false);
      setIoError('');
      ioLoadSequence.current += 1;
      setOverrides([]);
      setReadiness(null);
      setQuality(null);
      setReopens([]);
      setReopenBlockedBy([]);
      try {
        const { data } = await api.get(dayApi(ref), {
          params: {
            ...(v ? { version: v } : {}),
            history_page: 1,
            history_page_size: HISTORY_PAGE,
            history_q: historyFilters?.q ?? undefined,
            history_event_type: historyFilters?.eventType || undefined,
          },
        });
        if (sequence !== detailLoadSequence.current) return;
        setDay(data.store_day);
        setTotals(data.totals);
        setVersions(data.versions);
        setVersion(data.selected_version);
        setBlockers(data.close_blockers);
        setCases(data.cases);
        setClosures(data.closure_requests);
        setAgentActivity(data.agent_activity ?? []);
        setAgentActivityTruncated(data.agent_activity_truncated ?? false);
        setHistory(data.history);
        setHistoryPagination(
          data.history_pagination ?? { total: data.history.length, page: 1, pages: 1 }
        );
        setHistoryEventTypes(data.history_event_types ?? []);
        void loadIoLog();
        setOverrides(data.evidence_overrides ?? []);
        setReadiness(data.readiness ?? null);
        setQuality(data.data_quality ?? null);
        setReopens(data.reopens ?? []);
        setReopenBlockedBy(data.reopen_blocked_by ?? []);
        setIntradayAvailable(data.intraday_audit_available ?? false);
        setError(null);
        // Keep missing-number review independently paged from the store-day summary.
        void loadSequenceGaps(1, 100);
        // Compare against the revision just before this one, so changes between versions are visible.
        const earlier = Math.max(
          0,
          ...(data.versions as number[]).filter((x) => x < data.selected_version)
        );
        setPrevTotals(null);
        if (earlier > 0) {
          try {
            const prev = await api.get(dayApi(ref), { params: { version: earlier } });
            if (sequence === detailLoadSequence.current) {
              setPrevTotals({ version: earlier, rows: prev.data.totals });
            }
          } catch {
            /* the comparison is a nicety; the totals themselves loaded */
          }
        }
      } catch (e) {
        if (sequence !== detailLoadSequence.current) return;
        setError(apiError(e, 'Could not open this Store Day.'));
      } finally {
        if (sequence === detailLoadSequence.current) setLoading(false);
      }
    },
    [storeId, date, loadIoLog, loadSequenceGaps]
  );
  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    const syncTabFromUrl = () => {
      const requestedTab = new URLSearchParams(window.location.search).get('tab');
      if (
        requestedTab &&
        [
          'totals',
          'overshort',
          'analysis',
          'closure',
          'cases',
          'errors',
          'history',
          'io',
          'missing',
        ].includes(requestedTab)
      ) {
        setTab(requestedTab as DetailTab);
      }
    };
    syncTabFromUrl();
    window.addEventListener('popstate', syncTabFromUrl);
    return () => window.removeEventListener('popstate', syncTabFromUrl);
  }, []);

  const selectTab = (nextTab: DetailTab) => {
    if (nextTab === tab) return;
    setTab(nextTab);
    setLinkCopied(false);
    const url = new URL(window.location.href);
    url.searchParams.set('tab', nextTab);
    window.history.pushState({}, '', url);
  };

  const copySectionLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 1800);
    } catch {
      toast('Could not copy the section link.', 'error');
    }
  };

  const exportLoadedHistory = () => {
    downloadCsv(
      `${storeId}-${date}-audit-history-loaded.csv`,
      ['Recorded at', 'Event', 'Description', 'Actor'],
      history.map((item) => [
        item.created_at,
        humanizeKey(item.event_type),
        item.description,
        actorLabel(item.actor),
      ])
    );
  };

  const exportClosureRequests = () => {
    downloadCsv(
      `${storeId}-${date}-closure-requests.csv`,
      ['Requested at', 'Status', 'Requested by', 'Evidence basis', 'Reviewed by', 'Review reason'],
      closures.map((item) => [
        item.created_at,
        item.status,
        actorLabel(item.requested_by),
        item.evidence_basis,
        actorLabel(item.reviewed_by),
        item.review_reason,
      ])
    );
  };

  const exportLoadedSequenceGaps = () => {
    const rows = gaps.flatMap((register) => [
      ...register.missing.map((number) => [
        register.register_id,
        number,
        'Needs review',
        '',
        '',
        '',
      ]),
      ...register.dismissed.map((item) => [
        register.register_id,
        item.number,
        'Not a transaction',
        item.reason,
        item.actor,
        item.decided_at,
      ]),
    ]);
    downloadCsv(
      `${storeId}-${date}-missing-transactions-loaded.csv`,
      ['Register', 'Transaction number', 'Status', 'Reason', 'Decided by', 'Decided at'],
      rows
    );
  };

  const act = async (
    path: string,
    body?: object,
    done?: () => void,
    message?: string,
    showSuccess = true
  ) => {
    setBusy(true);
    try {
      const { data } = await api.post(path, body);
      if (showSuccess)
        toast(
          message ??
            (data.transactions !== undefined
              ? `Re-totaled ${plural(data.transactions, 'transaction')}; ${plural(data.totals_created, 'total')} created.`
              : data.status === 'Closed'
                ? 'Store Day is operationally closed.'
                : `Store Day is now ${data.status}.`),
          'success'
        );
      for (const warning of (data.warnings as string[] | undefined) ?? []) toast(warning, 'info');
      done?.();
      await load();
    } catch (e) {
      toast(apiError(e, 'Action failed'), 'error');
    } finally {
      setBusy(false);
    }
  };

  const runStoreDayReconciliation = async () => {
    if (!day || viewingOld || auditRefreshBusy) return;
    setAuditRefreshBusy(true);
    try {
      const { data } = await api.post('/api/reconcile/refresh-errors', null, {
        params: { business_date: date, store_id: storeId },
      });
      await load();
      const newCases = (data.cases_created ?? 0) + (data.new_exception_detail_cases ?? 0);
      if (newCases > 0) selectTab('cases');
      toast(
        `Reconciliation completed: ${plural(data.transactions_examined ?? 0, 'unmatched transaction')} and ${plural(data.exception_details_examined ?? 0, 'existing exception transaction')} checked; ${plural(newCases, 'case')} created. Store Day close status was not changed.`,
        'success'
      );
    } catch (error) {
      toast(apiError(error, 'Could not refresh this Store Day audit.'), 'error');
    } finally {
      setAuditRefreshBusy(false);
    }
  };

  const runBankSettlementReconciliation = async () => {
    if (!day || viewingOld || !bankSettlementDate || bankReconcileBusy) return;
    setBankReconcileBusy(true);
    setBankReconcileSummary('');
    try {
      const { data } = await api.post('/api/reconcile/bank-settlements', null, {
        params: { settlement_date: bankSettlementDate, store_id: storeId },
      });
      const findingCount = Object.values(data.exceptions ?? {}).reduce(
        (total: number, count: unknown) => total + Number(count ?? 0),
        0
      );
      const summary = `${plural(data.bank_records_examined ?? 0, 'bank record')}, ${plural(data.processor_settlements_examined ?? 0, 'matched processor settlement')}, ${plural(findingCount, 'finding')}, ${plural(data.cases_created ?? 0, 'new case')}.`;
      setBankReconcileSummary(summary);
      await load();
      if (data.cases_created > 0) selectTab('cases');
      toast(`Bank settlement reconciliation completed. ${summary}`, 'success');
    } catch (error) {
      toast(apiError(error, 'Could not reconcile bank settlements.'), 'error');
    } finally {
      setBankReconcileBusy(false);
    }
  };

  const closeRemoveModal = useCallback(() => setRemoveOpen(false), []);
  const closeRetotalModal = useCallback(() => {
    setRetotalOpen(false);
    setRetotalReason('');
  }, []);
  const removeEmptyDay = async () => {
    if (!removeReason.trim() || removeConfirmation !== `${storeId}/${date}` || busy) return;
    setBusy(true);
    try {
      await api.post(`${dayApi({ store_id: storeId, business_date: date })}/delete`, {
        reason: removeReason.trim(),
        confirmation: removeConfirmation,
      });
      toast('Empty Store Day removed and recorded in the audit trail.', 'success');
      window.location.assign('/store-days');
    } catch (e) {
      toast(apiError(e, 'Could not remove this Store Day.'), 'error');
    } finally {
      setBusy(false);
    }
  };

  const loadMoreHistory = async () => {
    if (!day || historyMoreBusyRef.current || historyPagination.page >= historyPagination.pages) {
      return;
    }
    const detailSequence = detailLoadSequence.current;
    const requestId = ++historyMoreRequestId.current;
    historyMoreBusyRef.current = true;
    setHistoryMoreBusy(true);
    try {
      const { data } = await api.get(dayApi(day), {
        params: {
          version: day.audit_version || undefined,
          history_page: historyPagination.page + 1,
          history_page_size: HISTORY_PAGE,
          history_q: historyQ.trim() || undefined,
          history_event_type: historyType || undefined,
        },
      });
      if (
        requestId !== historyMoreRequestId.current ||
        detailSequence !== detailLoadSequence.current
      ) {
        return;
      }
      setHistory((current) => [...current, ...data.history]);
      setHistoryPagination(data.history_pagination);
    } catch (e) {
      if (
        requestId === historyMoreRequestId.current &&
        detailSequence === detailLoadSequence.current
      ) {
        toast(apiError(e, 'Could not load more audit history.'), 'error');
      }
    } finally {
      if (requestId === historyMoreRequestId.current) {
        historyMoreBusyRef.current = false;
        setHistoryMoreBusy(false);
      }
    }
  };

  const decideGap = async (registerId: string, number: number, decision: 'dismiss' | 'restore') => {
    const key = `${registerId}:${number}`;
    if (gapBusyKeysRef.current.has(key)) return;
    const reason = gapReasons[key]?.trim();
    if (decision === 'dismiss' && !reason) {
      toast('Enter why this transaction number is not expected.', 'error');
      return;
    }
    gapBusyKeysRef.current.add(key);
    setGapNotice('');
    setGapBusyKeys([...gapBusyKeysRef.current]);
    try {
      await api.post(
        `${dayApi({ store_id: storeId, business_date: date })}/sequence-gaps/${encodeURIComponent(registerId)}/${number}`,
        { decision, reason: reason || 'Restored to missing transaction review' }
      );
      await loadSequenceGaps(gapPagination.page, gapPagination.page_size);
      setGapReasons((current) => ({ ...current, [key]: '' }));
      setGapNotice(
        decision === 'dismiss' ? 'Gap marked as not a transaction.' : 'Gap restored to review.'
      );
    } catch (e) {
      toast(apiError(e, 'Could not update the missing transaction.'), 'error');
    } finally {
      gapBusyKeysRef.current.delete(key);
      setGapBusyKeys([...gapBusyKeysRef.current]);
    }
  };

  const setGapRange = (registerId: string, field: 'from' | 'to' | 'reason', value: string) =>
    setGapRanges((current) => ({
      ...current,
      [registerId]: {
        ...(current[registerId] ?? { from: '', to: '', reason: '' }),
        [field]: value,
      },
    }));

  const dismissGapRange = async (registerId: string) => {
    const range = gapRanges[registerId];
    const from = Number(range?.from);
    const to = Number(range?.to);
    const reason = range?.reason?.trim();
    if (!range?.from || !range?.to || !Number.isInteger(from) || !Number.isInteger(to) || !reason) {
      toast('Enter the first and last number and why the range is not expected.', 'error');
      return;
    }
    if (gapRangeBusy) return;
    setGapRangeBusy(registerId);
    setGapNotice('');
    try {
      const { data } = await api.post<{ dismissed: number }>(
        `${dayApi({ store_id: storeId, business_date: date })}/sequence-gaps/${encodeURIComponent(registerId)}/dismiss-range`,
        { transaction_number_from: from, transaction_number_to: to, reason }
      );
      await loadSequenceGaps(gapPagination.page, gapPagination.page_size);
      setGapRanges((current) => ({ ...current, [registerId]: { from: '', to: '', reason: '' } }));
      setGapNotice(`${formatNumber(data.dismissed)} gaps marked as not transactions.`);
    } catch (e) {
      toast(apiError(e, 'Could not dismiss the range.'), 'error');
    } finally {
      setGapRangeBusy('');
    }
  };

  const startExplaining = (t: Total) => {
    setExplaining(t);
    setExplainReason('');
    setExplainCase('');
    setExplainCorrection('');
  };
  const unexplained = totals.filter(needsExplaining).length;
  const pending = closures.some((c) => c.status === 'Pending');
  // Closure needs a second person: the requester cannot approve their own request.
  const ownRequest = closures.some(
    (c) => c.status === 'Pending' && !!me?.user && c.requested_by === me.user
  );
  const closed = day?.status === 'Closed';
  const canRetotal = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const canRefreshAudit = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const auditJobFailed = readiness?.audit.audit_status === 'Audit Failed';
  const retotalBlocker = readiness?.audit.retotal_blocker ?? null;
  const awaitingSourceData =
    readiness?.ingest.transactions === 0 && readiness.ingest.state !== 'Complete';
  const canReconcileBank = ['finance', 'it', 'admin'].includes(me?.role ?? '');
  const canRequestClosure = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const canApproveClosure = ['finance', 'admin'].includes(me?.role ?? '');
  const canReopen = ['finance', 'admin'].includes(me?.role ?? '');
  const canExplainVariance = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const canDecideSequenceGap = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const canAddMissingTransaction = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const audited = readiness?.ingest.state === 'Complete' && readiness.audit.state === 'Clean';
  const ruleChecksProvisional =
    readiness?.ingest.state !== 'Complete' && readiness?.audit.state === 'Clean';
  const operationalCloseReady =
    readiness?.operational_close_ready ?? readiness?.ready_to_close ?? false;
  const operationalCloseBlockers = readiness?.operational_close_blockers?.length
    ? readiness.operational_close_blockers
    : [
        ...(readiness?.source_boundary && !readiness.source_boundary.ready
          ? [`Source boundary: ${readiness.source_boundary.detail}`]
          : []),
        ...(day?.audit_version === 0
          ? ['Current Store Day totals have not been generated']
          : day?.totals_stale
            ? ['Current Store Day totals are stale']
            : []),
      ];
  const displayedOperationalCloseBlockers = operationalCloseBlockers.length
    ? operationalCloseBlockers
    : ['Wait for the source boundary and current Store Day totals.'];
  const viewingOld = !!day && version !== null && version !== day.audit_version;
  const base = day ? dayApi(day) : '';
  const reviewRegisterEventsHref = () => {
    const params = new URLSearchParams({
      store_id: storeId,
      date_from: date,
      date_to: date,
      event_type: 'day_close',
    });
    const missingRegisters = readiness?.ingest.day_close?.missing_register_ids ?? [];
    const registerFromBoundary = readiness?.source_boundary?.detail.match(
      /\bregister\s+([A-Za-z0-9._-]+)/i
    )?.[1];
    const registerId =
      missingRegisters.length === 1
        ? missingRegisters[0]
        : missingRegisters.length === 0
          ? registerFromBoundary
          : null;
    if (registerId) params.set('register_id', registerId);
    return `/register-events?${params.toString()}`;
  };

  // Totals revision view
  const outOfBalance = totals.filter(hasVariance);
  const worstByCurrency = new Map<string, Total>();
  for (const total of outOfBalance) {
    const previous = worstByCurrency.get(total.currency);
    if (
      !previous ||
      Math.abs(Number(total.variance_amount)) > Math.abs(Number(previous.variance_amount))
    ) {
      worstByCurrency.set(total.currency, total);
    }
  }
  const shownTotals = onlyVariance ? outOfBalance : totals;
  const prevAmounts = useMemo(
    () => new Map((prevTotals?.rows ?? []).map((t) => [totalKey(t), Number(t.calculated_amount)])),
    [prevTotals]
  );

  // Totals grouped by what they are: comparisons first, then store figures, then each breakdown.
  const nameColumn: Column<Total> = {
    key: 'total',
    header: 'Total',
    primary: true,
    csvValue: (t) =>
      [
        totalLabel(t.name, t),
        totalReference(t.name, t),
        t.level !== 'Store' ? `${t.level}${t.dimension ? ` · ${t.dimension}` : ''}` : '',
        t.rollup_key ? formatRollupKey(t.rollup_key) : '',
      ]
        .filter(Boolean)
        .join(' · '),
    render: (t) => (
      <>
        {totalLabel(t.name, t)}
        {totalReference(t.name, t) && (
          <small className="act-sub" style={{ display: 'block' }}>
            {totalReference(t.name, t)}
          </small>
        )}
        {t.level !== 'Store' && (
          <small className="act-sub" style={{ display: 'block' }}>
            {t.level}
            {t.dimension ? ` · ${t.dimension}` : ''}
          </small>
        )}
        {t.rollup_key && (
          <small className="act-sub" style={{ display: 'block' }}>
            {formatRollupKey(t.rollup_key)}
          </small>
        )}
        {totalSetupFlags(t) && (
          <small className="act-sub" style={{ display: 'block' }}>
            {totalSetupFlags(t)}
          </small>
        )}
      </>
    ),
  };
  const calculatedColumn: Column<Total> = {
    key: 'calc',
    header: 'Calculated',
    numeric: true,
    csvValue: (t) => (isCalculatedMissing(t) ? 'Missing' : t.calculated_amount),
    render: (t) => (isCalculatedMissing(t) ? 'Missing' : money(t.calculated_amount, t.currency)),
  };
  const changeColumns: Column<Total>[] = prevTotals
    ? [
        {
          key: 'change',
          header: `vs v${prevTotals.version}`,
          numeric: true,
          csvValue: (t) => {
            const before = prevAmounts.get(totalKey(t));
            if (before === undefined) return 'New';
            const delta = Number(t.calculated_amount) - before;
            return delta === 0 ? '' : signed(delta, t.currency);
          },
          render: (t) => {
            const before = prevAmounts.get(totalKey(t));
            if (before === undefined)
              return (
                <Badge variant="info" size="sm">
                  New
                </Badge>
              );
            const delta = Number(t.calculated_amount) - before;
            return delta === 0 ? '—' : signed(delta, t.currency);
          },
        },
      ]
    : [];
  const qualityColumn: Column<Total> = {
    key: 'quality',
    header: 'Line data quality',
    csvValue: (t) => t.data_quality ?? '',
    render: (t) =>
      t.data_quality ? (
        <Badge variant={qualityVariant(t.data_quality)} size="sm">
          {t.data_quality}
        </Badge>
      ) : (
        '—'
      ),
  };
  const historyColumn: Column<Total> = {
    key: 'history',
    header: 'Review',
    stopRowClick: true,
    csvSkip: true,
    render: (t) => {
      const params = new URLSearchParams({
        store_id: storeId,
        date_from: date,
        date_to: date,
        total_name: t.name,
        level: t.level,
      });
      if (t.dimension) params.set('dimension', t.dimension);
      return <Link href={`/totals?tab=trail&${params.toString()}`}>Total audit trail</Link>;
    },
  };
  const comparedColumns: Column<Total>[] = [
    nameColumn,
    calculatedColumn,
    ...changeColumns,
    {
      key: 'declared',
      header: 'Declared',
      numeric: true,
      csvValue: (t) => (isDeclaredMissing(t) ? 'Missing' : t.declared_amount),
      render: (t) =>
        isDeclaredMissing(t)
          ? 'Missing'
          : t.declared_amount === null
            ? '—'
            : money(t.declared_amount, t.currency),
    },
    {
      key: 'variance',
      header: 'Variance',
      numeric: true,
      csvValue: (t) => t.variance_amount,
      render: (t) =>
        t.variance_amount === null ? (
          <span title={t.comparison_status ?? undefined}>
            {comparisonStatusLabel(t.comparison_status)}
          </span>
        ) : hasVariance(t) ? (
          <span className="sd-neg">{money(t.variance_amount, t.currency)}</span>
        ) : (
          <Badge variant="success" size="sm">
            Balanced
          </Badge>
        ),
    },
    historyColumn,
    {
      key: 'outcome',
      header: 'Tolerance',
      csvValue: (t) => {
        if (!t.outcome || t.outcome === 'Balanced') return '';
        const state = t.resolved && t.explanation ? 'Explained' : t.outcome;
        return t.explanation ? `${state} · ${t.explanation.reason}` : state;
      },
      render: (t) =>
        !t.outcome || t.outcome === 'Balanced' ? (
          '—'
        ) : (
          <>
            <span
              title={
                t.tolerance
                  ? `Within ${money(t.tolerance.within_amount, t.currency)}; case above ${money(t.tolerance.case_amount, t.currency)}${t.tolerance.rule_id ? '' : ' (no rule set)'}`
                  : undefined
              }
            >
              <Badge variant={outcomeVariant(t.outcome, t.resolved)} size="sm">
                {t.resolved && t.explanation ? 'Explained' : t.outcome}
              </Badge>
            </span>
            {t.explanation && (
              <small className="act-sub" style={{ display: 'block' }}>
                {t.explanation.reason}
                {t.explanation.case_id &&
                  ` · ${cases.find((c) => c.id === t.explanation?.case_id)?.case_number ? `case ${cases.find((c) => c.id === t.explanation?.case_id)?.case_number}` : 'linked case'}`}
                {t.explanation.correction_id && ' · linked correction'}
                {' · '}
                {actorLabel(t.explanation.explained_by)}
              </small>
            )}
            {needsExplaining(t) && !viewingOld && !closed && canExplainVariance && (
              <Button size="sm" onClick={() => startExplaining(t)}>
                Explain…
              </Button>
            )}
          </>
        ),
    },
    qualityColumn,
  ];
  // A breakdown names each row by its register, tender and so on; a store figure by the total.
  const plainColumns = (dimension: string | null): Column<Total>[] => [
    dimension
      ? {
          key: 'total',
          header: dimension,
          primary: true,
          csvValue: (t) =>
            [
              t.dimension,
              t.rollup_key ? formatRollupKey(t.rollup_key) : '',
              totalLabel(t.name, t),
              totalReference(t.name, t),
            ]
              .filter(Boolean)
              .join(' · '),
          render: (t) => (
            <>
              {t.dimension ?? '—'}
              {t.rollup_key && (
                <small className="act-sub" style={{ display: 'block' }}>
                  {formatRollupKey(t.rollup_key)}
                </small>
              )}
              <small className="act-sub" style={{ display: 'block' }}>
                {totalLabel(t.name, t)}
                {totalCodes(t.name, t) ? ` (${totalCodes(t.name, t)})` : ''}
              </small>
              {totalSetupFlags(t) && (
                <small className="act-sub" style={{ display: 'block' }}>
                  {totalSetupFlags(t)}
                </small>
              )}
            </>
          ),
        }
      : nameColumn,
    calculatedColumn,
    ...changeColumns,
    historyColumn,
    qualityColumn,
  ];
  const groups = groupTotals(totals);
  const shownGroups = onlyVariance
    ? groups
        .map((g) => ({ ...g, rows: g.rows.filter(hasVariance) }))
        .filter((g) => g.rows.length > 0)
    : groups;
  const activeGroupKey =
    totalsGroup === 'all' || shownGroups.some((g) => g.key === totalsGroup)
      ? totalsGroup
      : (shownGroups.find((g) => g.rows.some(hasVariance))?.key ?? shownGroups[0]?.key ?? 'all');
  const visibleGroups =
    activeGroupKey === 'all' ? shownGroups : shownGroups.filter((g) => g.key === activeGroupKey);

  // History pages are filtered and ordered by the audit sequence on the server.
  const historyByDay = history.reduce<[string, HistoryItem[]][]>((groups, h) => {
    const label = formatDateTime(h.created_at, {
      weekday: 'short',
      year: 'numeric',
      month: 'short',
      day: 'numeric',
    });
    const last = groups[groups.length - 1];
    if (last && last[0] === label) last[1].push(h);
    else groups.push([label, [h]]);
    return groups;
  }, []);

  const steps = day
    ? [
        {
          label: 'Totals',
          note: day.totals_stale ? 'Out of date' : `Version ${day.audit_version}`,
          state: day.totals_stale ? 'warn' : totals.length > 0 || closed ? 'active' : 'todo',
        },
        {
          label: 'Audit',
          note: audited
            ? `Audited · v${day.audit_version}`
            : auditJobFailed
              ? 'Audit failed'
              : !readiness
                ? 'Waiting for readiness checks'
                : readiness.ingest.state !== 'Complete'
                  ? 'Waiting for complete source controls'
                  : 'Waiting for clean audit',
          state: audited
            ? 'done'
            : auditJobFailed
              ? 'error'
              : totals.length > 0 || closed
                ? 'warn'
                : 'todo',
        },
        {
          label: 'Operational close approval',
          note: closed ? 'Approved' : pending ? 'Awaiting approval' : 'Not requested',
          state: closed ? 'done' : pending ? 'active' : 'todo',
        },
        {
          label: 'Operational close',
          note: closed ? 'Closed · locked' : 'Open',
          state: closed ? 'done' : 'todo',
        },
      ]
    : [];

  // Financial review items and source/totals readiness, kept distinct from operations close.
  const attention: { tone: 'error' | 'warning'; content: React.ReactNode; key: string }[] = [];
  if (day) {
    if (blockers.length > 0)
      attention.push({
        key: 'blockers',
        tone: 'error',
        content: (
          <div className="stack stack-sm">
            <b>Audit, reconciliation and totals review ({blockers.length})</b>
            <ul className="summary-list">
              {blockers.map((reason, index) => {
                const action = storeDayBlockerAction(reason);
                return (
                  <li key={`${reason}-${index}`}>
                    {tidyPlurals(reason)}{' '}
                    <button
                      type="button"
                      className="link-button"
                      aria-label={`${action.label}: ${reason}`}
                      onClick={() => selectTab(action.tab)}
                    >
                      {action.label}
                    </button>
                  </li>
                );
              })}
            </ul>
            <p className="hint">
              Case and variance findings remain follow-up and do not hold Store Day operational
              close. The source boundary and current totals must still be ready.
            </p>
          </div>
        ),
      });
    if (day.totals_stale)
      attention.push({
        key: 'stale',
        tone: 'warning',
        content: (
          <>
            {retotalBlocker
              ? `New data arrived after these totals were calculated. ${retotalBlocker} ` +
                (closed
                  ? 'Restore approved rules first. Then reopen the Store Day and re-total it.'
                  : 'Restore approved rules before re-totaling the Store Day.')
              : `New data arrived after these totals were calculated. ${
                  closed
                    ? 'Reopen the store day, then re-total it.'
                    : 'Re-total the store day before closure.'
                }`}
          </>
        ),
      });
    const activeGapCount = gaps.reduce((count, register) => count + register.count, 0);
    if (activeGapCount > 0)
      attention.push({
        key: 'gaps',
        tone: 'warning',
        content: (
          <div className="stack stack-sm">
            <b>
              {activeGapCount} transaction number{activeGapCount === 1 ? ' is' : 's are'} missing
            </b>
            {gaps.map((g) => (
              <span key={g.register_id}>
                {g.register_id}: {g.missing.slice(0, 12).join(', ')}
                {g.count > 12 ? ` and ${g.count - 12} more` : ''}{' '}
                <button type="button" className="link-button" onClick={() => selectTab('missing')}>
                  Review gaps
                </button>
              </span>
            ))}
          </div>
        ),
      });
    if (overrides.length > 0)
      attention.push({
        key: 'overrides',
        tone: 'warning',
        content: (
          <div className="stack stack-sm">
            <b>
              {overrides.length} historical evidence override record
              {overrides.length > 1 ? 's' : ''} on this day
            </b>
            {overrides.map((o) => (
              <span key={`${o.case_id}-${o.requirement}`}>
                <CaseLink id={o.case_id}>{o.case_number}</CaseLink> · {o.requirement} ·{' '}
                {o.status === 'Override Pending'
                  ? `legacy approval pending; no longer actionable (${o.requested_by})`
                  : `historically approved by ${o.approved_by}`}{' '}
                · impact {caseMoney(o.financial_impact, o.currency)}
                {o.reason ? ` · ${o.reason}` : ''}
              </span>
            ))}
          </div>
        ),
      });
  }
  const openCases = cases.filter((c) => !/closed|resolved/i.test(c.status)).length;

  return (
    <div className="page-container">
      <Link href="/store-days" className="back-link">
        ← All Store Days
      </Link>
      <PageHeader
        actionsId="store-day-audit-actions"
        title={
          <span className="title-with-status">
            {`${storeId} · ${formatBusinessDate(date, { dateStyle: 'long' })}`}
            {day && (
              <Badge variant={dayStatusVariant(day.status)}>
                {storeDayStatusLabel(day.status)}
              </Badge>
            )}
          </span>
        }
        subtitle={day ? `Totals version ${day.audit_version}` : undefined}
        actions={
          day && (
            <>
              <Button variant="secondary" size="sm" onClick={copySectionLink}>
                {linkCopied ? 'Link copied' : 'Copy section link'}
              </Button>
              {me?.role === 'it' && !closed && day.audit_version === 0 && (
                <Button variant="danger" disabled={busy} onClick={() => setRemoveOpen(true)}>
                  Delete empty day…
                </Button>
              )}
              {canRetotal && !viewingOld && (
                <Button
                  disabled={busy || closed || Boolean(retotalBlocker) || awaitingSourceData}
                  title={
                    retotalBlocker ??
                    (awaitingSourceData ? 'Waiting for source data before totaling.' : undefined)
                  }
                  onClick={() => setRetotalOpen(true)}
                >
                  Re-total
                </Button>
              )}
              {canRefreshAudit && !viewingOld && intradayAvailable && (
                <Button
                  variant="secondary"
                  disabled={busy}
                  onClick={() =>
                    void act(
                      `${base}/intraday-audit`,
                      undefined,
                      undefined,
                      'Intra-day audit queued. The day stays open; findings appear as usual.'
                    )
                  }
                  title="Runs the audit rules on what has arrived so far. No AI investigation, and the day stays open."
                >
                  Audit now
                </Button>
              )}
              {canRefreshAudit && !viewingOld && (
                <Button
                  variant="secondary"
                  disabled={auditRefreshBusy || busy || !closed || auditJobFailed}
                  onClick={() => void runStoreDayReconciliation()}
                  title={
                    auditJobFailed
                      ? 'Unavailable because the last audit job failed. Review Rule checks before retrying.'
                      : closed
                        ? 'Checks source matches after close and creates cases. Does not change close status.'
                        : 'Available after the Store Day is operationally closed.'
                  }
                >
                  {auditRefreshBusy ? 'Reconciling…' : 'Run sales & source reconciliation'}
                </Button>
              )}
              {closed
                ? canReopen &&
                  !viewingOld && <Button onClick={() => selectTab('closure')}>Reopen…</Button>
                : pending
                  ? canApproveClosure &&
                    !viewingOld && (
                      <Button
                        variant="primary"
                        disabled={busy || !operationalCloseReady || ownRequest}
                        title={
                          ownRequest
                            ? 'You requested this closure; another user must approve it'
                            : !operationalCloseReady
                              ? 'Wait for the source boundary and current totals'
                              : ''
                        }
                        onClick={() => act(`${base}/close`, undefined, undefined, undefined, false)}
                      >
                        Approve operational close
                      </Button>
                    )
                  : canRequestClosure &&
                    !viewingOld && (
                      <Button variant="primary" onClick={() => selectTab('closure')}>
                        {operationalCloseReady
                          ? 'Request operational close…'
                          : 'Review close readiness'}
                      </Button>
                    )}
            </>
          )
        }
      />
      {viewingOld && (
        <Alert
          tone="info"
          action={
            <Button size="sm" onClick={() => load()}>
              Show current
            </Button>
          }
        >
          You are reviewing totals version {version}; the current version is {day?.audit_version}.
          Close decisions and re-total actions apply to current totals. Switch to the current
          version to continue.
        </Alert>
      )}
      {canRefreshAudit && !closed && (
        <p className="hint">Sales and source reconciliation runs after operational close.</p>
      )}
      {canRefreshAudit && closed && auditJobFailed && !viewingOld && (
        <p className="hint" role="note">
          Sales and source reconciliation is unavailable because the last audit job failed. Review
          the Rule checks status below before retrying.{' '}
          <Link href="/diagnostics/health">Open System Health</Link>
        </p>
      )}
      {canRetotal && retotalBlocker && !viewingOld && (
        <p className="hint" role="note">
          Re-total unavailable. {retotalBlocker}{' '}
          <Link href="/diagnostics/health">Open System Health</Link>
        </p>
      )}
      {canRetotal && awaitingSourceData && !viewingOld && !closed && !retotalBlocker && (
        <p className="hint" role="note">
          Re-total unavailable. Source transactions or a completed zero-sales control must arrive
          first.
        </p>
      )}
      {error && (
        <Alert
          tone="error"
          action={
            <Button size="sm" className="alert-close" onClick={() => load()}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}
      {loading && <SkeletonRows rows={6} />}

      {day && (
        <>
          <Card title="Status">
            <div className="sd-status">
              <ol className="sd-steps" aria-label="Store Day progress">
                {steps.map((s, i) => (
                  <li
                    key={s.label}
                    className={`sd-step ${s.state}`}
                    aria-current={s.state === 'active' ? 'step' : undefined}
                  >
                    <span className="sd-step-n">{s.state === 'done' ? '✓' : i + 1}</span>
                    <span>
                      <b>{s.label}</b>
                      <small>{s.note}</small>
                    </span>
                  </li>
                ))}
              </ol>
              {readiness && (
                <table className="sd-ready-table" aria-label="Store Day readiness">
                  <thead>
                    <tr>
                      <th scope="col">Check</th>
                      <th scope="col">Status</th>
                      <th scope="col">Detail</th>
                      <th scope="col">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        [
                          'Audit completion',
                          readiness.ingest.transactions === 0 &&
                          readiness.ingest.state !== 'Complete'
                            ? 'Awaiting source data'
                            : (readiness.audit.overall_status ??
                              (readiness.audit.state === 'Clean' &&
                              readiness.ingest.state === 'Complete'
                                ? 'Sales Audit Complete'
                                : 'Sales Audit In Progress')),
                          '',
                        ],
                        ['Source controls', readiness.ingest.state, readiness.ingest.detail],
                        ...(readiness.source_boundary
                          ? [
                              [
                                'Operational close boundary',
                                readiness.source_boundary.ready ? 'Reached' : 'Waiting',
                                readiness.source_boundary.detail,
                              ] as const,
                            ]
                          : []),
                        ...(readiness.ingest.day_close
                          ? [
                              [
                                'Store-level POS close',
                                readiness.ingest.day_close.state,
                                [
                                  readiness.ingest.day_close.missing_register_ids?.length
                                    ? `Waiting for Day Close from expected registers: ${readiness.ingest.day_close.missing_register_ids.join(', ')}`
                                    : readiness.ingest.day_close.markers
                                      ? readiness.ingest.day_close.registers &&
                                        readiness.ingest.day_close.closed_registers !==
                                          readiness.ingest.day_close.registers
                                        ? `Day Close received for ${readiness.ingest.day_close.closed_registers ?? 0} of ${readiness.ingest.day_close.registers} active registers`
                                        : `${plural(readiness.ingest.day_close.markers, 'register Day Close marker')} received`
                                      : readiness.ingest.day_close.required
                                        ? 'The required POS Day Close marker has not been received'
                                        : readiness.ingest.day_close.events
                                          ? 'Register events arrived without the store-level Day Close marker'
                                          : 'No POS register events or store-level Day Close marker received',
                                  readiness.ingest.day_close.expected_deliveries !== null &&
                                  readiness.ingest.day_close.expected_deliveries !== undefined
                                    ? `${readiness.ingest.day_close.received_deliveries ?? 0} of ${readiness.ingest.day_close.expected_deliveries} POS deliveries received`
                                    : null,
                                ]
                                  .filter(Boolean)
                                  .join('; '),
                              ] as const,
                            ]
                          : []),
                        [
                          'Rule checks',
                          ruleChecksProvisional
                            ? 'Provisional'
                            : auditStatusLabel(
                                readiness.audit.audit_status ?? readiness.audit.state
                              ),
                          ruleChecksProvisional
                            ? 'Results are provisional until complete source controls arrive.'
                            : readiness.audit.detail,
                        ],
                        [
                          'Export',
                          readiness.export.state,
                          readiness.export.records
                            ? `${plural(readiness.export.records, 'record')}, ${readiness.export.acknowledged} acknowledged`
                            : 'Nothing exported for this day',
                        ],
                      ] as const
                    ).map(([label, state, note]) => {
                      const action: { text: string; run?: () => void; href?: string } | null =
                        label === 'Store-level POS close'
                          ? { text: 'Review POS events', run: () => selectTab('analysis') }
                          : label === 'Source controls'
                            ? { text: 'Review source controls', run: () => selectTab('io') }
                            : label === 'Operational close boundary' &&
                                readiness.source_boundary?.ready === false
                              ? {
                                  text: 'Review register events',
                                  href: reviewRegisterEventsHref(),
                                }
                              : label === 'Rule checks'
                                ? ruleChecksProvisional
                                  ? { text: 'Review source controls', run: () => selectTab('io') }
                                  : (readiness.audit.missing_transactions ?? 0) > 0
                                    ? {
                                        text: 'Review missing transactions',
                                        run: () => selectTab('missing'),
                                      }
                                    : ['Not totaled', 'Out of date'].includes(readiness.audit.state)
                                      ? readiness.ingest.state === 'Complete'
                                        ? { text: 'Review totals', run: () => selectTab('totals') }
                                        : {
                                            text: 'Review source controls',
                                            run: () => selectTab('io'),
                                          }
                                      : readiness.audit.unexplained_variances > 0
                                        ? { text: 'Review totals', run: () => selectTab('totals') }
                                        : openCases > 0
                                          ? {
                                              text: 'Review audit cases',
                                              run: () => selectTab('cases'),
                                            }
                                          : null
                                : label === 'Export'
                                  ? { text: 'View delivery log', run: () => selectTab('io') }
                                  : null;
                      return (
                        <tr key={label}>
                          <th scope="row">{label}</th>
                          <td>
                            <Badge variant={readinessVariant(state)} size="sm">
                              {state}
                            </Badge>
                          </td>
                          <td>{note ? tidyPlurals(note) : '—'}</td>
                          <td className="sd-ready-action">
                            {action?.href ? (
                              <Link className="link-button" href={action.href}>
                                {action.text}
                              </Link>
                            ) : action ? (
                              <button type="button" className="link-button" onClick={action.run}>
                                {action.text}
                              </button>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                    <tr>
                      <th scope="row">Cases</th>
                      <td>
                        <Badge variant={openCases ? 'warning' : 'success'} size="sm">
                          {openCases ? 'Open' : 'Clear'}
                        </Badge>
                      </td>
                      <td>
                        {openCases} open of {cases.length}
                      </td>
                      <td className="sd-ready-action">
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => selectTab('cases')}
                        >
                          Review cases
                        </button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              )}
              {ownRequest && (
                <p className="hint">You requested closure; another user must approve it.</p>
              )}
              {!closed && pending && !ownRequest && (
                <p className="hint">A closure request is waiting for approval.</p>
              )}
            </div>
          </Card>

          {canReconcileBank && !viewingOld && (
            <Card title="Bank settlement reconciliation">
              <p className="hint" id="bank-settlement-date-help">
                Processor settlement date can differ from Store Day date (
                {formatBusinessDate(day.business_date, { dateStyle: 'long' })}).
              </p>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="bank-settlement-date">Settlement date</label>
                  <input
                    id="bank-settlement-date"
                    type="date"
                    value={bankSettlementDate}
                    aria-describedby="bank-settlement-date-help bank-settlement-date-selected"
                    onChange={(event) => setBankSettlementDate(event.target.value)}
                    disabled={bankReconcileBusy}
                  />
                  <span id="bank-settlement-date-selected" className="hint" aria-live="polite">
                    {bankSettlementDate
                      ? `Selected date: ${formatBusinessDate(bankSettlementDate, { dateStyle: 'long' })}`
                      : 'Select a settlement date.'}
                  </span>
                </div>
                <Button
                  variant="secondary"
                  disabled={bankReconcileBusy || !bankSettlementDate}
                  onClick={() => void runBankSettlementReconciliation()}
                >
                  {bankReconcileBusy ? 'Reconciling bank…' : 'Run bank reconciliation'}
                </Button>
              </div>
              {bankReconcileSummary && (
                <p className="hint" role="status">
                  {bankReconcileSummary}
                </p>
              )}
            </Card>
          )}

          {attention.length > 0 && (
            <Card title={`Needs attention (${attention.length})`}>
              <ul className="sd-attn" aria-label="Needs attention">
                {attention.map((a) => (
                  <li key={a.key} className={`sd-attn-${a.tone}`}>
                    <span className="sd-attn-mark" aria-hidden>
                      {a.tone === 'error' ? '✕' : '!'}
                    </span>
                    <div>{a.content}</div>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card>
            <Tabs
              value={tab}
              onChange={(id) => selectTab(id as DetailTab)}
              items={[
                { id: 'totals', label: 'Totals', count: totals.length },
                { id: 'overshort', label: 'Over/Short' },
                { id: 'analysis', label: 'Analysis' },
                { id: 'closure', label: 'Closure', count: closures.length },
                { id: 'cases', label: 'Cases', count: cases.length },
                { id: 'errors', label: 'Error List', count: dayErrors?.total },
                { id: 'history', label: 'History', count: history.length },
                {
                  id: 'io',
                  label: 'Import / Export',
                  count: ioLog.imports.length + ioLog.exports.length,
                },
                {
                  id: 'missing',
                  label: 'Missing transactions',
                  count: gaps.reduce((count, register) => count + register.count, 0),
                },
              ]}
            />

            {tab === 'overshort' && (
              <div className="sd-pane">
                <OverShortTotals totals={totals} />
              </div>
            )}

            {tab === 'analysis' && (
              <div className="sd-pane">
                <Card
                  title={`Store Status History · ${formatMdy(statusHistory?.start_date ?? 'last 7 days')} to ${formatMdy(statusHistory?.end_date ?? date)}`}
                >
                  <p className="hint">
                    Daily data and audit status. Days without a Store Day record are omitted.
                  </p>
                  {statusHistoryError && (
                    <Alert
                      tone="error"
                      action={
                        <Button size="sm" onClick={() => void loadStatusHistory()}>
                          Retry
                        </Button>
                      }
                    >
                      {statusHistoryError}
                    </Alert>
                  )}
                  {statusHistoryLoading ? (
                    <p role="status">Loading Store Status History…</p>
                  ) : statusHistory ? (
                    <>
                      <p aria-label="Store Status History counts">
                        Not audited: {statusHistory.not_audited_days} · Not loaded:{' '}
                        {statusHistory.not_loaded_days} · Partially loaded:{' '}
                        {statusHistory.partially_loaded_days}
                      </p>
                      {statusHistory.items.length === 0 ? (
                        <p className="hint">No Store Day records exist in this seven day period.</p>
                      ) : (
                        <div className="table-scroll">
                          <table className="data-table">
                            <thead>
                              <tr>
                                <th>Business date</th>
                                <th>Data status</th>
                                <th>Audit status</th>
                              </tr>
                            </thead>
                            <tbody>
                              {statusHistory.items.map((item) => (
                                <tr key={item.business_date}>
                                  <td>
                                    <Link
                                      href={`/store-days/${encodeURIComponent(storeId)}/${item.business_date}`}
                                    >
                                      {formatMdy(item.business_date)}
                                    </Link>
                                  </td>
                                  <td>{item.data_status}</td>
                                  <td>{item.audit_status}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </>
                  ) : null}
                </Card>
                <div className="table-scroll">
                  <table
                    className="data-table sd-analysis-table"
                    aria-label="Store Day analysis views"
                  >
                    <thead>
                      <tr>
                        <th scope="col">Review</th>
                        <th scope="col">Includes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[
                        {
                          label: 'Transactions',
                          href: `/transactions?store_id=${encodeURIComponent(storeId)}&date_from=${encodeURIComponent(date)}&date_to=${encodeURIComponent(date)}`,
                          includes: 'Sales, returns, tenders, audit errors',
                        },
                        {
                          label: 'Cashier / Register Summary',
                          href: `/summaries?tab=cashier&store_id=${encodeURIComponent(storeId)}&business_date=${encodeURIComponent(date)}&source=store-day`,
                          includes: 'Activity and cash over/short',
                        },
                        {
                          label: 'Product Summary',
                          href: `/summaries?tab=item&store_id=${encodeURIComponent(storeId)}&date_from=${encodeURIComponent(date)}&date_to=${encodeURIComponent(date)}`,
                          includes: 'Units, net sales, tax by product',
                        },
                        {
                          label: 'Tender Summary',
                          href: `/summaries?tab=tender&store_id=${encodeURIComponent(storeId)}&date_from=${encodeURIComponent(date)}&date_to=${encodeURIComponent(date)}`,
                          includes: 'Payments and refunds by tender',
                        },
                        {
                          label: 'Miscellaneous Totals',
                          href: `/totals?tab=misc&store_id=${encodeURIComponent(storeId)}&date_from=${encodeURIComponent(date)}&date_to=${encodeURIComponent(date)}`,
                          includes: 'Store, register, and cashier totals',
                        },
                        {
                          label: 'Store ACH',
                          href: `/ach?record_type=Store&store_id=${encodeURIComponent(storeId)}&business_date=${encodeURIComponent(date)}`,
                          includes: 'Store deposit adjustments',
                        },
                        {
                          label: 'Bank ACH',
                          href: `/ach?record_type=Bank&business_date=${encodeURIComponent(date)}`,
                          includes: 'Bank transfer adjustments',
                        },
                      ].map((view) => (
                        <tr key={view.label}>
                          <th scope="row">
                            <Link href={view.href}>{view.label}</Link>
                          </th>
                          <td>{view.includes}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {tab === 'totals' && (
              <div className="sd-pane">
                <div className="sd-versions">
                  <span className="hint">Totals version</span>
                  <Segmented
                    value={String(version ?? '')}
                    onChange={(v) => load(Number(v))}
                    options={versions.map((v) => ({
                      value: String(v),
                      label: `v${v}${v === day.audit_version ? ' · current' : ''}`,
                    }))}
                  />
                </div>
                {quality && quality.state !== 'Final' && quality.state !== 'Superseded' && (
                  <Alert tone={quality.state === 'Partial' ? 'error' : 'warning'}>
                    <b>These totals are {quality.state.toLowerCase()}.</b> {quality.detail}.
                  </Alert>
                )}
                <MetricGrid>
                  <MetricTile label="Need an explanation" value={unexplained} />
                  <MetricTile
                    label="Out of balance"
                    value={totals.length === 0 ? '-' : outOfBalance.length}
                  />
                  <MetricTile
                    label="Largest variance by currency"
                    value={
                      worstByCurrency.size
                        ? [...worstByCurrency.values()]
                            .map(
                              (total) =>
                                `${total.currency} ${money(total.variance_amount ?? 0, total.currency)}`
                            )
                            .join(' · ')
                        : 'No variance'
                    }
                  />
                </MetricGrid>
                <Toolbar
                  plain
                  count={
                    prevTotals
                      ? `Changes compared with v${prevTotals.version}`
                      : versions.length > 1
                        ? undefined
                        : version === 1
                          ? 'First calculation'
                          : 'No prior version available'
                  }
                >
                  <Segmented
                    value={onlyVariance ? 'variance' : 'all'}
                    onChange={(v) => setOnlyVariance(v === 'variance')}
                    options={[
                      { value: 'all', label: 'All totals' },
                      { value: 'variance', label: 'Out of balance only' },
                    ]}
                  />
                </Toolbar>
                {totals.length === 0 ? (
                  <EmptyState title="No totals for this version">
                    <p className="hint">
                      {readiness?.ingest.transactions === 0 && readiness.ingest.state !== 'Complete'
                        ? 'No source transactions have arrived. Review source controls, then re-total after the data is available.'
                        : 'Re-total the store day to calculate them.'}
                    </p>
                  </EmptyState>
                ) : shownGroups.length === 0 ? (
                  <EmptyState title="Everything balances in this version" />
                ) : (
                  <>
                    <div className="sd-group-nav" role="group" aria-label="Total groups">
                      <Segmented
                        value={activeGroupKey}
                        onChange={(v) => setTotalsGroup(v)}
                        options={[
                          ...shownGroups.map((g) => {
                            const off = g.rows.filter(hasVariance).length;
                            return {
                              value: g.key,
                              label: `${g.title} ${g.rows.length}${off ? ` · ${off} off` : ''}`,
                            };
                          }),
                          { value: 'all', label: 'Show all' },
                        ]}
                      />
                    </div>
                    {visibleGroups.map((g) => (
                      <section key={g.key} className="sd-group" aria-label={g.title}>
                        <h3>
                          {g.title} <span className="hint">{g.rows.length}</span>
                        </h3>
                        <p className="hint">{g.hint}</p>
                        <DataTable
                          columns={g.compared ? comparedColumns : plainColumns(g.dimension)}
                          rows={g.rows}
                          rowKey={(t) => t.id}
                          rowClassName={(t) => (hasVariance(t) ? 'sd-row-bad' : '')}
                        />
                      </section>
                    ))}
                  </>
                )}
                {explaining && (
                  <div className="sd-section">
                    <h3>
                      Explain the {money(explaining.variance_amount ?? 0, explaining.currency)}{' '}
                      variance on {totalLabel(explaining.name, explaining)}
                    </h3>
                    <p className="hint">
                      {explaining.outcome === 'Needs case'
                        ? 'This variance is above the case threshold. Give the reason and link the case or correction that resolves it.'
                        : 'This variance is outside tolerance. Give the reason it is acceptable.'}{' '}
                      The explanation stays with the variance while its amount is unchanged.
                    </p>
                    <div className="form-row">
                      <div className="grow">
                        <Field label="Reason">
                          <input
                            value={explainReason}
                            onChange={(e) => setExplainReason(e.target.value)}
                            placeholder="For example: deposit posted the next day"
                          />
                        </Field>
                      </div>
                      <Field label="Case">
                        <select
                          value={explainCase}
                          onChange={(e) => setExplainCase(e.target.value)}
                        >
                          <option value="">None</option>
                          {cases.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.case_number} · {c.case_type}
                            </option>
                          ))}
                        </select>
                      </Field>
                      <Field label="Correction ID">
                        <input
                          value={explainCorrection}
                          onChange={(e) => setExplainCorrection(e.target.value)}
                          placeholder="Optional correction ID"
                        />
                        <Link href="/corrections" target="_blank" rel="noreferrer">
                          Find correction ID
                        </Link>
                      </Field>
                    </div>
                    <div className="cluster">
                      <Button
                        variant="primary"
                        disabled={
                          busy ||
                          !explainReason.trim() ||
                          (explaining.outcome === 'Needs case' &&
                            !explainCase &&
                            !explainCorrection.trim())
                        }
                        onClick={() =>
                          act(
                            `${base}/variance-explanations`,
                            {
                              total_id: explaining.id,
                              reason: explainReason,
                              case_id: explainCase || null,
                              correction_id: explainCorrection.trim() || null,
                            },
                            () => setExplaining(null),
                            'Variance explained.',
                            false
                          )
                        }
                      >
                        Save explanation
                      </Button>
                      <Button onClick={() => setExplaining(null)}>Cancel</Button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {tab === 'closure' && (
              <div className="sd-pane">
                {closed ? (
                  <div className="sd-section">
                    <h3>Reopen this Store Day</h3>
                    <p className="hint">
                      Reopening unlocks the day so it can be re-totaled. A reason is required and is
                      written to the reopen history.
                    </p>
                    {reopenBlockedBy.length > 0 && (
                      <Alert tone="warning">
                        <b>This Store Day cannot be reopened.</b> {reopenBlockedBy.join(' · ')}.
                      </Alert>
                    )}
                    {canReopen && !viewingOld ? (
                      <div className="form-row">
                        <div className="grow">
                          <Field label="Reopen rationale">
                            <input
                              value={rationale}
                              onChange={(e) => setRationale(e.target.value)}
                              placeholder="Why does it need to reopen?"
                            />
                          </Field>
                        </div>
                        <Button
                          disabled={busy || !rationale.trim() || reopenBlockedBy.length > 0}
                          onClick={() =>
                            act(`${base}/reopen`, { rationale }, () => setRationale(''))
                          }
                        >
                          Reopen
                        </Button>
                      </div>
                    ) : (
                      <p className="hint">
                        Finance approval is required to reopen a closed Store Day.
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="sd-section">
                    <h3>
                      {pending
                        ? 'Closure request'
                        : operationalCloseReady && canRequestClosure && !viewingOld
                          ? 'Request operational close'
                          : operationalCloseReady
                            ? 'Operational close'
                            : 'Close readiness'}
                    </h3>
                    {canRequestClosure && !viewingOld && operationalCloseReady && !pending ? (
                      <div className="form-row">
                        <div className="grow">
                          <Field label="Evidence basis">
                            <input
                              value={evidenceBasis}
                              onChange={(e) => setEvidenceBasis(e.target.value)}
                              placeholder="For example: variances explained in the linked cases"
                            />
                          </Field>
                        </div>
                        <Button
                          variant="primary"
                          disabled={busy || !operationalCloseReady || !evidenceBasis.trim()}
                          onClick={() =>
                            act(`${base}/closure-requests`, { evidence_basis: evidenceBasis }, () =>
                              setEvidenceBasis('')
                            )
                          }
                        >
                          Request operational close
                        </Button>
                      </div>
                    ) : (
                      <>
                        {!operationalCloseReady && (
                          <Alert tone="warning">
                            <b>Operational close is not ready.</b>
                            <ul className="summary-list">
                              {displayedOperationalCloseBlockers.map((blocker) => (
                                <li key={blocker}>{tidyPlurals(blocker)}</li>
                              ))}
                            </ul>
                          </Alert>
                        )}
                        {pending && <p className="hint">A closure request is awaiting approval.</p>}
                        {!canRequestClosure && !pending && (
                          <p className="hint">
                            Sales Auditors, Finance or IT can request operational close; a second
                            Finance user approves it.
                          </p>
                        )}
                      </>
                    )}
                  </div>
                )}

                <div className="sd-section">
                  <h3>Reopen history ({reopens.length})</h3>
                  {reopens.length === 0 ? (
                    <p className="cc-empty">This Store Day has never been reopened.</p>
                  ) : (
                    <DataTable
                      columns={[
                        {
                          key: 'when',
                          header: 'Reopened',
                          nowrap: true,
                          primary: true,
                          csvValue: (r: Reopen) => r.reopened_at,
                          render: (r: Reopen) => formatDateTime(r.reopened_at),
                        },
                        {
                          key: 'by',
                          header: 'By',
                          csvValue: (r: Reopen) => r.reopened_by,
                          render: (r: Reopen) => r.reopened_by,
                        },
                        {
                          key: 'why',
                          header: 'Reason',
                          csvValue: (r: Reopen) => r.reason,
                          render: (r: Reopen) => r.reason,
                        },
                        {
                          key: 'closed',
                          header: 'Had been closed by',
                          csvValue: (r: Reopen) =>
                            r.closed_by
                              ? `${r.closed_by}${r.closed_at ? ` · ${formatDateTime(r.closed_at, { dateStyle: 'medium' })}` : ''}`
                              : '',
                          render: (r: Reopen) =>
                            r.closed_by
                              ? `${r.closed_by}${r.closed_at ? ` · ${formatDateTime(r.closed_at, { dateStyle: 'medium' })}` : ''}`
                              : '—',
                        },
                        {
                          key: 'ver',
                          header: 'Totals version',
                          numeric: true,
                          csvValue: (r: Reopen) => r.audit_version ?? '',
                          render: (r: Reopen) => (r.audit_version ? `v${r.audit_version}` : '—'),
                        },
                      ]}
                      rows={reopens}
                      rowKey={(r: Reopen) => r.id}
                      csvFileName={`${storeId}-${date}-reopen-history.csv`}
                    />
                  )}
                </div>

                <section className="sd-section" aria-labelledby="store-day-agent-activity-title">
                  <h3 id="store-day-agent-activity-title">
                    Store Day Agent activity ({agentActivity.length})
                  </h3>
                  {agentActivity.length === 0 ? (
                    <p className="cc-empty">No Store Day Agent actions recorded.</p>
                  ) : (
                    <DataTable
                      className="sd-agent-activity"
                      columns={[
                        {
                          key: 'step',
                          header: 'Step',
                          primary: true,
                          render: (step: StoreDayAgentStep) => step.step,
                        },
                        {
                          key: 'outcome',
                          header: 'Outcome',
                          render: (step: StoreDayAgentStep) => (
                            <Badge
                              size="sm"
                              variant={
                                /breach/i.test(step.outcome)
                                  ? 'error'
                                  : /passed|closed|recalculated|opened|withinthreshold/i.test(
                                        step.outcome
                                      )
                                    ? 'success'
                                    : /skip|not evaluated/i.test(step.outcome)
                                      ? 'warning'
                                      : 'secondary'
                              }
                            >
                              {humanizeKey(step.outcome)}
                            </Badge>
                          ),
                        },
                        {
                          key: 'evidence',
                          header: 'Recorded basis',
                          render: (step: StoreDayAgentStep) => (
                            <div className="stack stack-xs">
                              {step.audit_version !== null && (
                                <span>Totals version {step.audit_version}</span>
                              )}
                              {step.reason && <span>{step.reason}</span>}
                              {step.source_boundary && (
                                <span>Source boundary: {step.source_boundary}</span>
                              )}
                              {step.rule_name && step.total_name && (
                                <span>Total checked: {step.total_name}</span>
                              )}
                              {step.dimensions.map((dimension, index) => (
                                <span key={`${step.id}-${index}`}>
                                  Observed{' '}
                                  {step.threshold_currency
                                    ? money(dimension.observed, step.threshold_currency)
                                    : Number.isFinite(Number(dimension.observed))
                                      ? formatNumber(Number(dimension.observed))
                                      : dimension.observed}
                                  {dimension.dimension ? ` at ${dimension.dimension}` : ''}
                                </span>
                              ))}
                              {step.comparison && step.threshold && (
                                <span>
                                  Rule threshold: {step.comparison}{' '}
                                  {step.threshold_currency
                                    ? money(step.threshold, step.threshold_currency)
                                    : step.threshold}
                                </span>
                              )}
                              {step.reason === null &&
                                !step.source_boundary &&
                                !step.rule_name &&
                                step.audit_version === null && (
                                  <span>No additional details recorded.</span>
                                )}
                            </div>
                          ),
                        },
                        {
                          key: 'recorded',
                          header: 'Recorded',
                          nowrap: true,
                          render: (step: StoreDayAgentStep) => formatDateTime(step.occurred_at),
                        },
                      ]}
                      rows={agentActivity}
                      rowKey={(step: StoreDayAgentStep) => step.id}
                    />
                  )}
                  {agentActivityTruncated && (
                    <p className="hint">Older agent activity is available in History.</p>
                  )}
                </section>

                <div className="sd-section">
                  <div className="row-between">
                    <h3>Closure requests ({closures.length})</h3>
                    {closures.length > 0 && (
                      <Button size="sm" variant="secondary" onClick={exportClosureRequests}>
                        Export closure history CSV
                      </Button>
                    )}
                  </div>
                  {closures.length === 0 ? (
                    <p className="cc-empty">No closure requests yet.</p>
                  ) : (
                    closures.map((c) => (
                      <div className="case-note" key={c.id}>
                        <Badge variant={dayStatusVariant(c.status)} size="sm">
                          {c.status}
                        </Badge>{' '}
                        <div className="act-sub">
                          {actorLabel(c.requested_by)} · {formatDateTime(c.created_at)}
                          {c.reviewed_by && (
                            <>
                              {' · '}Reviewed by {actorLabel(c.reviewed_by)}
                              {c.reviewed_at && ` · ${formatDateTime(c.reviewed_at)}`}
                            </>
                          )}
                        </div>
                        <p>{c.evidence_basis}</p>
                        {c.review_reason && <p>Review: {c.review_reason}</p>}
                        {c.status === 'Pending' && canApproveClosure && !viewingOld && (
                          <div className="form-row">
                            <div className="grow">
                              <Field label="Rejection rationale">
                                <input
                                  value={reviewRationale}
                                  onChange={(e) => setReviewRationale(e.target.value)}
                                  placeholder="Required to reject"
                                />
                              </Field>
                            </div>
                            <Button
                              disabled={busy || !reviewRationale.trim()}
                              onClick={() =>
                                act(
                                  `${base}/closure-requests/${c.id}/reject`,
                                  { rationale: reviewRationale },
                                  () => setReviewRationale('')
                                )
                              }
                            >
                              Reject request
                            </Button>
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {tab === 'cases' && (
              <div className="sd-pane">
                <DataTable
                  columns={[
                    {
                      key: 'case',
                      header: 'Case',
                      primary: true,
                      csvValue: (c) => c.case_number,
                      render: (c) => <CaseLink id={c.id}>{c.case_number}</CaseLink>,
                    },
                    {
                      key: 'type',
                      header: 'Type',
                      csvValue: (c) => c.case_type,
                      render: (c) => c.case_type,
                    },
                    {
                      key: 'status',
                      header: 'Status',
                      csvValue: (c) => c.status,
                      render: (c) => (
                        <Badge variant="secondary" size="sm">
                          {c.status}
                        </Badge>
                      ),
                    },
                    {
                      key: 'exposure',
                      header: 'Exposure',
                      numeric: true,
                      csvValue: (c) => c.exposure,
                      render: (c) => caseMoney(c.exposure, c.currency),
                    },
                  ]}
                  rows={cases}
                  rowKey={(c) => c.id}
                  emptyTitle="No cases for this Store Day"
                  csvFileName={`${storeId}-${date}-cases.csv`}
                />
              </div>
            )}

            {tab === 'errors' && (
              <div className="sd-pane">
                {errorHistory && (
                  <section aria-label="Seven day error history" className="sd-history-summary">
                    <h3>
                      Error History · {formatMdy(errorHistory.start_date)} to{' '}
                      {formatMdy(errorHistory.end_date)}
                    </h3>
                    {errorHistory.items.length === 0 ? (
                      <p className="hint">
                        No audit errors were recorded in this seven day period.
                      </p>
                    ) : (
                      <ul>
                        {errorHistory.items.map((item) => (
                          <li key={`${item.business_date}-${item.code}`}>
                            <strong>{item.code}</strong> · {item.occurrences} occurrence
                            {item.occurrences === 1 ? '' : 's'} · {formatMdy(item.business_date)}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                )}
                {errorHistoryError && (
                  <Alert
                    tone="warning"
                    action={
                      <Button size="sm" onClick={() => void loadErrorHistory()}>
                        Retry Error History
                      </Button>
                    }
                  >
                    {errorHistoryError} The error list remains available.
                  </Alert>
                )}
                <p className="hint">
                  Open findings for this Store Day. Choose a case to review its evidence.
                </p>
                <Toolbar
                  count={
                    dayErrors && dayErrors.total > dayErrors.items.length
                      ? `${dayErrors.total} matching errors`
                      : undefined
                  }
                >
                  <FilterField label="Search">
                    <input
                      className="grow"
                      type="search"
                      value={dayErrorsQuery}
                      onChange={(event) => {
                        setDayErrors(null);
                        setDayErrorsLoading(true);
                        setDayErrorsError('');
                        setDayErrorsQuery(event.target.value);
                        setDayErrorsPage(1);
                      }}
                      placeholder="Search code, family, rule, or case"
                      aria-label="Search Store Day audit errors"
                    />
                  </FilterField>
                  <FilterField label="Show">
                    <select
                      aria-label="Filter Store Day audit errors"
                      value={dayErrorsView}
                      onChange={(event) => {
                        setDayErrors(null);
                        setDayErrorsLoading(true);
                        setDayErrorsError('');
                        setDayErrorsView(event.target.value as 'open' | 'all');
                        setDayErrorsPage(1);
                      }}
                    >
                      <option value="open">Open cases</option>
                      <option value="all">All cases</option>
                    </select>
                  </FilterField>
                </Toolbar>
                {dayErrorsError && (
                  <Alert
                    tone="error"
                    action={
                      <Button
                        size="sm"
                        className="alert-close"
                        onClick={() => void loadDayErrors()}
                      >
                        Retry
                      </Button>
                    }
                  >
                    {dayErrorsError}
                  </Alert>
                )}
                <DataTable
                  columns={[
                    {
                      key: 'error',
                      header: 'Audit error',
                      primary: true,
                      render: (item: DayAuditError) => (
                        <span className="stack stack-xs">
                          <Link
                            href={`/audit-errors/${encodeURIComponent(item.code)}`}
                            title={item.code}
                          >
                            {codeLabel(item.code)}
                          </Link>
                          <small className="act-sub">
                            {item.family} · {auditOriginLabel(item.detection_origin)}
                          </small>
                          <small className="act-sub">
                            {item.detection_rule_name ?? item.detection_rule_id} · {item.severity}
                          </small>
                        </span>
                      ),
                    },
                    {
                      key: 'transactions',
                      header: 'Transaction ID',
                      stopRowClick: true,
                      render: (item: DayAuditError) =>
                        item.transaction_ids?.length ? (
                          <span className="stack stack-xs">
                            {item.transaction_ids.map((transactionId) => (
                              <Link
                                key={transactionId}
                                href={`/transactions/${encodeURIComponent(transactionId)}`}
                                aria-label={`Open transaction ${transactionId}`}
                              >
                                <code>{transactionId}</code>
                              </Link>
                            ))}
                          </span>
                        ) : (
                          'No linked transaction'
                        ),
                    },
                    {
                      key: 'case',
                      header: 'Case / status / raised',
                      render: (item: DayAuditError) => (
                        <span className="stack stack-xs">
                          <span>
                            <CaseLink id={item.case_id}>{item.case_number}</CaseLink>
                            {' · '}
                            <Link
                              href={`/cases/${encodeURIComponent(item.case_id)}#records`}
                              aria-label={`Review source transactions for case ${item.case_number}`}
                            >
                              Review records
                            </Link>
                          </span>
                          <small className="act-sub">
                            Case {item.case_status} · Finding {item.status}
                          </small>
                          <small className="act-sub">
                            Raised {formatDateTime(item.created_at)}
                          </small>
                          {item.correctable_transaction_id &&
                            ['analyst', 'finance', 'it'].includes(me?.role ?? '') && (
                              <Link
                                href={`/corrections/new?transaction_id=${encodeURIComponent(item.correctable_transaction_id)}`}
                                aria-label={`Propose correction for audit error ${item.code}`}
                              >
                                Propose correction
                              </Link>
                            )}
                        </span>
                      ),
                    },
                    {
                      key: 'amount-exposure',
                      header: 'Amount / exposure',
                      render: (item: DayAuditError) => (
                        <span className="stack stack-xs num">
                          <span>Amount · {caseMoney(item.amount, item.currency)}</span>
                          <small className="act-sub">
                            Exposure · {caseMoney(item.exposure, item.currency)}
                          </small>
                        </span>
                      ),
                    },
                    {
                      key: 'close-impact',
                      header: 'Audit impact',
                      render: (item: DayAuditError) => (
                        <span className="stack stack-xs">
                          <Badge
                            variant={item.close_impact === 'Yes' ? 'warning' : 'secondary'}
                            size="sm"
                          >
                            <span>{auditImpactLabel(item.close_impact)}</span>
                          </Badge>
                          {item.close_blocker_reason && (
                            <small className="act-sub">{item.close_blocker_reason}</small>
                          )}
                        </span>
                      ),
                    },
                    {
                      key: 'override-review',
                      header: 'Override review',
                      render: (item: DayAuditError) =>
                        item.override_requested_by ? (
                          <span className="stack stack-xs">
                            <Badge
                              variant={item.override_approved_by ? 'success' : 'warning'}
                              size="sm"
                            >
                              {item.override_approved_by ? 'Approved' : 'Awaiting Finance'}
                            </Badge>
                            <small className="act-sub">
                              {item.override_approved_by
                                ? `Approved by ${item.override_approved_by}`
                                : `Requested by ${item.override_requested_by}`}
                            </small>
                            {item.override_reason && (
                              <small className="act-sub">{item.override_reason}</small>
                            )}
                          </span>
                        ) : (
                          'No override request'
                        ),
                    },
                  ]}
                  rows={dayErrorsLoading ? null : (dayErrors?.items ?? [])}
                  rowKey={(item: DayAuditError) => item.id}
                  csvColumns={DAY_ERROR_CSV_COLUMNS}
                  emptyTitle="No audit errors for this Store Day"
                  emptyHint="Try All cases to include errors in closed cases."
                  failed={!!dayErrorsError}
                  csvFileName={`${storeId}-${date}-audit-errors-visible.csv`}
                  footer={
                    dayErrors && (
                      <Pager
                        page={dayErrors.page}
                        pages={dayErrors.pages}
                        total={dayErrors.total}
                        pageSize={dayErrors.page_size}
                        pageSizes={[50]}
                        onPage={(page) => {
                          setDayErrors(null);
                          setDayErrorsLoading(true);
                          setDayErrorsError('');
                          setDayErrorsPage(page);
                        }}
                        onPageSize={() => {}}
                      />
                    )
                  }
                />
              </div>
            )}

            {tab === 'history' && (
              <div className="sd-pane">
                {history.length === 0 ? (
                  <p className="cc-empty">No history yet.</p>
                ) : (
                  <>
                    <Toolbar count={`${historyPagination.total} events`}>
                      <Button
                        size="sm"
                        variant="secondary"
                        title="Download the audit history events loaded for the current filters."
                        onClick={exportLoadedHistory}
                      >
                        Export loaded history CSV
                      </Button>
                      <FilterField label="Search">
                        <input
                          className="grow"
                          type="search"
                          value={historyQ}
                          onChange={(e) => {
                            const q = e.target.value;
                            setHistoryQ(q);
                            void load(undefined, { q, eventType: historyType });
                          }}
                          placeholder="Search history"
                          aria-label="Search history"
                        />
                      </FilterField>
                      <FilterField label="Event">
                        <select
                          aria-label="Filter by event"
                          value={historyType}
                          onChange={(e) => {
                            const eventType = e.target.value;
                            setHistoryType(eventType);
                            void load(undefined, { q: historyQ, eventType });
                          }}
                        >
                          <option value="">All events</option>
                          {historyEventTypes.map((t) => (
                            <option key={t} value={t}>
                              {humanizeKey(t)}
                            </option>
                          ))}
                        </select>
                      </FilterField>
                    </Toolbar>
                    {history.length === 0 ? (
                      <p className="cc-empty">No events match.</p>
                    ) : (
                      historyByDay.map(([label, items]) => (
                        <Fragment key={label}>
                          <h4 className="sd-day">{label}</h4>
                          <ol className="case-timeline">
                            {items.map((h) => (
                              <li key={h.id}>
                                <time>
                                  {formatDateTime(h.created_at, {
                                    hour: '2-digit',
                                    minute: '2-digit',
                                  })}
                                </time>
                                <div>
                                  <b>{humanizeKey(h.event_type)}</b>
                                  <p>{humanizeCodesInText(h.description)}</p>
                                  <small>{actorLabel(h.actor)}</small>
                                </div>
                              </li>
                            ))}
                          </ol>
                        </Fragment>
                      ))
                    )}
                    {historyPagination.page < historyPagination.pages && (
                      <div>
                        <Button disabled={historyMoreBusy} onClick={() => void loadMoreHistory()}>
                          {historyMoreBusy
                            ? 'Loading history…'
                            : `Load next ${plural(Math.min(HISTORY_PAGE, historyPagination.total - history.length), 'event')}`}
                        </Button>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {tab === 'io' && (
              <div className="sd-pane">
                {ioError && (
                  <Alert tone="error">
                    <div className="sd-inline-alert">
                      <span>{ioError}</span>
                      <Button size="sm" variant="secondary" onClick={() => void loadIoLog()}>
                        Retry
                      </Button>
                    </div>
                  </Alert>
                )}
                <section>
                  <h3>Source control totals</h3>
                  <DataTable
                    columns={[
                      {
                        key: 'source',
                        header: 'Source',
                        primary: true,
                        csvValue: (row) => sourceLabel(row.source_system),
                        render: (row) => sourceLabel(row.source_system),
                      },
                      {
                        key: 'record',
                        header: 'Control record',
                        csvValue: (row) => row.source_record_id,
                        render: (row) => row.source_record_id,
                      },
                      {
                        key: 'count',
                        header: 'Declared transactions',
                        numeric: true,
                        csvValue: (row) => row.record_count ?? '',
                        render: (row) =>
                          row.record_count == null ? (
                            '—'
                          ) : (
                            <span>
                              <span>{formatNumber(row.record_count)}</span>
                              {row.received_count != null && (
                                <small className="source-control-feed-progress">
                                  Manifest reports {formatNumber(row.received_count)} received of{' '}
                                  {formatNumber(row.record_count)} expected
                                </small>
                              )}
                            </span>
                          ),
                      },
                      {
                        key: 'amount',
                        header: 'Declared amount',
                        numeric: true,
                        csvValue: (row) => row.amount ?? '',
                        render: (row) =>
                          row.amount == null
                            ? '—'
                            : `${row.currency} ${formatNumber(Number(row.amount))}`,
                      },
                      {
                        key: 'refunds',
                        header: 'Declared refunds',
                        csvValue: (row) =>
                          row.refund_count == null
                            ? ''
                            : `${row.refund_count} · ${row.refund_amount ?? ''}`,
                        render: (row) => {
                          if (row.refund_count == null) return '—';
                          const amount = `${row.currency} ${formatNumber(Number(row.refund_amount ?? 0))}`;
                          return `${formatNumber(row.refund_count)} · ${amount}`;
                        },
                      },
                      {
                        key: 'status',
                        header: 'Reconciliation',
                        csvValue: (row) =>
                          isPartialControlFeed(row)
                            ? 'Partial feed'
                            : row.status === 'Processed'
                              ? 'Reconciled'
                              : row.status === 'Archived'
                                ? 'Awaiting audit'
                                : row.status,
                        render: (row) => (
                          <Badge
                            variant={
                              isPartialControlFeed(row)
                                ? 'warning'
                                : row.status === 'Processed'
                                  ? 'success'
                                  : row.status === 'Archived'
                                    ? 'warning'
                                    : 'secondary'
                            }
                          >
                            {isPartialControlFeed(row)
                              ? 'Partial feed'
                              : row.status === 'Processed'
                                ? 'Reconciled'
                                : row.status === 'Archived'
                                  ? 'Awaiting audit'
                                  : row.status}
                          </Badge>
                        ),
                      },
                      {
                        key: 'received',
                        header: 'Received',
                        csvValue: (row) => row.received_at,
                        render: (row) => (
                          <time
                            className="source-control-received"
                            dateTime={row.received_at}
                            aria-label={formatDateTime(row.received_at)}
                          >
                            <span>{formatDateTime(row.received_at, { dateStyle: 'medium' })}</span>
                            <span>
                              {formatDateTime(row.received_at, {
                                hour: 'numeric',
                                minute: '2-digit',
                              })}
                            </span>
                          </time>
                        ),
                      },
                    ]}
                    rows={ioLoading ? null : ioLog.controls}
                    rowKey={(row) => `${row.source_system}:${row.source_record_id}`}
                    emptyTitle="No source control totals for this day"
                    csvFileName={`${storeId}-${date}-source-controls.csv`}
                  />
                </section>
                <section>
                  <h3>Import log</h3>
                  <p className="hint">
                    Counts show records linked to this day and the full delivery total.
                  </p>
                  <DataTable
                    columns={[
                      {
                        key: 'source',
                        header: 'Source',
                        primary: true,
                        csvValue: (row) => sourceLabel(row.source_system),
                        render: (row) => sourceLabel(row.source_system),
                      },
                      {
                        key: 'delivery',
                        header: 'Delivery',
                        csvValue: (row) => row.delivery_id,
                        render: (row) => row.delivery_id,
                      },
                      {
                        key: 'received',
                        header: 'Received',
                        csvValue: (row) => row.received_at,
                        render: (row) => formatDateTime(row.received_at),
                      },
                      {
                        key: 'day_records',
                        header: 'Store-day records',
                        numeric: true,
                        csvValue: (row) => row.store_day_records,
                        render: (row) => formatNumber(row.store_day_records),
                      },
                      {
                        key: 'delivery_records',
                        header: 'Delivery total',
                        numeric: true,
                        csvValue: (row) => row.delivery_records,
                        render: (row) => formatNumber(row.delivery_records),
                      },
                      {
                        key: 'processed',
                        header: 'Processed',
                        numeric: true,
                        csvValue: (row) => row.delivery_processed,
                        render: (row) => formatNumber(row.delivery_processed),
                      },
                      {
                        key: 'quarantined',
                        header: 'Quarantined',
                        numeric: true,
                        csvValue: (row) => row.delivery_quarantined,
                        render: (row) => formatNumber(row.delivery_quarantined),
                      },
                    ]}
                    rows={ioLoading ? null : ioLog.imports}
                    rowKey={(row) => `${row.source_system}:${row.delivery_id}`}
                    emptyTitle="No imported transactions linked to this day"
                    csvFileName={`${storeId}-${date}-import-log.csv`}
                  />
                </section>
                <section>
                  <h3>Export log</h3>
                  <p className="hint">Outbound batches containing records for this store day.</p>
                  <DataTable
                    columns={[
                      {
                        key: 'destination',
                        header: 'Destination',
                        primary: true,
                        csvValue: (row) => row.destination,
                        render: (row) => row.destination,
                      },
                      {
                        key: 'batch',
                        header: 'Batch',
                        csvValue: (row) => row.batch_id,
                        render: (row) => row.batch_id.slice(0, 8),
                      },
                      {
                        key: 'dataset',
                        header: 'Dataset',
                        csvValue: (row) => datasetLabel(row.dataset),
                        render: (row) => datasetLabel(row.dataset),
                      },
                      {
                        key: 'status',
                        header: 'Status',
                        csvValue: (row) => row.status,
                        render: (row) => (
                          <Badge
                            variant={
                              row.status === 'Acknowledged'
                                ? 'success'
                                : row.status === 'Failed'
                                  ? 'error'
                                  : 'secondary'
                            }
                          >
                            {row.status}
                          </Badge>
                        ),
                      },
                      {
                        key: 'created',
                        header: 'Created',
                        csvValue: (row) => row.created_at,
                        render: (row) => formatDateTime(row.created_at),
                      },
                      {
                        key: 'day_records',
                        header: 'Store-day records',
                        numeric: true,
                        csvValue: (row) => row.store_day_records,
                        render: (row) => formatNumber(row.store_day_records),
                      },
                      {
                        key: 'batch_records',
                        header: 'Batch total',
                        numeric: true,
                        csvValue: (row) => row.batch_records,
                        render: (row) => formatNumber(row.batch_records),
                      },
                      {
                        key: 'ack',
                        header: 'Acknowledged',
                        csvValue: (row) => row.acked_at ?? row.response_ref ?? '',
                        render: (row) =>
                          row.acked_at ? formatDateTime(row.acked_at) : row.response_ref || '—',
                      },
                      {
                        key: 'error',
                        header: 'Error',
                        csvValue: (row) => row.error ?? '',
                        render: (row) => row.error || '—',
                      },
                      {
                        key: 'sent',
                        header: 'Sent',
                        csvValue: (row) => row.sent_at ?? '',
                        render: (row) => (row.sent_at ? formatDateTime(row.sent_at) : '—'),
                      },
                      {
                        key: 'retries',
                        header: 'Retries',
                        numeric: true,
                        csvValue: (row) => row.retries,
                        render: (row) => formatNumber(row.retries),
                      },
                    ]}
                    rows={ioLoading ? null : ioLog.exports}
                    rowKey={(row) => row.batch_id}
                    emptyTitle="No exports for this store day"
                    csvFileName={`${storeId}-${date}-export-log.csv`}
                  />
                </section>
              </div>
            )}

            {tab === 'missing' && (
              <div className="sd-pane">
                {gapNotice && (
                  <Alert tone="success" onDismiss={() => setGapNotice('')}>
                    {gapNotice}
                  </Alert>
                )}
                <p className="hint">
                  Review missing transaction numbers. Add details for a real transaction, or dismiss
                  a false gap with a reason.
                </p>
                <Toolbar
                  plain
                  count={
                    gapsLoading
                      ? 'Loading transaction numbers…'
                      : `${plural(gaps.length, 'register group')} loaded`
                  }
                >
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={gapsLoading}
                    onClick={() =>
                      void loadSequenceGaps(gapPagination.page, gapPagination.page_size)
                    }
                  >
                    {gapsLoading ? 'Refreshing…' : 'Refresh transaction numbers'}
                  </Button>
                  {gaps.some(
                    (register) => register.missing.length || register.dismissed.length
                  ) && (
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={gapsLoading || !!gapsError}
                      title="Download the missing and dismissed transaction numbers currently loaded."
                      onClick={exportLoadedSequenceGaps}
                    >
                      Export loaded gaps CSV
                    </Button>
                  )}
                </Toolbar>
                {gapsError ? (
                  <Alert
                    tone="error"
                    action={
                      <Button
                        size="sm"
                        className="alert-close"
                        onClick={() =>
                          void loadSequenceGaps(gapPagination.page, gapPagination.page_size)
                        }
                      >
                        Retry
                      </Button>
                    }
                  >
                    {gapsError}
                  </Alert>
                ) : gapsLoading ? (
                  <p className="hint">Loading missing transaction numbers…</p>
                ) : gaps.length === 0 ? (
                  <p className="cc-empty">No missing transaction numbers were found.</p>
                ) : (
                  gaps.map((register) => (
                    <section key={register.register_id}>
                      <h3>
                        Register {register.register_id}{' '}
                        <small className="act-sub">{formatNumber(register.count)} unresolved</small>
                      </h3>
                      {canDecideSequenceGap && register.count > 1 && (
                        <div
                          className="toolbar sequence-gap-actions"
                          role="group"
                          aria-label={`Dismiss a range on register ${register.register_id}`}
                        >
                          <span className="hint">
                            Numbering jump or reset? Dismiss one unbroken run of missing numbers
                            with one reason.
                          </span>
                          {(['from', 'to'] as const).map((end) => (
                            <input
                              key={end}
                              type="number"
                              min={0}
                              className="sequence-gap-reason"
                              aria-label={
                                end === 'from' ? 'First missing number' : 'Last missing number'
                              }
                              placeholder={end === 'from' ? 'First number' : 'Last number'}
                              value={gapRanges[register.register_id]?.[end] ?? ''}
                              onChange={(event) =>
                                setGapRange(register.register_id, end, event.target.value)
                              }
                            />
                          ))}
                          <input
                            className="sequence-gap-reason"
                            aria-label="Reason the range is not expected"
                            maxLength={2000}
                            placeholder="Reason these numbers are not expected"
                            value={gapRanges[register.register_id]?.reason ?? ''}
                            onChange={(event) =>
                              setGapRange(register.register_id, 'reason', event.target.value)
                            }
                          />
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={
                              !!gapRangeBusy ||
                              !gapRanges[register.register_id]?.from ||
                              !gapRanges[register.register_id]?.to ||
                              !gapRanges[register.register_id]?.reason?.trim()
                            }
                            onClick={() => void dismissGapRange(register.register_id)}
                          >
                            {gapRangeBusy === register.register_id
                              ? 'Saving…'
                              : 'Mark range not transactions'}
                          </Button>
                        </div>
                      )}
                      {register.missing.length === 0 && register.dismissed.length === 0 ? (
                        <p className="cc-empty">No sequence gaps.</p>
                      ) : (
                        <div className="table-scroll">
                          <table className="data-table">
                            <thead>
                              <tr>
                                <th>Transaction number</th>
                                <th>Status</th>
                                <th>Reason / action</th>
                              </tr>
                            </thead>
                            <tbody>
                              {register.missing.map((number) => {
                                const key = `${register.register_id}:${number}`;
                                const params = new URLSearchParams({
                                  kind: 'MissingTransaction',
                                  store: storeId,
                                  date,
                                  register: register.register_id,
                                  transaction_number: String(number),
                                });
                                return (
                                  <tr key={number}>
                                    <td>{number}</td>
                                    <td>
                                      <Badge variant="warning">Needs review</Badge>
                                    </td>
                                    <td>
                                      <div className="toolbar sequence-gap-actions">
                                        {canAddMissingTransaction && (
                                          <Link href={`/corrections/new?${params.toString()}`}>
                                            Add transaction details
                                          </Link>
                                        )}
                                        {canDecideSequenceGap && (
                                          <>
                                            <input
                                              className="sequence-gap-reason"
                                              aria-label={`Reason for dismissing ${register.register_id} transaction ${number}`}
                                              maxLength={2000}
                                              placeholder="Reason this number is not expected"
                                              value={gapReasons[key] ?? ''}
                                              onChange={(event) =>
                                                setGapReasons((current) => ({
                                                  ...current,
                                                  [key]: event.target.value,
                                                }))
                                              }
                                            />
                                            <Button
                                              size="sm"
                                              variant="secondary"
                                              disabled={
                                                gapBusyKeys.includes(key) ||
                                                !gapReasons[key]?.trim()
                                              }
                                              onClick={() =>
                                                void decideGap(
                                                  register.register_id,
                                                  number,
                                                  'dismiss'
                                                )
                                              }
                                            >
                                              {gapBusyKeys.includes(key)
                                                ? 'Saving…'
                                                : 'Mark not a transaction'}
                                            </Button>
                                          </>
                                        )}
                                      </div>
                                    </td>
                                  </tr>
                                );
                              })}
                              {register.dismissed.map((item) => (
                                <tr key={`dismissed-${item.number}`}>
                                  <td>{item.number}</td>
                                  <td>
                                    <Badge variant="secondary">Not a transaction</Badge>
                                  </td>
                                  <td>
                                    {item.reason} · {actorLabel(item.actor)} ·{' '}
                                    {formatDateTime(item.decided_at)}{' '}
                                    {canDecideSequenceGap && (
                                      <Button
                                        size="sm"
                                        variant="secondary"
                                        disabled={gapBusyKeys.includes(
                                          `${register.register_id}:${item.number}`
                                        )}
                                        onClick={() =>
                                          void decideGap(
                                            register.register_id,
                                            item.number,
                                            'restore'
                                          )
                                        }
                                      >
                                        Restore to review
                                      </Button>
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </section>
                  ))
                )}
                {gapPagination.total > 0 && (
                  <Pager
                    page={gapPagination.page}
                    pages={gapPagination.pages}
                    total={gapPagination.total}
                    pageSize={gapPagination.page_size}
                    pageSizes={[50, 100, 200]}
                    onPage={(nextPage) => void loadSequenceGaps(nextPage, gapPagination.page_size)}
                    onPageSize={(nextPageSize) => void loadSequenceGaps(1, nextPageSize)}
                  />
                )}
              </div>
            )}
          </Card>
        </>
      )}
      {removeOpen && day && (
        <Modal
          title="Delete empty Store Day"
          onClose={closeRemoveModal}
          footer={
            <>
              <Button disabled={busy} onClick={closeRemoveModal}>
                Cancel
              </Button>
              <Button
                variant="danger"
                disabled={
                  busy || !removeReason.trim() || removeConfirmation !== `${storeId}/${date}`
                }
                onClick={() => void removeEmptyDay()}
              >
                {busy ? 'Deleting…' : 'Delete Store Day'}
              </Button>
            </>
          }
        >
          <p>
            This removes only an unclosed placeholder with no sales, register activity, cases, cash
            or ACH activity, totals, variance explanations, or closure history. Its deletion reason
            remains in the audit trail.
          </p>
          <Field label="Reason">
            <textarea
              value={removeReason}
              maxLength={2000}
              onChange={(event) => setRemoveReason(event.target.value)}
              autoFocus
            />
          </Field>
          <Field label={`Type ${storeId}/${date} to confirm`}>
            <input
              value={removeConfirmation}
              autoComplete="off"
              onChange={(event) => setRemoveConfirmation(event.target.value)}
            />
          </Field>
        </Modal>
      )}
      {retotalOpen && day && (
        <Modal
          title="Re-total Store Day"
          onClose={closeRetotalModal}
          footer={
            <>
              <Button disabled={busy} onClick={closeRetotalModal}>
                Cancel
              </Button>
              <Button
                disabled={busy || !retotalReason.trim()}
                onClick={() =>
                  void act(`${base}/retotal`, { reason: retotalReason.trim() }, closeRetotalModal)
                }
              >
                {busy ? 'Re-totaling…' : 'Re-total'}
              </Button>
            </>
          }
        >
          <p>Re-totaling creates a new immutable totals version.</p>
          <Field label="Reason">
            <textarea
              value={retotalReason}
              maxLength={2000}
              onChange={(event) => setRetotalReason(event.target.value)}
              autoFocus
              required
            />
          </Field>
        </Modal>
      )}
    </div>
  );
}
