'use client';

import { auditStatusLabel, statusLabel } from '@/lib/humanize';
import { formatBusinessDate, formatNumber } from '@/lib/preferences';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api } from '@/lib/api';
import { downloadBlob } from '@/lib/csv';
import { useToast } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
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
  PageHeader,
  PageNav,
  Pager,
  SavedViews,
  Segmented,
  Tabs,
  Toolbar,
  useNameDialog,
} from '@/components/ui';
import { StoreSelect } from '@/components/StoreSelect';
import {
  apiError,
  dayKey,
  dayPath,
  storeDayStatusLabel,
  dayStatusVariant,
  readinessVariant,
} from '@/lib/storeDays';
import type { Readiness, StoreDay } from '@/lib/storeDays';

interface LateStore {
  store_id: string;
  business_date: string;
  store_day_open: boolean;
  state: string;
  transactions: number;
  detail: string;
}
interface StuckDay extends StoreDay {
  days_open: number;
  holding_back: string[];
}
interface Attention {
  business_date: string;
  expected_stores: number;
  late_stores: LateStore[];
  late_total: number;
  late_page: number;
  late_page_size: number;
  stuck_after_days: number;
  stuck_store_days: StuckDay[];
  stuck_truncated: boolean;
  close_summary?: {
    closed_automatically: number;
    closed_by_person: number;
    open: number;
    not_opened: number;
  };
}
interface StoreDayStatusHistory {
  start_date: string;
  end_date: string;
  items: {
    business_date: string;
    open_days: number;
    not_audited_days: number;
    not_loaded_days: number;
    partially_loaded_days: number;
  }[];
  open_days: number;
  not_audited_days: number;
  not_loaded_days: number;
  partially_loaded_days: number;
}
interface FailedAuditJob {
  id: string;
  kind: string;
  store_id: string;
  business_date: string;
  attempts: number;
  error: string | null;
  failed_at: string | null;
  retry_blocker?: string | null;
}
type ListTab = 'days' | 'late' | 'stuck' | 'failed-audits' | 'status-history';
const DATA_STATUSES = ['Ready for Import', 'Loading', 'Partially Loaded', 'Fully Loaded', 'Purged'];
const SOURCE_STATUSES = ['Complete', 'Incomplete', 'Not reconciled', 'No control total', 'No data'];
const storeDayDataStatusLabel = (status: string | undefined) =>
  status === 'Ready for Import' ? 'Awaiting data' : status || '—';
const OVERALL_STATUSES = ['Sales Audit in Progress', 'Sales Audit Complete'];
const AUDIT_STATUSES = [
  'Unaudited',
  'Re-Totalling/Auditing Required',
  'Store Errors Pending',
  'HQ Errors Pending',
  'Totaled',
  'Audited',
];
interface SavedStoreDaysView {
  name: string;
  params: Record<string, string>;
}
interface Summary {
  total: number;
  by_status: Record<string, number>;
  totals_stale: number;
}
const daysAgo = (n: number) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);
const validIsoDate = (value: string | null) => {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.valueOf()) && parsed.toISOString().slice(0, 10) === value
    ? value
    : null;
};

function ReadinessBadge({
  r,
  part,
  storeDay,
}: {
  r?: Readiness;
  part: 'ingest' | 'audit' | 'export';
  storeDay?: Pick<StoreDay, 'store_id' | 'business_date' | 'totals_stale'>;
}) {
  if (!r) return <>—</>;
  const view = r[part];
  const label =
    part === 'audit' ? auditStatusLabel(r.audit.audit_status ?? r.audit.state) : view.state;
  const badgeState = part === 'audit' ? label : view.state;
  const casesHref = storeDay
    ? `/cases?${new URLSearchParams({
        store: storeDay.store_id,
        date_from: storeDay.business_date,
        date_to: storeDay.business_date,
      }).toString()}`
    : undefined;
  return (
    <span title={'detail' in view ? view.detail : `${view.records} record(s)`}>
      <Badge variant={readinessVariant(badgeState)} size="sm">
        {label}
      </Badge>
      {part === 'audit' &&
        (r.audit.open_cases > 0 || r.audit.unexplained_variances > 0 || storeDay?.totals_stale) && (
          <small className="store-day-audit-issues">
            {storeDay?.totals_stale && (
              <Link href={`${dayPath(storeDay)}?tab=totals`}>Totals out of date</Link>
            )}
            {storeDay?.totals_stale &&
              (r.audit.open_cases > 0 || r.audit.unexplained_variances > 0) &&
              ' · '}
            {r.audit.open_cases > 0 && casesHref && (
              <Link href={casesHref}>
                {formatNumber(r.audit.open_cases)} open{' '}
                {r.audit.open_cases === 1 ? 'case' : 'cases'}
              </Link>
            )}
            {r.audit.open_cases > 0 && r.audit.unexplained_variances > 0 && ' · '}
            {r.audit.unexplained_variances > 0 && storeDay && (
              <Link href={`${dayPath(storeDay)}?tab=totals`}>
                {formatNumber(r.audit.unexplained_variances)} unexplained{' '}
                {r.audit.unexplained_variances === 1 ? 'variance' : 'variances'}
              </Link>
            )}
          </small>
        )}
    </span>
  );
}

export default function StoreDaysPage() {
  const router = useRouter();
  const toast = useToast();
  const { me } = useMe();
  const canOpen = !!me && ['analyst', 'it', 'admin'].includes(me.role);
  // Only Finance and IT work failed audit jobs; analysts see the other queues but not this one.
  const canRetryAudits = !!me && ['finance', 'it', 'admin'].includes(me.role);
  const [failedJobs, setFailedJobs] = useState<FailedAuditJob[] | null>(null);
  const [failedJobsError, setFailedJobsError] = useState<string | null>(null);
  const [retryingJob, setRetryingJob] = useState<string | null>(null);
  const [days, setDays] = useState<StoreDay[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const today = new Date().toISOString().slice(0, 10);
  const [showOpen, setShowOpen] = useState(false);
  const [openStore, setOpenStore] = useState('');
  const [openDate, setOpenDate] = useState(today);
  const [busy, setBusy] = useState(false);
  // Every filter is sent to the server; the browser never holds more than one page.
  const [statusFilter, setStatusFilter] = useState('');
  const [dataStatus, setDataStatus] = useState('');
  const [sourceStatus, setSourceStatus] = useState('');
  const [auditStatus, setAuditStatus] = useState('');
  const [overallStatus, setOverallStatus] = useState('');
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [filtersReady, setFiltersReady] = useState(false);
  const [storeFilter, setStoreFilter] = useState('');
  const [dateFrom, setDateFrom] = useState(daysAgo(30));
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [hasMore, setHasMore] = useState(false);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [tab, setTab] = useState<ListTab>('days');
  const [attention, setAttention] = useState<Attention | null>(null);
  const [attentionError, setAttentionError] = useState<string | null>(null);
  const [attentionExporting, setAttentionExporting] = useState(false);
  const [attentionExportError, setAttentionExportError] = useState<string | null>(null);
  const [statusHistory, setStatusHistory] = useState<StoreDayStatusHistory | null>(null);
  const [statusHistoryLoading, setStatusHistoryLoading] = useState(false);
  const [statusHistoryError, setStatusHistoryError] = useState<string | null>(null);
  const yesterday = daysAgo(1);
  const [lateDate, setLateDate] = useState(yesterday);
  const [latePage, setLatePage] = useState(1);
  const [lateSize, setLateSize] = useState(100);
  const [stuckAfter, setStuckAfter] = useState(1);
  const [savedViews, setSavedViews] = useState<SavedStoreDaysView[]>([]);
  const [savedViewsError, setSavedViewsError] = useState(false);
  const [linkCopied, setLinkCopied] = useState(false);
  const savedViewSaveQueue = useRef<Promise<unknown>>(Promise.resolve());
  const attentionRequest = useRef(0);
  const statusHistoryRequest = useRef(0);
  const listRequest = useRef(0);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const initialQuery = (params.get('q') ?? '').slice(0, 50);
    const initialDateFrom = params.has('date_from')
      ? (validIsoDate(params.get('date_from')) ?? '')
      : daysAgo(30);
    const candidateDateTo = validIsoDate(params.get('date_to'));
    setQ(initialQuery);
    setDebouncedQ(initialQuery);
    setStoreFilter((params.get('store_id') ?? '').slice(0, 50));
    setDateFrom(initialDateFrom);
    setDateTo(
      candidateDateTo && (!initialDateFrom || candidateDateTo >= initialDateFrom)
        ? candidateDateTo
        : ''
    );
    setStatusFilter((params.get('status') ?? '').slice(0, 32));
    const requestedDataStatus = params.get('data_status') ?? '';
    const requestedSourceStatus = params.get('source_status') ?? '';
    const requestedAuditStatus = params.get('audit_status') ?? '';
    const requestedOverallStatus = params.get('overall_status') ?? '';
    setDataStatus(DATA_STATUSES.includes(requestedDataStatus) ? requestedDataStatus : '');
    setSourceStatus(
      SOURCE_STATUSES.includes(requestedSourceStatus)
        ? requestedSourceStatus
        : SOURCE_STATUSES.includes(requestedDataStatus)
          ? requestedDataStatus
          : ''
    );
    setAuditStatus(AUDIT_STATUSES.includes(requestedAuditStatus) ? requestedAuditStatus : '');
    setOverallStatus(
      OVERALL_STATUSES.includes(requestedOverallStatus) ? requestedOverallStatus : ''
    );
    const requestedTab = params.get('tab');
    if (
      requestedTab === 'days' ||
      requestedTab === 'late' ||
      requestedTab === 'stuck' ||
      requestedTab === 'failed-audits' ||
      requestedTab === 'status-history'
    )
      setTab(requestedTab);
    const requestedPageSize = Number(params.get('page_size'));
    if ([25, 50, 100, 200].includes(requestedPageSize)) setPageSize(requestedPageSize);
    const requestedPage = Number(params.get('page'));
    if (Number.isInteger(requestedPage) && requestedPage >= 1 && requestedPage <= 100_000)
      setPage(requestedPage);
    const requestedLateDate = validIsoDate(params.get('late_date'));
    if (requestedLateDate) setLateDate(requestedLateDate);
    const requestedLatePage = Number(params.get('late_page'));
    if (
      Number.isInteger(requestedLatePage) &&
      requestedLatePage >= 1 &&
      requestedLatePage <= 100_000
    )
      setLatePage(requestedLatePage);
    const requestedLateSize = Number(params.get('late_size'));
    if ([50, 100, 200, 500].includes(requestedLateSize)) setLateSize(requestedLateSize);
    const requestedStuckAfter = Number(params.get('stuck_after'));
    if ([1, 3, 7, 14].includes(requestedStuckAfter)) setStuckAfter(requestedStuckAfter);
    setFiltersReady(true);

    let localViews: SavedStoreDaysView[] = [];
    try {
      localViews = JSON.parse(localStorage.getItem('nimbus_store_days_views') || '[]');
    } catch {
      /* ignore */
    }
    api
      .get<{ views: SavedStoreDaysView[] }>('/api/me/saved-views/store_days')
      .then(async ({ data }) => {
        if (data.views.length === 0 && localViews.length > 0) {
          setSavedViews(localViews);
          await api.put('/api/me/saved-views/store_days', { views: localViews });
        } else {
          setSavedViews(data.views);
        }
        setSavedViewsError(false);
      })
      .catch(() => {
        setSavedViews(localViews);
        setSavedViewsError(true);
      });
  }, []);

  useEffect(() => {
    if (!filtersReady) return;
    const params = new URLSearchParams(window.location.search);
    const query = debouncedQ.trim();
    for (const key of [
      'q',
      'store_id',
      'date_from',
      'date_to',
      'status',
      'data_status',
      'source_status',
      'audit_status',
      'overall_status',
      'tab',
      'page_size',
      'page',
      'late_date',
      'late_page',
      'late_size',
      'stuck_after',
    ])
      params.delete(key);
    if (query) params.set('q', query);
    if (storeFilter) params.set('store_id', storeFilter);
    params.set('date_from', dateFrom);
    if (dateTo) params.set('date_to', dateTo);
    if (statusFilter) params.set('status', statusFilter);
    if (dataStatus) params.set('data_status', dataStatus);
    if (sourceStatus) params.set('source_status', sourceStatus);
    if (auditStatus) params.set('audit_status', auditStatus);
    if (overallStatus) params.set('overall_status', overallStatus);
    if (tab !== 'days') params.set('tab', tab);
    if (pageSize !== 50) params.set('page_size', String(pageSize));
    if (page > 1) params.set('page', String(page));
    if (tab === 'late' || tab === 'status-history' || lateDate !== yesterday)
      params.set('late_date', lateDate);
    if (latePage > 1) params.set('late_page', String(latePage));
    if (lateSize !== 100) params.set('late_size', String(lateSize));
    if (stuckAfter !== 1) params.set('stuck_after', String(stuckAfter));
    const queryString = params.toString();
    history.replaceState(
      null,
      '',
      queryString ? `${window.location.pathname}?${queryString}` : window.location.pathname
    );
  }, [
    filtersReady,
    debouncedQ,
    storeFilter,
    dateFrom,
    dateTo,
    statusFilter,
    dataStatus,
    sourceStatus,
    auditStatus,
    overallStatus,
    tab,
    pageSize,
    page,
    lateDate,
    latePage,
    lateSize,
    stuckAfter,
    yesterday,
  ]);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 300);
    return () => clearTimeout(t);
  }, [q]);

  const loadAttention = useCallback(async () => {
    if (!filtersReady) return;
    const request = ++attentionRequest.current;
    setAttentionError(null);
    try {
      const { data } = await api.get('/api/store-days/attention', {
        params: {
          business_date: lateDate,
          stuck_after_days: stuckAfter,
          late_page: latePage,
          late_page_size: lateSize,
        },
      });
      if (request === attentionRequest.current) {
        setAttention(data);
        setAttentionError(null);
      }
    } catch {
      if (request === attentionRequest.current) {
        setAttention(null);
        setAttentionError('Could not load store review queues. Check your connection and retry.');
      }
    }
  }, [filtersReady, lateDate, stuckAfter, latePage, lateSize]);
  useEffect(() => {
    loadAttention();
  }, [loadAttention]);

  const loadFailedJobs = useCallback(async () => {
    if (!canRetryAudits) return;
    setFailedJobsError(null);
    try {
      const { data } = await api.get<{ items: FailedAuditJob[] }>('/api/audit-jobs/failed');
      setFailedJobs(data.items);
    } catch {
      setFailedJobs(null);
      setFailedJobsError('Could not load failed audits. Check your connection and retry.');
    }
  }, [canRetryAudits]);
  useEffect(() => {
    void loadFailedJobs();
  }, [loadFailedJobs]);

  const retryJob = async (job: FailedAuditJob) => {
    setRetryingJob(job.id);
    try {
      await api.post(`/api/audit-jobs/${job.id}/retry`);
      toast(`Retrying the ${job.kind} job for ${job.store_id} on ${job.business_date}`, 'success');
    } catch (e) {
      toast(apiError(e, 'Could not retry the job'), 'error');
    } finally {
      setRetryingJob(null);
      void loadFailedJobs();
    }
  };

  const loadStatusHistory = useCallback(async () => {
    if (!filtersReady) return;
    const request = ++statusHistoryRequest.current;
    setStatusHistoryLoading(true);
    setStatusHistoryError(null);
    try {
      const { data } = await api.get<StoreDayStatusHistory>('/api/store-days/status-history', {
        params: { business_date: lateDate },
      });
      if (request === statusHistoryRequest.current) setStatusHistory(data);
    } catch (e) {
      if (request !== statusHistoryRequest.current) return;
      setStatusHistory(null);
      setStatusHistoryError(apiError(e, 'Could not load seven-day Store Status History.'));
    } finally {
      if (request === statusHistoryRequest.current) setStatusHistoryLoading(false);
    }
  }, [filtersReady, lateDate]);
  useEffect(() => {
    if (tab !== 'status-history') return;
    void loadStatusHistory();
    return () => {
      statusHistoryRequest.current += 1;
    };
  }, [tab, loadStatusHistory]);

  const load = useCallback(async () => {
    if (!filtersReady) return;
    const request = ++listRequest.current;
    setLoading(true);
    setError(null);
    setLoadFailed(false);
    setDays([]);
    setSummary(null);
    const scope = {
      store_id: storeFilter || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      q: debouncedQ.trim() || undefined,
    };
    try {
      const [list, counts] = await Promise.all([
        api.get('/api/store-days', {
          params: {
            ...scope,
            status: statusFilter || undefined,
            data_status: dataStatus || undefined,
            source_status: sourceStatus || undefined,
            audit_status: auditStatus || undefined,
            overall_status: overallStatus || undefined,
            limit: pageSize,
            page,
          },
        }),
        api.get('/api/store-days/summary', {
          params: {
            ...scope,
            data_status: dataStatus || undefined,
            source_status: sourceStatus || undefined,
            audit_status: auditStatus || undefined,
            overall_status: overallStatus || undefined,
          },
        }),
      ]);
      if (request === listRequest.current) {
        setDays(list.data);
        setHasMore(list.headers?.['x-has-more'] === 'true');
        setSummary(counts.data);
        setError(null);
        setLoadFailed(false);
      }
    } catch (cause) {
      if (request === listRequest.current) {
        setLoadFailed(true);
        setError(
          apiError(cause, 'Could not load Store Days. Check your access or connection and retry.')
        );
      }
    } finally {
      if (request === listRequest.current) setLoading(false);
    }
  }, [
    filtersReady,
    storeFilter,
    dateFrom,
    dateTo,
    debouncedQ,
    statusFilter,
    dataStatus,
    sourceStatus,
    auditStatus,
    overallStatus,
    pageSize,
    page,
  ]);
  useEffect(() => {
    load();
  }, [load]);

  const persistSavedViews = (next: SavedStoreDaysView[]) => {
    setSavedViews(next);
    try {
      localStorage.setItem('nimbus_store_days_views', JSON.stringify(next));
    } catch {
      /* ignore */
    }
    savedViewSaveQueue.current = savedViewSaveQueue.current
      .catch(() => undefined)
      .then(() => api.put('/api/me/saved-views/store_days', { views: next }))
      .then(() => setSavedViewsError(false))
      .catch(() => setSavedViewsError(true));
  };

  const currentViewParams = (): Record<string, string> => {
    const params: Record<string, string> = {
      date_from: dateFrom,
      tab,
      stuck_after: String(stuckAfter),
    };
    if (debouncedQ.trim()) params.q = debouncedQ.trim();
    if (storeFilter) params.store_id = storeFilter;
    if (dateTo) params.date_to = dateTo;
    if (statusFilter) params.status = statusFilter;
    if (dataStatus) params.data_status = dataStatus;
    if (sourceStatus) params.source_status = sourceStatus;
    if (auditStatus) params.audit_status = auditStatus;
    if (overallStatus) params.overall_status = overallStatus;
    if (pageSize !== 50) params.page_size = String(pageSize);
    if (page > 1) params.page = String(page);
    if (tab === 'late' || lateDate !== yesterday) params.late_date = lateDate;
    if (latePage > 1) params.late_page = String(latePage);
    if (lateSize !== 100) params.late_size = String(lateSize);
    return params;
  };

  const applySavedView = (view: SavedStoreDaysView) => {
    const params = view.params;
    setQ(params.q ?? '');
    setDebouncedQ(params.q ?? '');
    setStoreFilter(params.store_id ?? '');
    setDateFrom(Object.hasOwn(params, 'date_from') ? params.date_from : daysAgo(30));
    setDateTo(params.date_to ?? '');
    setStatusFilter(params.status ?? '');
    const nextDataStatus = params.data_status ?? '';
    const nextSourceStatus = params.source_status ?? '';
    const nextAuditStatus = params.audit_status ?? '';
    const nextOverallStatus = params.overall_status ?? '';
    setDataStatus(DATA_STATUSES.includes(nextDataStatus) ? nextDataStatus : '');
    setSourceStatus(
      SOURCE_STATUSES.includes(nextSourceStatus)
        ? nextSourceStatus
        : SOURCE_STATUSES.includes(nextDataStatus)
          ? nextDataStatus
          : ''
    );
    setAuditStatus(AUDIT_STATUSES.includes(nextAuditStatus) ? nextAuditStatus : '');
    setOverallStatus(OVERALL_STATUSES.includes(nextOverallStatus) ? nextOverallStatus : '');
    setTab(
      ['days', 'late', 'stuck', 'failed-audits', 'status-history'].includes(params.tab)
        ? (params.tab as ListTab)
        : 'days'
    );
    setPageSize(
      [25, 50, 100, 200].includes(Number(params.page_size)) ? Number(params.page_size) : 50
    );
    setPage(Number(params.page) > 0 && Number(params.page) <= 100_000 ? Number(params.page) : 1);
    setLateDate(validIsoDate(params.late_date ?? null) ?? yesterday);
    setLatePage(
      Number(params.late_page) > 0 && Number(params.late_page) <= 100_000
        ? Number(params.late_page)
        : 1
    );
    setLateSize(
      [50, 100, 200, 500].includes(Number(params.late_size)) ? Number(params.late_size) : 100
    );
    setStuckAfter(
      [1, 3, 7, 14].includes(Number(params.stuck_after)) ? Number(params.stuck_after) : 1
    );
  };

  const { ask: askViewName, dialog: viewNameDialog } = useNameDialog();
  const saveCurrentView = async () => {
    const name = await askViewName(
      'Name this Store Days view',
      savedViews.map((view) => view.name)
    );
    if (!name) return;
    persistSavedViews([
      ...savedViews.filter((view) => view.name.toLocaleLowerCase() !== name.toLocaleLowerCase()),
      { name, params: currentViewParams() },
    ]);
  };

  const exportAttention = async (queue: 'late' | 'stuck') => {
    setAttentionExporting(true);
    setAttentionExportError(null);
    try {
      const { data } = await api.get('/api/store-days/attention', {
        params: {
          format: 'csv',
          queue,
          business_date: lateDate,
          stuck_after_days: stuckAfter,
        },
        responseType: 'blob',
      });
      downloadBlob(`store-days-${queue}.csv`, data);
    } catch (e) {
      const statusCode = (e as { response?: { status?: number } }).response?.status;
      setAttentionExportError(
        statusCode === 413
          ? queue === 'late'
            ? 'The late-store export exceeds 50,000 rows. Narrow the date or other filters.'
            : 'The stuck-day export exceeds 50,000 rows. Increase the age threshold or narrow the filters.'
          : 'Could not download this Store Days queue.'
      );
    } finally {
      setAttentionExporting(false);
    }
  };

  /** A change to what is being listed starts again from the first page, with nothing open. */
  const refilter = (change: () => void) => {
    change();
    setPage(1);
  };
  const onPage = (next: number) => {
    setPage(next);
  };

  const statuses = summary ? Object.keys(summary.by_status).sort() : [];
  const onThisPage = useMemo(
    () => ({
      ready: days.filter((d) => d.readiness?.operational_close_ready).length,
      incomplete: days.filter((d) => d.readiness && d.readiness.ingest.state !== 'Complete').length,
      attention: days.filter((d) => d.readiness && d.readiness.audit.state !== 'Clean').length,
    }),
    [days]
  );
  const openDay = async () => {
    setBusy(true);
    try {
      const { data } = await api.post('/api/store-days', {
        store_id: openStore,
        business_date: openDate,
      });
      toast(
        `Opened ${data.store_id} · ${data.business_date}. Re-total it once its data has loaded.`,
        'success'
      );
      router.push(dayPath(data));
    } catch (e) {
      toast(apiError(e, 'Could not open the Store Day.'), 'error');
      setBusy(false);
    }
  };

  const copyWorkspaceLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 1800);
    } catch {
      toast('Could not copy the link. You can copy it from the address bar.', 'error');
    }
  };

  return (
    <div className="page-container">
      {viewNameDialog}
      <PageHeader
        title="Store Days & Totals"
        subtitle="Review totals, exceptions and close readiness by store and business date."
        actions={
          <div className="row-actions">
            <Button variant="secondary" onClick={() => void copyWorkspaceLink()}>
              {linkCopied ? 'Link copied' : 'Copy workspace link'}
            </Button>
            {canOpen && (
              <Button
                variant={showOpen ? 'secondary' : 'primary'}
                onClick={() => setShowOpen(!showOpen)}
              >
                {showOpen ? 'Cancel' : 'Open Store Day'}
              </Button>
            )}
          </div>
        }
      />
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

      {showOpen && canOpen && (
        <Card title="Open a Store Day">
          <p className="hint">
            Choose a store and business date. Re-total after the source data arrives.
          </p>
          <div className="form-row">
            <Field label="Store">
              <StoreSelect value={openStore} onChange={setOpenStore} />
            </Field>
            <Field label="Business date">
              <input
                type="date"
                value={openDate}
                max={today}
                onChange={(e) => setOpenDate(e.target.value)}
              />
            </Field>
            <Button variant="primary" disabled={busy || !openStore || !openDate} onClick={openDay}>
              {busy ? 'Opening…' : 'Open Store Day'}
            </Button>
          </div>
        </Card>
      )}

      {summary && (
        <MetricGrid>
          <MetricTile label="Store Days" value={formatNumber(summary.total)} />
          <MetricTile
            label="Not closed"
            value={formatNumber(summary.total - (summary.by_status.Closed ?? 0))}
          />
          <MetricTile
            label="Operationally closed"
            value={formatNumber(summary.by_status.Closed ?? 0)}
          />
          <MetricTile label="Totals out of date" value={formatNumber(summary.totals_stale)} />
        </MetricGrid>
      )}

      {attention?.close_summary && (
        <p className="hint">
          {attention.business_date}: {formatNumber(attention.close_summary.closed_automatically)} of{' '}
          {formatNumber(attention.expected_stores)} active stores closed automatically ·{' '}
          {formatNumber(attention.close_summary.closed_by_person)} closed by a person ·{' '}
          {formatNumber(attention.close_summary.open)} open ·{' '}
          {formatNumber(attention.close_summary.not_opened)} with no Store Day
        </p>
      )}

      <Card className="card-open">
        <Tabs
          value={tab}
          onChange={(id) => {
            setTab(id as ListTab);
          }}
          items={[
            { id: 'days', label: 'Store Days' },
            { id: 'late', label: 'Late stores', count: attention?.late_total },
            {
              id: 'stuck',
              label: 'Needs review',
              count: attention?.stuck_truncated
                ? `${formatNumber(attention.stuck_store_days.length)}+`
                : attention?.stuck_store_days.length,
            },
            ...(canRetryAudits
              ? [{ id: 'failed-audits', label: 'Failed audits', count: failedJobs?.length }]
              : []),
            {
              id: 'status-history',
              label: '7-day status history',
              count: statusHistory?.open_days,
            },
          ]}
        />
        {(tab === 'late' || tab === 'stuck') && attentionError && (
          <Alert
            tone="error"
            action={
              <Button size="sm" onClick={() => void loadAttention()}>
                Retry
              </Button>
            }
          >
            {attentionError}
          </Alert>
        )}
        {tab === 'late' && (
          <>
            <Toolbar
              count={
                attention
                  ? `${formatNumber(attention.late_total)} of ${formatNumber(attention.expected_stores)} active stores`
                  : undefined
              }
            >
              <Field label="Business date">
                <input
                  type="date"
                  value={lateDate}
                  max={today}
                  onChange={(e) => {
                    setLateDate(e.target.value);
                    setLatePage(1);
                  }}
                />
              </Field>
              <Button
                size="sm"
                disabled={attentionExporting || !attention || attention.late_total === 0}
                onClick={() => exportAttention('late')}
              >
                {attentionExporting ? 'Preparing…' : 'Download all late stores'}
              </Button>
            </Toolbar>
            {attentionExportError && <Alert tone="error">{attentionExportError}</Alert>}
            <p className="hint">
              Active stores whose data for this date is not complete: no transactions, no control
              total to check them against, or fewer transactions than the control total.
            </p>
            <DataTable
              columns={[
                {
                  key: 'store',
                  header: 'Store',
                  primary: true,
                  render: (r: LateStore) => r.store_id,
                  csvValue: (r: LateStore) => r.store_id,
                },
                {
                  key: 'state',
                  header: 'Source reconciliation',
                  render: (r: LateStore) => (
                    <Badge variant={readinessVariant(r.state)} size="sm">
                      {r.state}
                    </Badge>
                  ),
                  csvValue: (r: LateStore) => r.state,
                },
                {
                  key: 'detail',
                  header: 'Detail',
                  render: (r: LateStore) => r.detail,
                  csvValue: (r: LateStore) => r.detail,
                },
                {
                  key: 'tx',
                  header: 'Transactions',
                  numeric: true,
                  render: (r: LateStore) => r.transactions,
                  csvValue: (r: LateStore) => r.transactions,
                },
                {
                  key: 'open',
                  header: 'Store Day',
                  render: (r: LateStore) =>
                    r.store_day_open ? <Link href={dayPath(r)}>Open</Link> : 'Not opened',
                  csvValue: (r: LateStore) => (r.store_day_open ? 'Open' : 'Not opened'),
                },
              ]}
              rows={attention ? attention.late_stores : attentionError ? [] : null}
              rowKey={(r: LateStore) => r.store_id}
              failed={!!attentionError}
              csvFileName="store-days-late-visible.csv"
              emptyTitle="Every active store's data is complete for this date"
              footer={
                attention &&
                attention.late_total > 0 && (
                  <Pager
                    page={attention.late_page}
                    pages={Math.max(1, Math.ceil(attention.late_total / attention.late_page_size))}
                    total={attention.late_total}
                    pageSize={attention.late_page_size}
                    pageSizes={[50, 100, 200, 500]}
                    onPage={setLatePage}
                    onPageSize={(size) => {
                      setLateSize(size);
                      setLatePage(1);
                    }}
                  />
                )
              }
            />
          </>
        )}
        {tab === 'stuck' && (
          <>
            <Toolbar
              plain
              count={
                attention?.stuck_truncated
                  ? `Showing the oldest ${attention.stuck_store_days.length}`
                  : undefined
              }
            >
              <Button
                size="sm"
                disabled={attentionExporting || !attention?.stuck_store_days.length}
                onClick={() => exportAttention('stuck')}
              >
                {attentionExporting ? 'Preparing…' : 'Download all days needing review'}
              </Button>
            </Toolbar>
            {attentionExportError && <Alert tone="error">{attentionExportError}</Alert>}
            <p className="hint">Oldest open days and what is holding each one back.</p>
            <DataTable
              toolbar={
                <Segmented
                  value={String(stuckAfter)}
                  onChange={(v) => setStuckAfter(Number(v))}
                  options={[1, 3, 7, 14].map((n) => ({
                    value: String(n),
                    label: n === 1 ? 'All open' : `Open over ${n} days`,
                  }))}
                />
              }
              columns={[
                {
                  key: 'store',
                  header: 'Store',
                  primary: true,
                  nowrap: true,
                  stopRowClick: true,
                  render: (d: StuckDay) => <Link href={dayPath(d)}>{d.store_id}</Link>,
                  csvValue: (d: StuckDay) => d.store_id,
                },
                {
                  key: 'date',
                  header: 'Business date',
                  nowrap: true,
                  render: (d: StuckDay) => d.business_date,
                  csvValue: (d: StuckDay) => d.business_date,
                },
                {
                  key: 'age',
                  header: 'Days open',
                  numeric: true,
                  render: (d: StuckDay) => d.days_open,
                  csvValue: (d: StuckDay) => d.days_open,
                },
                {
                  key: 'why',
                  header: 'Holding it back',
                  render: (d: StuckDay) =>
                    d.holding_back.length > 0 ? (
                      <div className="sd-blocker-list" aria-label="Open blockers">
                        {d.holding_back.map((blocker) => (
                          <Badge key={blocker} variant="warning" size="sm">
                            {blocker}
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <span className="hint">No blocker details</span>
                    ),
                  csvValue: (d: StuckDay) => d.holding_back.join('; '),
                },
              ]}
              rows={attention ? attention.stuck_store_days : attentionError ? [] : null}
              rowKey={dayKey}
              failed={!!attentionError}
              onRowClick={(d: StuckDay) => router.push(dayPath(d))}
              emptyTitle="No store day has been open that long"
            />
          </>
        )}
        {tab === 'failed-audits' && canRetryAudits && (
          <>
            {failedJobsError && (
              <Alert
                tone="error"
                action={
                  <Button size="sm" onClick={() => void loadFailedJobs()}>
                    Retry
                  </Button>
                }
              >
                {failedJobsError}
              </Alert>
            )}
            <p className="hint">
              Audit jobs that failed after every attempt.{' '}
              {failedJobs?.some((job) => job.retry_blocker)
                ? 'Resolve the listed blocker before retrying the affected job.'
                : 'Retry puts one back in the queue ahead of ordinary jobs.'}
            </p>
            <DataTable
              columns={[
                {
                  key: 'store',
                  header: 'Store',
                  primary: true,
                  nowrap: true,
                  stopRowClick: true,
                  render: (j: FailedAuditJob) => (
                    <Link href={dayPath({ store_id: j.store_id, business_date: j.business_date })}>
                      {j.store_id}
                    </Link>
                  ),
                  csvValue: (j: FailedAuditJob) => j.store_id,
                },
                {
                  key: 'date',
                  header: 'Business date',
                  nowrap: true,
                  render: (j: FailedAuditJob) => j.business_date,
                  csvValue: (j: FailedAuditJob) => j.business_date,
                },
                {
                  key: 'kind',
                  header: 'Job',
                  render: (j: FailedAuditJob) => j.kind,
                  csvValue: (j: FailedAuditJob) => j.kind,
                },
                {
                  key: 'attempts',
                  header: 'Attempts',
                  numeric: true,
                  render: (j: FailedAuditJob) => j.attempts,
                  csvValue: (j: FailedAuditJob) => j.attempts,
                },
                {
                  key: 'error',
                  header: 'Error',
                  render: (j: FailedAuditJob) => j.error || '—',
                  csvValue: (j: FailedAuditJob) => j.error ?? '',
                },
                {
                  key: 'retry',
                  header: '',
                  stopRowClick: true,
                  render: (j: FailedAuditJob) =>
                    j.retry_blocker ? (
                      <div role="status">
                        <Badge variant="warning">Waiting for approved rules</Badge>
                        <small>
                          {j.retry_blocker}{' '}
                          <Link href="/diagnostics/health">View System Health</Link>
                        </small>
                      </div>
                    ) : (
                      <Button
                        size="sm"
                        disabled={retryingJob === j.id}
                        onClick={() => void retryJob(j)}
                        aria-label={`Retry ${j.kind} job for ${j.store_id} on ${j.business_date}`}
                      >
                        {retryingJob === j.id ? 'Retrying…' : 'Retry'}
                      </Button>
                    ),
                },
              ]}
              rows={failedJobs ?? (failedJobsError ? [] : null)}
              rowKey={(j: FailedAuditJob) => j.id}
              failed={!!failedJobsError}
              emptyTitle="No audit has failed"
            />
          </>
        )}
        {tab === 'status-history' && (
          <section aria-label="Seven day open Store Day history">
            <Toolbar>
              <FilterField label="Through business date">
                <input
                  type="date"
                  value={lateDate}
                  onChange={(event) => setLateDate(event.target.value)}
                />
              </FilterField>
              {statusHistoryLoading && <span role="status">Loading history…</span>}
              {statusHistory && (
                <span className="hint">
                  {statusHistory.start_date} through {statusHistory.end_date}
                </span>
              )}
            </Toolbar>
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
            {statusHistory && (
              <>
                <MetricGrid>
                  <MetricTile
                    label="Open Store Days"
                    value={formatNumber(statusHistory.open_days)}
                  />
                  <MetricTile
                    label="Not audited"
                    value={formatNumber(statusHistory.not_audited_days)}
                  />
                  <MetricTile
                    label="Not loaded"
                    value={formatNumber(statusHistory.not_loaded_days)}
                  />
                  <MetricTile
                    label="Partially loaded"
                    value={formatNumber(statusHistory.partially_loaded_days)}
                  />
                </MetricGrid>
                <div
                  className="open-day-status-chart-grid"
                  aria-label="Seven-day Store Day status trends"
                >
                  {(
                    [
                      ['Open Store Days', 'open_days'],
                      ['Not audited', 'not_audited_days'],
                      ['Not loaded', 'not_loaded_days'],
                      ['Partially loaded', 'partially_loaded_days'],
                    ] as const
                  ).map(([label, key]) => {
                    const maximum = Math.max(1, ...statusHistory.items.map((item) => item[key]));
                    return (
                      <section
                        className="open-day-status-chart"
                        key={key}
                        role="group"
                        aria-label={`${label} by business date`}
                      >
                        <h3>{label}</h3>
                        <div className="open-day-status-bars">
                          {statusHistory.items.map((item) => {
                            const value = item[key];
                            return (
                              <div
                                className="open-day-status-bar-column"
                                key={item.business_date}
                                title={`${item.business_date}: ${formatNumber(value)}`}
                              >
                                <div className="open-day-status-track" aria-hidden="true">
                                  <div
                                    className="open-day-status-bar"
                                    style={{ height: `${(value / maximum) * 100}%` }}
                                  />
                                </div>
                                <strong>{formatNumber(value)}</strong>
                                <span>{item.business_date.slice(5)}</span>
                              </div>
                            );
                          })}
                        </div>
                      </section>
                    );
                  })}
                </div>
                <DataTable
                  columns={[
                    {
                      key: 'date',
                      header: 'Business date',
                      primary: true,
                      render: (row: StoreDayStatusHistory['items'][number]) => (
                        <Link
                          href={`/store-days?date_from=${row.business_date}&date_to=${row.business_date}&tab=days`}
                        >
                          {row.business_date}
                        </Link>
                      ),
                    },
                    {
                      key: 'open',
                      header: 'Open Store Days',
                      numeric: true,
                      render: (row: StoreDayStatusHistory['items'][number]) => row.open_days,
                    },
                    {
                      key: 'audit',
                      header: 'Not audited',
                      numeric: true,
                      render: (row: StoreDayStatusHistory['items'][number]) => row.not_audited_days,
                    },
                    {
                      key: 'not-loaded',
                      header: 'Not loaded',
                      numeric: true,
                      render: (row: StoreDayStatusHistory['items'][number]) => row.not_loaded_days,
                    },
                    {
                      key: 'partial',
                      header: 'Partially loaded',
                      numeric: true,
                      render: (row: StoreDayStatusHistory['items'][number]) =>
                        row.partially_loaded_days,
                    },
                  ]}
                  rows={statusHistory.items}
                  rowKey={(row) => row.business_date}
                  emptyTitle="No open Store Days in this seven-day period"
                />
              </>
            )}
          </section>
        )}
        {tab === 'days' && (
          <>
            <Toolbar
              count={
                days.length > 0
                  ? `On this page: ${onThisPage.ready} operationally ready · ${onThisPage.incomplete} needing source follow-up · ${onThisPage.attention} needing audit follow-up`
                  : undefined
              }
              more={
                <>
                  <FilterField label="Data status">
                    <select
                      value={dataStatus}
                      onChange={(e) => refilter(() => setDataStatus(e.target.value))}
                    >
                      <option value="">Any</option>
                      {DATA_STATUSES.map((value) => (
                        <option key={value} value={value}>
                          {storeDayDataStatusLabel(value)}
                        </option>
                      ))}
                    </select>
                  </FilterField>
                  <FilterField label="Source reconciliation">
                    <select
                      value={sourceStatus}
                      onChange={(e) => refilter(() => setSourceStatus(e.target.value))}
                    >
                      <option value="">Any</option>
                      {SOURCE_STATUSES.map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </FilterField>
                  <FilterField label="Overall audit">
                    <select
                      value={overallStatus}
                      onChange={(e) => refilter(() => setOverallStatus(e.target.value))}
                    >
                      <option value="">Any</option>
                      {OVERALL_STATUSES.map((value) => (
                        <option key={value} value={value}>
                          {statusLabel(value)}
                        </option>
                      ))}
                    </select>
                  </FilterField>
                  <FilterField label="Audit status">
                    <select
                      value={auditStatus}
                      onChange={(e) => refilter(() => setAuditStatus(e.target.value))}
                    >
                      <option value="">Any</option>
                      {AUDIT_STATUSES.map((value) => (
                        <option key={value} value={value}>
                          {auditStatusLabel(value)}
                        </option>
                      ))}
                    </select>
                  </FilterField>
                </>
              }
              moreActive={
                [dataStatus, sourceStatus, overallStatus, auditStatus].filter(Boolean).length
              }
              canClear={
                !!(
                  q ||
                  storeFilter ||
                  dateTo ||
                  dataStatus ||
                  sourceStatus ||
                  overallStatus ||
                  auditStatus
                ) || dateFrom !== daysAgo(30)
              }
              onClear={() =>
                refilter(() => {
                  setQ('');
                  setDebouncedQ('');
                  setStoreFilter('');
                  setDateFrom(daysAgo(30));
                  setDateTo('');
                  setDataStatus('');
                  setSourceStatus('');
                  setOverallStatus('');
                  setAuditStatus('');
                })
              }
              aside={
                <SavedViews
                  views={savedViews}
                  onApply={(index) => applySavedView(savedViews[index])}
                  onDelete={(index) =>
                    persistSavedViews(savedViews.filter((_, row) => row !== index))
                  }
                  onSave={saveCurrentView}
                  syncError={savedViewsError}
                />
              }
            >
              <FilterField label="Search">
                <input
                  type="search"
                  value={q}
                  onChange={(e) => refilter(() => setQ(e.target.value))}
                  placeholder="Store number"
                  aria-label="Search Store Days"
                  maxLength={50}
                />
              </FilterField>
              <FilterField label="Store">
                <StoreSelect
                  value={storeFilter}
                  onChange={(v) => refilter(() => setStoreFilter(v))}
                  emptyLabel="All stores"
                />
              </FilterField>
              <FilterField label="Business date from">
                <input
                  type="date"
                  aria-label="Business date from"
                  value={dateFrom}
                  max={dateTo || undefined}
                  onChange={(e) => refilter(() => setDateFrom(e.target.value))}
                />
              </FilterField>
              <FilterField label="Business date to">
                <input
                  type="date"
                  aria-label="Business date to"
                  value={dateTo}
                  min={dateFrom || undefined}
                  onChange={(e) => refilter(() => setDateTo(e.target.value))}
                />
              </FilterField>
            </Toolbar>
          </>
        )}
        {tab === 'days' && (
          <DataTable
            toolbar={
              summary && (
                <Segmented
                  value={statusFilter}
                  onChange={(v) => refilter(() => setStatusFilter(v))}
                  options={[
                    { value: '', label: 'All' },
                    ...statuses.map((status) => ({
                      value: status,
                      label: `${storeDayStatusLabel(status)} ${formatNumber(summary.by_status[status])}`,
                    })),
                  ]}
                />
              )
            }
            columns={[
              {
                key: 'store',
                header: 'Store',
                primary: true,
                stopRowClick: true,
                render: (d) => <Link href={dayPath(d)}>{d.store_id}</Link>,
              },
              {
                key: 'date',
                header: 'Business date',
                nowrap: true,
                render: (d) => (
                  <time dateTime={d.business_date} title={d.business_date}>
                    {formatBusinessDate(d.business_date, { dateStyle: 'medium' })}
                  </time>
                ),
              },
              {
                key: 'status',
                header: 'Status',
                render: (d) => (
                  <Badge variant={dayStatusVariant(d.status)} size="sm">
                    {storeDayStatusLabel(d.status)}
                  </Badge>
                ),
              },
              {
                key: 'data',
                header: 'Data status',
                render: (d) => (
                  <Badge variant="secondary" size="sm" title={d.readiness?.data_status_detail}>
                    {storeDayDataStatusLabel(d.readiness?.data_status)}
                  </Badge>
                ),
              },
              {
                key: 'source',
                header: 'Source reconciliation',
                render: (d) => <ReadinessBadge r={d.readiness} part="ingest" />,
              },
              {
                key: 'audit',
                header: 'Audit status',
                render: (d) => <ReadinessBadge r={d.readiness} part="audit" storeDay={d} />,
              },
              {
                key: 'export',
                header: 'Export',
                render: (d) => <ReadinessBadge r={d.readiness} part="export" />,
              },
              {
                key: 'ver',
                header: 'Version',
                numeric: true,
                render: (d) => `v${d.audit_version}`,
              },
            ]}
            rows={loading ? null : days}
            failed={loadFailed}
            rowKey={dayKey}
            onRowClick={(d) => router.push(dayPath(d))}
            emptyTitle={
              summary && summary.total === 0 && !statusFilter
                ? 'No Store Days in this range'
                : 'No Store Days match this filter'
            }
            emptyHint={
              canOpen
                ? 'Widen the date range, or use "Open Store Day" above to start one.'
                : 'Widen the date range. An IT administrator opens new store days.'
            }
            footer={
              <PageNav
                page={page}
                hasMore={hasMore}
                onPage={onPage}
                pageSize={pageSize}
                onPageSize={(size) => refilter(() => setPageSize(size))}
              />
            }
          />
        )}
      </Card>
    </div>
  );
}
