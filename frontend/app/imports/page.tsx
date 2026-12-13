'use client';

import {
  freshnessLabel,
  humanizeKey,
  sourceLabel,
  statusLabel,
  triggerLabel,
} from '@/lib/humanize';
import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api, BatchStatus } from '@/lib/api';
import { SkeletonRows, useToast } from '@/components/Feedback';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  FilterField,
  PageHeader,
  PageNav,
  Toolbar,
} from '@/components/ui';
import { useCanOpen, useMe } from '@/components/MeProvider';
import { ShopifySyncCard } from '@/components/ShopifySyncCard';
import { FoundationData } from '@/components/FoundationData';
import { OnlineStoreDayCutoffCard } from '@/components/OnlineStoreDayCutoffCard';
import { PosCutoffCard } from '@/components/PosCutoffCard';
import type { Source } from '@/lib/sources';
import { formatBusinessDate, formatDateTime, formatNumber } from '@/lib/preferences';
import { downloadBlob, downloadCsv } from '@/lib/csv';

interface Stats {
  source_records: Record<string, number>;
  transactions: Record<string, number>;
}
interface Run {
  id: string;
  business_date: string;
  status: string;
  trigger: string;
  started_at: string;
  finished_at: string | null;
  transactions_loaded: number;
  matched_pairs: number;
  cases_created: number;
  error: string | null;
  store_day_open_status: 'Succeeded' | 'Skipped' | 'Failed' | null;
  store_days_opened: number;
  store_days_already_open: number;
  store_day_open_error: string | null;
  source_counts?: Record<string, number> | null;
}
type BatchRunDetail = Run & {
  heartbeat_at: string | null;
  source_counts: Record<string, number> | null;
};
interface Recon {
  transactions_examined?: number;
  matched_pairs?: number;
  exceptions?: Record<string, number>;
  cases_created?: number;
  store_days?: StoreDayRunSummary;
  deferred?: boolean;
  reason?: string;
  reconciliation_scope?: { closed_stores: number; deferred_stores: number | null };
}
interface StoreDayRunSummary {
  opened: number;
  totaled: number;
  closed: number;
  needs_review: number;
  failed: number;
  automatic_close?: boolean;
}
interface Delivery {
  source_system: string;
  delivery_id: string;
  received_at: string;
  records: number;
  processed: number;
  quarantined: number;
  last_error: string | null;
}
interface QuarantineRecord {
  id: string;
  source_system: string;
  delivery_id: string;
  source_record_id: string;
  reason: string;
  received_at: string;
}
interface FeedHealth {
  profile_id: string;
  name: string;
  source_system: string;
  schedule: string | null;
  last_received_at: string | null;
  age_hours: number | null;
  expected_within_hours: number | null;
  state: 'fresh' | 'overdue' | 'never' | 'unknown' | 'disabled';
}
interface SourceProfile {
  id: string;
  name: string;
  source_system: string;
  column_mapping: Record<string, string>;
  enabled: boolean;
}
interface IngestContract {
  transaction_columns: string[];
  pos_control_columns: string[];
}
interface ManualUploadResult {
  format: 'csv' | 'rtlog';
  source_system: string;
  delivery_id: string;
  records_received: number;
  records_archived: number;
  duplicates_skipped: number;
  quarantined: number;
  transactions_created: number;
  register_events_created: number;
  register_events_quarantined: number;
  not_mapped: number;
  problems: string[];
  automatic_audit: AutomaticAuditResult | null;
}
interface AutomaticAuditResult {
  enabled: boolean;
  pipeline?: string;
  settle_jobs_enqueued?: number;
  audit_jobs_enqueued?: number;
  bank_settlement_jobs_enqueued?: number;
  runs: {
    business_date: string;
    stores: number;
    store_ids: string[];
    transactions_examined?: number;
    cases_created?: number;
    store_days?: StoreDayRunSummary;
    reconciliation?: Recon;
    reconciliation_scope?: Recon['reconciliation_scope'];
    reconciliation_deferred?: boolean;
    deferred_stores?: number | null;
    case_investigation?: {
      enabled: boolean;
      new_cases_investigated: number;
      new_cases_failed?: number;
      waiting_cases_resumed: number;
      waiting_cases_failed?: number;
    };
    error?: string;
  }[];
}
function caseInvestigationLabel(
  result: NonNullable<AutomaticAuditResult['runs'][number]['case_investigation']>
) {
  if (!result.enabled) return 'off';
  const newCases = result.new_cases_investigated;
  const failed = result.new_cases_failed ?? 0;
  const waitingFailed = result.waiting_cases_failed ?? 0;
  const resumed = result.waiting_cases_resumed;
  return `${n(newCases)} new ${newCases === 1 ? 'case' : 'cases'} investigated${failed > 0 ? ` · ${n(failed)} failed` : ''} · ${n(resumed)} waiting ${resumed === 1 ? 'case' : 'cases'} resumed${waitingFailed > 0 ? ` · ${n(waitingFailed)} waiting recheck failed` : ''}`;
}
function runHasCasesToReview(run: AutomaticAuditResult['runs'][number]) {
  return (
    (run.cases_created ?? run.reconciliation?.cases_created ?? 0) > 0 ||
    (run.case_investigation?.new_cases_investigated ?? 0) > 0 ||
    (run.case_investigation?.new_cases_failed ?? 0) > 0 ||
    (run.case_investigation?.waiting_cases_resumed ?? 0) > 0 ||
    (run.case_investigation?.waiting_cases_failed ?? 0) > 0
  );
}
interface IngestStats {
  received: number;
  archived: number;
  duplicates_skipped: number;
  quarantined: number;
  canonical_created: number;
}
interface CsvUploadResponse extends IngestStats {
  source_system: string;
  delivery_id: string;
  automatic_audit: AutomaticAuditResult | null;
}
interface RtlogUploadResponse {
  source_system: string;
  delivery_id: string;
  store_id: string;
  business_date: string;
  transactions: number;
  sales_and_returns: IngestStats;
  register_events: {
    received: number;
    created: number;
    duplicates_skipped: number;
    quarantined: number;
  };
  not_mapped: { transaction_number: string; type: string }[];
  problems: string[];
  automatic_audit: AutomaticAuditResult | null;
}
interface UploadPreview {
  format: 'csv' | 'rtlog';
  records_received: number;
  valid: number;
  quarantined: number;
  stores: string[];
  business_dates: string[];
  errors: string[];
  warnings: string[];
  blockers: string[];
  summary: string | null;
}
interface CsvPreviewResponse {
  source_system: string;
  records_received: number;
  valid: number;
  quarantined: number;
  errors: { row: number; reason: string }[];
  errors_truncated: boolean;
  stores: string[];
  business_dates: string[];
}
interface RtlogPreviewResponse {
  store_id: string | null;
  business_date: string | null;
  transactions: number;
  problems: string[];
  ingestable_records: number;
  valid_records: number;
  quarantined_records: number;
  register_events: number;
  not_mapped: number;
  validation_errors: { record: number; reason: string }[];
  validation_errors_truncated: boolean;
  ingest_blockers: string[];
}
type SourceSwitch = 'enabled' | 'in_daily_batch' | 'manual_sync' | 'require_day_close';
type Tab =
  | 'sources'
  | 'upload'
  | 'runs'
  | 'feeds'
  | 'quarantine'
  | 'saimpadj'
  | 'savo'
  | 'promotions'
  | 'demo'
  | 'foundation';
interface SaimpadjResult {
  import_id: string;
  status: string;
  record_count: number;
  staged_count: number;
  rejected_count: number;
  reject_download_url: string | null;
  rejects: { line_id: number; reason: string }[];
  total_rows_status: 'Unmapped';
}
interface SavoResult {
  import_id: string;
  status: string;
  record_count: number;
  applied_count: number;
  rejected_count: number;
  reject_download_url: string | null;
  rejects: { line_id: number; reason: string }[];
}
const SOURCE_NOTES: Record<string, string> = {
  POS: 'Till sales and returns',
  OMS: 'Order-management sales and returns · manual/profile upload; no pull connector yet',
  POSControl: 'Register control totals',
  OMSControl: 'Order-management control totals · manual/profile upload; no pull connector yet',
  Processor: 'Card captures and refunds',
  Bank: 'Bank deposits',
  ERP: 'External finance records; posting and ledger reconciliation are handled in Finance',
  Shopify: 'Online orders and refunds, pulled from Shopify',
};

const sum = (o: Record<string, number> = {}) => Object.values(o).reduce((a, b) => a + b, 0);
const n = (v: number) => formatNumber(v);
const countLabel = (value: number, singular: string) =>
  `${n(value)} ${value === 1 ? singular : `${singular}s`}`;
const when = (iso: string) => formatDateTime(iso);
const apiError = (e: unknown, fallback: string) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? fallback;
const runTone = (s: string) =>
  s === 'Succeeded' ? 'badge-success' : s === 'Failed' ? 'badge-error' : 'badge-warning';
// A batch still working through its store-day jobs is neither a success nor an error yet.
const batchTone = (status: string) =>
  status === 'Succeeded' ? 'success' : status === 'Running' ? 'info' : 'error';
const feedTone = (s: FeedHealth['state']) =>
  s === 'fresh'
    ? 'badge-success'
    : s === 'overdue'
      ? 'badge-error'
      : s === 'never'
        ? 'badge-warning'
        : 'badge-secondary';
const ago = (h: number | null | undefined) =>
  h == null
    ? ''
    : h < 1
      ? 'less than an hour ago'
      : h < 48
        ? `${Math.round(h)}h ago`
        : `${Math.round(h / 24)}d ago`;

export default function ImportsPage() {
  const toast = useToast();
  const { me } = useMe();
  const canOpen = useCanOpen();
  const canManage = !!me && (me.role === 'it' || me.role === 'admin');
  const canReconcile = !!me && ['it', 'finance', 'admin'].includes(me.role);
  const canReviewCases = !!me && ['admin', 'analyst', 'finance'].includes(me.role);
  const [sources, setSources] = useState<Source[]>([]);
  const [expectedDeliveryDrafts, setExpectedDeliveryDrafts] = useState<Record<string, string>>({});
  const [intervalDrafts, setIntervalDrafts] = useState<Record<string, string>>({});
  const [stats, setStats] = useState<Stats | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [selectedRunId, setSelectedRunId] = useState('');
  const [selectedRun, setSelectedRun] = useState<BatchRunDetail | null>(null);
  const [runDetailLoading, setRunDetailLoading] = useState(false);
  const [runExporting, setRunExporting] = useState(false);
  const [runDetailError, setRunDetailError] = useState('');
  const [runStart, setRunStart] = useState('');
  const [runEnd, setRunEnd] = useState('');
  const [runStatus, setRunStatus] = useState('');
  const [runPage, setRunPage] = useState(1);
  const [runPageSize, setRunPageSize] = useState(50);
  const [runHasMore, setRunHasMore] = useState(false);
  const [runHistoryLoading, setRunHistoryLoading] = useState(false);
  const [runHistoryError, setRunHistoryError] = useState('');
  const batchRunRequest = useRef(0);
  const runHistoryRequest = useRef(0);
  const runDetailRef = useRef<HTMLDivElement>(null);
  const [quarantineRows, setQuarantineRows] = useState<QuarantineRecord[]>([]);
  const [quarantineSource, setQuarantineSource] = useState('');
  const [quarantineDeliveryId, setQuarantineDeliveryId] = useState('');
  const [quarantineStart, setQuarantineStart] = useState('');
  const [quarantineEnd, setQuarantineEnd] = useState('');
  const [quarantineSearchDraft, setQuarantineSearchDraft] = useState('');
  const [quarantineQuery, setQuarantineQuery] = useState('');
  const [quarantinePage, setQuarantinePage] = useState(1);
  const [quarantinePageSize, setQuarantinePageSize] = useState(50);
  const [quarantineHasMore, setQuarantineHasMore] = useState(false);
  const [quarantineLoading, setQuarantineLoading] = useState(false);
  const [quarantineError, setQuarantineError] = useState('');
  const quarantineRequest = useRef(0);
  const [bstatus, setBstatus] = useState<BatchStatus | null>(null);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [deliverySource, setDeliverySource] = useState('');
  const [deliveryStart, setDeliveryStart] = useState('');
  const [deliveryEnd, setDeliveryEnd] = useState('');
  const [deliverySearchDraft, setDeliverySearchDraft] = useState('');
  const [deliveryQuery, setDeliveryQuery] = useState('');
  const [deliveryPage, setDeliveryPage] = useState(1);
  const [deliveryPageSize, setDeliveryPageSize] = useState(50);
  const [deliveryHasMore, setDeliveryHasMore] = useState(false);
  const [deliveryLoading, setDeliveryLoading] = useState(false);
  const [deliveryError, setDeliveryError] = useState('');
  const [feedHealth, setFeedHealth] = useState<FeedHealth[]>([]);
  const [ingestRes, setIngestRes] = useState<Record<string, Record<string, number>> | null>(null);
  const [recon, setRecon] = useState<Recon | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [confirmClr, setConfirmClr] = useState(false);
  const [tab, setTab] = useState<Tab>('sources');
  const [uploadFormat, setUploadFormat] = useState<'csv' | 'rtlog'>('csv');
  const [uploadSource, setUploadSource] = useState('POS');
  const [uploadCurrency, setUploadCurrency] = useState('USD');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const [uploadDeliveryId, setUploadDeliveryId] = useState('');
  const [uploadPreview, setUploadPreview] = useState<UploadPreview | null>(null);
  const [uploadProfileId, setUploadProfileId] = useState('');
  const [uploadProfiles, setUploadProfiles] = useState<SourceProfile[]>([]);
  const [ingestContract, setIngestContract] = useState<IngestContract | null>(null);
  const [uploadResult, setUploadResult] = useState<ManualUploadResult | null>(null);
  const [uploadError, setUploadError] = useState('');
  const [uploadBusy, setUploadBusy] = useState(false);
  const [reconcileDate, setReconcileDate] = useState(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  });
  const [manualRecon, setManualRecon] = useState<Recon | null>(null);
  const [reconcileBusy, setReconcileBusy] = useState(false);
  const [reconcileError, setReconcileError] = useState('');
  const [saimpadjFile, setSaimpadjFile] = useState<File | null>(null);
  const [saimpadjResult, setSaimpadjResult] = useState<SaimpadjResult | null>(null);
  const [saimpadjError, setSaimpadjError] = useState('');
  const [saimpadjBusy, setSaimpadjBusy] = useState(false);
  const [savoFile, setSavoFile] = useState<File | null>(null);
  const [savoResult, setSavoResult] = useState<SavoResult | null>(null);
  const [savoError, setSavoError] = useState('');
  const [savoBusy, setSavoBusy] = useState(false);
  const [promotionFile, setPromotionFile] = useState<File | null>(null);
  const [promotionOutput, setPromotionOutput] = useState<{
    blob: Blob;
    inputRecords: number | null;
    outputRecords: number | null;
  } | null>(null);
  const [promotionError, setPromotionError] = useState('');
  const [promotionBusy, setPromotionBusy] = useState(false);

  const selectedUploadProfile = uploadProfiles.find((profile) => profile.id === uploadProfileId);
  const uploadCanonicalColumns =
    uploadSource === 'POSControl' || uploadSource === 'OMSControl'
      ? (ingestContract?.pos_control_columns ?? [])
      : (ingestContract?.transaction_columns ?? []);
  const uploadTemplateColumns =
    selectedUploadProfile && Object.keys(selectedUploadProfile.column_mapping).length > 0
      ? Array.from(
          new Set(
            uploadCanonicalColumns
              .map((column) => selectedUploadProfile.column_mapping[column])
              .filter((column): column is string => Boolean(column))
          )
        )
      : uploadCanonicalColumns;
  const uploadTemplateDescription =
    uploadTemplateColumns.length === 0
      ? 'The selected profile has no mapped headers for this upload contract.'
      : selectedUploadProfile
        ? `Expected source headers for ${selectedUploadProfile.name}: `
        : `Expected canonical columns for ${uploadSource}: `;

  const downloadUploadTemplate = () => {
    if (uploadTemplateColumns.length === 0) return;
    downloadCsv(`${uploadSource.toLowerCase()}-upload-template.csv`, uploadTemplateColumns, []);
  };

  const load = useCallback(async () => {
    try {
      const [st, b, f, src] = await Promise.all([
        api.get('/api/ingest/stats'),
        api.get('/api/batch/status'),
        api.get('/api/ingest/feed-health'),
        api.get('/api/ingest/sources'),
      ]);
      setSources(src.data);
      setExpectedDeliveryDrafts((current) => ({
        ...Object.fromEntries(
          src.data.map((source: Source) => [
            source.source_system,
            String(source.expected_delivery_count ?? ''),
          ])
        ),
        ...current,
      }));
      setStats(st.data);
      setBstatus(b.data);
      setFeedHealth(f.data);
      setError(null);
    } catch {
      setError(
        'Could not load import status. Check the backend connection and your access to Imports.'
      );
    } finally {
      setLoaded(true);
    }
  }, []);
  const loadBatchRun = useCallback(async (runId: string) => {
    const requestId = ++batchRunRequest.current;
    setRunDetailLoading(true);
    setRunDetailError('');
    try {
      const { data } = await api.get<BatchRunDetail>(
        `/api/batch/runs/${encodeURIComponent(runId)}`
      );
      if (requestId === batchRunRequest.current) setSelectedRun(data);
    } catch (e) {
      if (requestId === batchRunRequest.current) {
        setSelectedRun(null);
        setRunDetailError(apiError(e, 'Could not load this batch run.'));
      }
    } finally {
      if (requestId === batchRunRequest.current) setRunDetailLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  const loadRunHistory = useCallback(async () => {
    const requestId = ++runHistoryRequest.current;
    setRunHistoryLoading(true);
    setRunHistoryError('');
    try {
      const { data } = await api.get('/api/batch/runs/history', {
        params: {
          start: runStart || undefined,
          end: runEnd || undefined,
          status: runStatus || undefined,
          page: runPage,
          page_size: runPageSize,
        },
      });
      if (requestId === runHistoryRequest.current) {
        setRuns(data.items);
        setRunHasMore(data.has_more);
      }
    } catch (e) {
      if (requestId === runHistoryRequest.current) {
        setRunHistoryError(apiError(e, 'Could not load batch run history.'));
      }
    } finally {
      if (requestId === runHistoryRequest.current) setRunHistoryLoading(false);
    }
  }, [runStart, runEnd, runStatus, runPage, runPageSize]);
  const openBatchRun = (run: Run) => {
    setSelectedRunId(run.id);
    setTab('runs');
    void loadBatchRun(run.id);
    const url = new URL(window.location.href);
    url.searchParams.set('batch_run_id', run.id);
    window.history.pushState({}, '', url);
  };
  const closeBatchRun = () => {
    setSelectedRunId('');
    setSelectedRun(null);
    setRunDetailError('');
    const url = new URL(window.location.href);
    url.searchParams.delete('batch_run_id');
    window.history.pushState({}, '', url);
  };
  const clearBatchRunLink = () => {
    if (!selectedRunId) return;
    setSelectedRunId('');
    setSelectedRun(null);
    setRunDetailError('');
    const url = new URL(window.location.href);
    url.searchParams.delete('batch_run_id');
    window.history.replaceState(null, '', url);
  };
  const copyBatchRunLink = async () => {
    if (!selectedRunId) return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast('Batch run link copied.', 'success');
    } catch {
      setRunDetailError('Could not copy the batch run link. You can copy it from the address bar.');
    }
  };
  const downloadBatchRun = async () => {
    if (!selectedRunId) return;
    setRunExporting(true);
    setRunDetailError('');
    try {
      const { data } = await api.get(
        `/api/batch/runs/${encodeURIComponent(selectedRunId)}/export.csv`,
        { responseType: 'blob' }
      );
      downloadBlob(`batch-run-${selectedRunId}.csv`, data);
    } catch (e) {
      setRunDetailError(apiError(e, 'Could not export this batch run.'));
    } finally {
      setRunExporting(false);
    }
  };
  useEffect(() => {
    const syncBatchRunFromUrl = () => {
      const runId = new URLSearchParams(window.location.search).get('batch_run_id')?.trim() ?? '';
      setSelectedRunId(runId);
      if (runId) {
        setTab('runs');
        void loadBatchRun(runId);
      } else {
        setSelectedRun(null);
        setRunDetailError('');
      }
    };
    syncBatchRunFromUrl();
    window.addEventListener('popstate', syncBatchRunFromUrl);
    return () => window.removeEventListener('popstate', syncBatchRunFromUrl);
  }, [loadBatchRun]);
  useEffect(() => {
    if (tab === 'runs') loadRunHistory();
  }, [tab, loadRunHistory]);
  useEffect(() => {
    if (selectedRun) runDetailRef.current?.scrollIntoView({ block: 'nearest' });
  }, [selectedRun]);
  const loadQuarantine = useCallback(async () => {
    const requestId = ++quarantineRequest.current;
    setQuarantineLoading(true);
    setQuarantineError('');
    setQuarantineRows([]);
    setQuarantineHasMore(false);
    try {
      const { data } = await api.get('/api/ingest/quarantine', {
        params: {
          source_system: quarantineSource || undefined,
          delivery_id: quarantineDeliveryId || undefined,
          query: quarantineQuery || undefined,
          start: quarantineStart || undefined,
          end: quarantineEnd || undefined,
          page: quarantinePage,
          page_size: quarantinePageSize,
        },
      });
      if (requestId !== quarantineRequest.current) return;
      setQuarantineRows(data.items);
      setQuarantineHasMore(data.has_more);
    } catch (e) {
      if (requestId === quarantineRequest.current) {
        setQuarantineError(apiError(e, 'Could not load quarantined records.'));
      }
    } finally {
      if (requestId === quarantineRequest.current) setQuarantineLoading(false);
    }
  }, [
    quarantineSource,
    quarantineDeliveryId,
    quarantineQuery,
    quarantineStart,
    quarantineEnd,
    quarantinePage,
    quarantinePageSize,
  ]);
  useEffect(() => {
    if (tab === 'quarantine') loadQuarantine();
  }, [tab, loadQuarantine]);
  const loadDeliveryHistory = useCallback(async () => {
    setDeliveryLoading(true);
    setDeliveryError('');
    try {
      const { data } = await api.get('/api/ingest/deliveries/history', {
        params: {
          source_system: deliverySource || undefined,
          query: deliveryQuery || undefined,
          start: deliveryStart || undefined,
          end: deliveryEnd || undefined,
          page: deliveryPage,
          page_size: deliveryPageSize,
        },
      });
      setDeliveries(data.items);
      setDeliveryHasMore(data.has_more);
    } catch (e) {
      setDeliveryError(apiError(e, 'Could not load source delivery history.'));
    } finally {
      setDeliveryLoading(false);
    }
  }, [deliverySource, deliveryQuery, deliveryStart, deliveryEnd, deliveryPage, deliveryPageSize]);
  useEffect(() => {
    if (tab === 'feeds') loadDeliveryHistory();
  }, [tab, loadDeliveryHistory]);
  useEffect(() => {
    if (tab !== 'upload' || !canManage) return;
    let current = true;
    Promise.all([
      api.get<SourceProfile[]>('/api/ingest/profiles'),
      api.get<IngestContract>('/api/ingest/contracts'),
    ])
      .then(([profileResponse, contractResponse]) => {
        if (!current) return;
        setUploadProfiles(profileResponse.data.filter((profile) => profile.enabled));
        setIngestContract(contractResponse.data);
        setUploadError('');
      })
      .catch((e: unknown) => {
        if (current) setUploadError(apiError(e, 'Could not load upload profiles and contracts.'));
      });
    return () => {
      current = false;
    };
  }, [canManage, tab]);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const source = params.get('source_system')?.trim() ?? '';
    const requestedView = params.get('view');
    if (source) {
      setDeliverySource(source);
      setQuarantineSource(source);
    }
    if (requestedView === 'quarantine') {
      const query = (params.get('q') ?? '').slice(0, 200);
      setQuarantineSearchDraft(query);
      setQuarantineQuery(query);
      setTab('quarantine');
      return;
    }
    if (source) {
      setTab('feeds');
      return;
    }
    const h = window.location.hash.slice(1) as Tab;
    if (
      [
        'sources',
        'upload',
        'runs',
        'feeds',
        'quarantine',
        'saimpadj',
        'savo',
        'promotions',
        'demo',
        'foundation',
      ].includes(h)
    )
      setTab(h);
  }, []);
  const pick = (t: Tab) => {
    setTab(t);
    history.replaceState(null, '', `#${t}`);
  };
  const importSaimpadj = async (event: FormEvent) => {
    event.preventDefault();
    if (!saimpadjFile) return;
    setSaimpadjBusy(true);
    setSaimpadjError('');
    setSaimpadjResult(null);
    try {
      const { data } = await api.post<SaimpadjResult>(
        '/api/total-adjustment-imports/saimpadj',
        saimpadjFile,
        { headers: { 'Content-Type': 'text/plain' } }
      );
      setSaimpadjResult(data);
    } catch (err: any) {
      setSaimpadjError(
        err?.response?.data?.detail ?? 'Could not import the total adjustment file.'
      );
    } finally {
      setSaimpadjBusy(false);
    }
  };
  const downloadSaimpadjRejects = async () => {
    if (!saimpadjResult?.reject_download_url) return;
    try {
      const { data } = await api.get(saimpadjResult.reject_download_url, { responseType: 'blob' });
      downloadBlob(`total-adjustments-${saimpadjResult.import_id}.rej`, data);
    } catch (err: any) {
      setSaimpadjError(err?.response?.data?.detail ?? 'Could not download rejected rows.');
    }
  };
  const importSavo = async (event: FormEvent) => {
    event.preventDefault();
    if (!savoFile) return;
    setSavoBusy(true);
    setSavoError('');
    setSavoResult(null);
    try {
      const { data } = await api.post<SavoResult>('/api/voucher-imports/savo', savoFile, {
        headers: { 'Content-Type': 'text/plain' },
      });
      setSavoResult(data);
    } catch (err: unknown) {
      setSavoError(apiError(err, 'Could not import the voucher event file.'));
    } finally {
      setSavoBusy(false);
    }
  };
  const downloadSavoRejects = async () => {
    if (!savoResult?.reject_download_url) return;
    try {
      const { data } = await api.get(savoResult.reject_download_url, { responseType: 'blob' });
      downloadBlob(`voucher-events-${savoResult.import_id}.rej`, data);
    } catch (err: unknown) {
      setSavoError(apiError(err, 'Could not download rejected rows.'));
    }
  };
  const transformPromotions = async (event: FormEvent) => {
    event.preventDefault();
    if (!promotionFile) return;
    setPromotionBusy(true);
    setPromotionError('');
    setPromotionOutput(null);
    try {
      const { data, headers } = await api.post<Blob>(
        '/api/reference-imports/rpm-promotions/transform',
        promotionFile,
        { headers: { 'Content-Type': 'text/plain' }, responseType: 'blob' }
      );
      setPromotionOutput({
        blob: data,
        inputRecords: Number.isFinite(Number(headers['x-input-records']))
          ? Number(headers['x-input-records'])
          : null,
        outputRecords: Number.isFinite(Number(headers['x-output-records']))
          ? Number(headers['x-output-records'])
          : null,
      });
    } catch (err: unknown) {
      let message = apiError(err, 'Could not prepare the promotion reference file.');
      const data = (err as { response?: { data?: unknown } })?.response?.data;
      if (data instanceof Blob) {
        try {
          const body = JSON.parse(await data.text()) as { detail?: string };
          if (body.detail) message = body.detail;
        } catch {
          // Keep the readable fallback when the server response is not JSON.
        }
      }
      setPromotionError(message);
    } finally {
      setPromotionBusy(false);
    }
  };
  const reviewDeliveryQuarantine = (delivery: Delivery) => {
    setQuarantineSource(delivery.source_system);
    setQuarantineDeliveryId(delivery.delivery_id);
    setQuarantinePage(1);
    setQuarantineSearchDraft('');
    setQuarantineQuery('');
    pick('quarantine');
  };
  const prepareCorrectedDelivery = () => {
    if (!quarantineSource) return;
    setUploadFormat('csv');
    setUploadSource(quarantineSource);
    setUploadFile(null);
    if (uploadInputRef.current) uploadInputRef.current.value = '';
    setUploadDeliveryId('');
    setUploadPreview(null);
    setUploadResult(null);
    setUploadError('');
    pick('upload');
  };

  const run = async (
    name: string,
    fn: () => Promise<string | { message: string; tone: 'success' | 'error' | 'info' }>
  ) => {
    setBusy(name);
    try {
      const result = await fn();
      if (typeof result === 'string') toast(result, 'success');
      else toast(result.message, result.tone);
    } catch (e) {
      toast(apiError(e, 'Step failed'), 'error');
    }
    setBusy(null);
    load();
    if (tab === 'runs') loadRunHistory();
  };
  const setSwitch = async (source: Source, field: SourceSwitch, value: boolean) => {
    try {
      const { data } = await api.put(`/api/ingest/sources/${source.source_system}`, {
        [field]: value,
      });
      setSources((all) => all.map((s) => (s.source_system === data.source_system ? data : s)));
      toast(`${sourceLabel(source.source_system)} updated.`, 'success');
    } catch (e) {
      toast(apiError(e, 'Could not change this source.'), 'error');
    }
  };
  const setDelivery = async (
    source: Source,
    change: { delivery_mode?: Source['delivery_mode']; poll_interval_minutes?: number }
  ) => {
    if (
      change.poll_interval_minutes !== undefined &&
      (!Number.isInteger(change.poll_interval_minutes) ||
        change.poll_interval_minutes < 5 ||
        change.poll_interval_minutes > 1440)
    ) {
      toast('The polling interval must be between 5 and 1,440 minutes.', 'error');
      return;
    }
    try {
      const { data } = await api.put(`/api/ingest/sources/${source.source_system}`, change);
      setSources((all) => all.map((s) => (s.source_system === data.source_system ? data : s)));
      setIntervalDrafts((all) => ({
        ...all,
        [data.source_system]: String(data.poll_interval_minutes),
      }));
      toast(`${sourceLabel(source.source_system)} delivery updated.`, 'success');
    } catch (e) {
      toast(apiError(e, 'Could not change how this source delivers.'), 'error');
    }
  };
  const setExpectedDeliveryCount = async (source: Source, raw: string) => {
    const value = raw.trim() === '' ? null : Number(raw);
    if (value !== null && (!Number.isInteger(value) || value < 1 || value > 10000)) {
      toast('Expected delivery count must be between 1 and 10,000.', 'error');
      return;
    }
    try {
      const { data } = await api.put(`/api/ingest/sources/${source.source_system}`, {
        expected_delivery_count: value,
      });
      setSources((all) =>
        all.map((item) => (item.source_system === data.source_system ? data : item))
      );
      setExpectedDeliveryDrafts((all) => ({
        ...all,
        [data.source_system]: String(data.expected_delivery_count ?? ''),
      }));
      toast('Expected POS delivery count saved.', 'success');
    } catch (e) {
      toast(apiError(e, 'Could not save expected POS delivery count.'), 'error');
    }
  };
  const uploadManualFile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!uploadFile) {
      setUploadError('Choose a file to upload.');
      return;
    }
    const source = sources.find((item) => item.source_system === uploadSource);
    if (!source?.enabled || !source.manual_sync) {
      setUploadError(`${uploadSource} is not enabled for manual upload. Check Sources settings.`);
      return;
    }
    if (uploadFile.size > 24 * 1024 * 1024) {
      setUploadError('The file exceeds the 24 MB upload limit.');
      return;
    }
    setUploadBusy(true);
    setUploadError('');
    try {
      const content = await uploadFile.text();
      if (!uploadPreview) {
        setUploadResult(null);
        const deliveryId = `MANUAL-${Date.now()}-${crypto.randomUUID()}`;
        setUploadDeliveryId(deliveryId);
        if (uploadFormat === 'rtlog') {
          if (uploadSource !== 'POS') throw new Error('POS event logs are only supported for POS.');
          const { data } = await api.post<RtlogPreviewResponse>('/api/ingest/pos-log/profile', {
            format: 'rtlog',
            delivery_id: deliveryId,
            content,
            currency: uploadCurrency,
          });
          setUploadPreview({
            format: 'rtlog',
            records_received: data.transactions,
            valid: data.valid_records,
            quarantined: data.quarantined_records,
            stores: data.store_id ? [data.store_id] : [],
            business_dates: data.business_date ? [data.business_date] : [],
            summary: `${n(data.ingestable_records)} sale/return records · ${n(data.register_events)} register events`,
            errors: data.validation_errors
              .map((item) => `Mapped record ${item.record}: ${item.reason}`)
              .concat(data.validation_errors_truncated ? ['More validation errors omitted.'] : []),
            warnings: data.quarantined_records
              ? [`${n(data.quarantined_records)} mapped sale/return record(s) will be quarantined.`]
              : [],
            blockers: data.ingest_blockers,
          });
        } else {
          const { data } = await api.post<CsvPreviewResponse>('/api/ingest/csv/preview', {
            source_system: uploadSource,
            delivery_id: deliveryId,
            csv_data: content,
            profile_id: uploadProfileId || null,
          });
          setUploadPreview({
            format: 'csv',
            records_received: data.records_received,
            valid: data.valid,
            quarantined: data.quarantined,
            stores: data.stores,
            business_dates: data.business_dates,
            errors: data.errors
              .map((item) => `Row ${item.row}: ${item.reason}`)
              .concat(data.errors_truncated ? ['More validation errors omitted.'] : []),
            warnings: [],
            blockers: [],
            summary: null,
          });
        }
        toast('File preview is ready. Review it before ingesting.', 'success');
        return;
      }
      const deliveryId = uploadDeliveryId;
      if (!deliveryId) throw new Error('Review the file again before ingesting.');
      if (uploadFormat === 'rtlog') {
        if (uploadSource !== 'POS') throw new Error('POS event logs are only supported for POS.');
        const { data } = await api.post<RtlogUploadResponse>('/api/ingest/pos-log', {
          format: 'rtlog',
          delivery_id: deliveryId,
          content,
          currency: uploadCurrency,
        });
        setReconcileDate(data.business_date);
        setUploadResult({
          format: 'rtlog',
          source_system: data.source_system,
          delivery_id: data.delivery_id,
          records_received: data.transactions,
          records_archived: data.sales_and_returns.archived,
          duplicates_skipped: data.sales_and_returns.duplicates_skipped,
          quarantined: data.sales_and_returns.quarantined,
          transactions_created: data.sales_and_returns.canonical_created,
          register_events_created: data.register_events.created,
          register_events_quarantined: data.register_events.quarantined,
          not_mapped: data.not_mapped.length,
          problems: data.problems,
          automatic_audit: data.automatic_audit,
        });
      } else {
        const { data } = await api.post<CsvUploadResponse>('/api/ingest/csv', {
          source_system: uploadSource,
          delivery_id: deliveryId,
          csv_data: content,
          profile_id: uploadProfileId || null,
        });
        setUploadResult({
          format: 'csv',
          source_system: data.source_system,
          delivery_id: data.delivery_id,
          records_received: data.received,
          records_archived: data.archived,
          duplicates_skipped: data.duplicates_skipped,
          quarantined: data.quarantined,
          transactions_created: data.canonical_created,
          register_events_created: 0,
          register_events_quarantined: 0,
          not_mapped: 0,
          problems: [],
          automatic_audit: data.automatic_audit,
        });
      }
      setUploadFile(null);
      if (uploadInputRef.current) uploadInputRef.current.value = '';
      setUploadPreview(null);
      setUploadDeliveryId('');
      toast('File uploaded and archived.', 'success');
      await load();
    } catch (e: unknown) {
      setUploadError(apiError(e, 'The file could not be uploaded.'));
    } finally {
      setUploadBusy(false);
    }
  };
  const runManualReconciliation = async (date = reconcileDate, storeIds?: string[]) => {
    if (!date) {
      setReconcileError('Choose the business date to audit.');
      return;
    }
    setReconcileDate(date);
    setReconcileBusy(true);
    setReconcileError('');
    setManualRecon(null);
    try {
      const params = new URLSearchParams({ business_date: date });
      storeIds?.forEach((storeId) => params.append('store_ids', storeId));
      const { data } = await api.post<{
        store_days?: StoreDayRunSummary;
        reconciliation?: Recon;
        reconciliation_scope?: Recon['reconciliation_scope'];
      }>(`/api/reconcile?${params.toString()}`, null);
      const reconciliationResult = data.reconciliation ?? (data as unknown as Recon);
      const deferred = reconciliationResult.deferred === true;
      const result: Recon = {
        ...reconciliationResult,
        store_days: data.store_days ?? reconciliationResult.store_days,
        reconciliation_scope:
          data.reconciliation_scope ?? reconciliationResult.reconciliation_scope,
      };
      setManualRecon(result);
      setUploadResult((current) => {
        if (!current?.automatic_audit?.enabled) return current;
        return {
          ...current,
          automatic_audit: {
            ...current.automatic_audit,
            runs: current.automatic_audit.runs.map((run) =>
              run.business_date === date
                ? {
                    ...run,
                    error: undefined,
                    reconciliation_deferred: deferred,
                    deferred_stores: result.reconciliation_scope?.deferred_stores,
                    reconciliation: reconciliationResult,
                    reconciliation_scope: result.reconciliation_scope,
                    transactions_examined: deferred
                      ? undefined
                      : reconciliationResult.transactions_examined,
                    cases_created: deferred ? undefined : reconciliationResult.cases_created,
                    store_days: data.store_days,
                  }
                : run
            ),
          },
        };
      });
      if (deferred) {
        toast(
          'Sales and source reconciliation is deferred until operational Store Day close.',
          'info'
        );
      } else if ((result.reconciliation_scope?.deferred_stores ?? 0) > 0) {
        toast(
          `Reconciled ${countLabel(result.reconciliation_scope?.closed_stores ?? 0, 'closed store')}; open store days remain deferred.`,
          'info'
        );
      } else {
        toast(`Reconciliation completed for ${date}.`, 'success');
      }
      await load();
    } catch (e: unknown) {
      setReconcileError(apiError(e, 'Reconciliation could not be completed.'));
    } finally {
      setReconcileBusy(false);
    }
  };
  const runBatch = () =>
    run('batch', async () => {
      const { data } = await api.post('/api/batch/run', {});
      const message = `Batch for ${data.business_date}: ${data.status}. ${countLabel(data.transactions_loaded, 'transaction')} loaded, ${countLabel(data.cases_created, 'case')} raised.${data.status === 'Partial' ? ' Ingest succeeded; at least one store-day audit failed.' : ''}`;
      return { message, tone: batchTone(data.status) };
    });
  const retryFailedBatch = () => {
    if (!selectedRun || selectedRun.status !== 'Failed' || !canManage) return;
    const businessDate = selectedRun.business_date;
    return run('batch', async () => {
      const { data } = await api.post<BatchRunDetail>('/api/batch/run', {
        business_date: businessDate,
      });
      openBatchRun(data);
      const message = `Retry for ${businessDate}: ${data.status}. ${countLabel(data.transactions_loaded, 'transaction')} loaded, ${countLabel(data.cases_created, 'case')} raised.`;
      return { message, tone: batchTone(data.status) };
    });
  };

  const tx = stats?.transactions ?? {};
  const hasImportedData = sum(stats?.source_records) > 0 || sum(tx) > 0;
  const quarantineCount = stats?.source_records?.Quarantined ?? 0;
  const overdue = feedHealth.filter((f) => f.state === 'overdue' || f.state === 'never').length;
  const flow = [
    {
      label: 'Source records',
      value: sum(stats?.source_records),
      sub: 'received from feeds',
      href: '',
    },
    {
      label: 'Normalized',
      value: stats?.source_records?.Processed ?? 0,
      sub: 'converted to transactions',
      href: '',
    },
    { label: 'Matched', value: tx.Matched ?? 0, sub: 'reconciled with no exception', href: '' },
    { label: 'Exceptions', value: tx.Exception ?? 0, sub: 'raised as cases', href: '/cases' },
  ];

  // One line that answers "is my data OK?"
  let health: { tone: 'success' | 'warning' | 'error'; title: string; body: string };
  if (!bstatus) health = { tone: 'warning', title: 'Checking imports…', body: '' };
  else if (bstatus.freshness === 'never' && hasImportedData)
    health = {
      tone: 'warning',
      title: 'Data loaded; batch has not run',
      body: 'Imported source records are available. A nightly batch run is not recorded yet.',
    };
  else if (bstatus.freshness === 'never')
    health = {
      tone: 'warning',
      title: 'No data loaded yet',
      body: canManage
        ? 'Run the nightly batch to load configured feeds and raise cases.'
        : 'Ask IT to run the nightly batch after the configured feeds arrive.',
    };
  else if (bstatus.last_failed)
    health = {
      tone: 'error',
      title: 'The last batch failed',
      body: canManage
        ? 'Open Batch runs to see the error, then run the batch again.'
        : 'Open Batch runs to review the failure details, then ask IT to retry the batch.',
    };
  else if (bstatus.freshness === 'stale')
    health = {
      tone: 'warning',
      title: 'Data is stale',
      body: `The last successful batch finished ${ago(bstatus.hours_since_success)}.${bstatus.data_as_of ? ` Data as of ${formatBusinessDate(bstatus.data_as_of, { dateStyle: 'medium' })}.` : ''}`,
    };
  else if (bstatus.freshness !== 'fresh' || !bstatus.last_success || !bstatus.data_as_of)
    health = {
      tone: 'warning',
      title: 'Freshness not confirmed',
      body: canManage
        ? 'No successful batch or business date is available. Review Batch runs, then run the nightly batch when ready.'
        : 'No successful batch or business date is available. Ask IT to review the batch history.',
    };
  else
    health = {
      tone: 'success',
      title: 'Data is current',
      body: `${bstatus.data_as_of ? `Data as of ${formatBusinessDate(bstatus.data_as_of, { dateStyle: 'medium' })}.` : 'No business date recorded yet.'}${bstatus.last_success ? ` Last batch loaded ${n(bstatus.last_success.transactions_loaded)} transactions and raised ${n(bstatus.last_success.cases_created)} cases.` : ''}`,
    };

  const tabs: [Tab, string, number | null, boolean][] = [
    ['sources', 'Sources', sources.filter((s) => s.enabled).length, false],
    ['upload', 'Manual upload', null, false],
    ['runs', 'Batch runs', null, false],
    ['feeds', 'Source feeds', feedHealth.length, overdue > 0],
    ['quarantine', 'Quarantine', quarantineCount, quarantineCount > 0],
    ...(canOpen('/foundation')
      ? ([['foundation', 'Foundation data', null, false]] as [
          Tab,
          string,
          number | null,
          boolean,
        ][])
      : []),
    ...(canManage
      ? ([
          ['saimpadj', 'Store Day total updates', null, false],
          ['savo', 'Voucher lifecycle', null, false],
          ['promotions', 'Promotions', null, false],
          ['demo', 'Demo tools', null, false],
        ] as [Tab, string, number | null, boolean][])
      : []),
  ];

  return (
    <div className="page-container">
      <PageHeader
        title="Imports"
        subtitle="Review sources, upload files, and reconcile daily sales."
        actions={
          <>
            <Button onClick={load} disabled={!!busy}>
              Refresh
            </Button>
            {canManage && (
              <Button variant="primary" disabled={!!busy} onClick={runBatch}>
                {busy === 'batch' ? 'Running batch…' : 'Run nightly batch'}
              </Button>
            )}
          </>
        }
      />
      {error && (
        <Alert
          tone="error"
          action={
            <Button size="sm" className="alert-close" onClick={load}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}

      {!loaded ? (
        <SkeletonRows rows={3} label="Loading imports" />
      ) : (
        <>
          <div className={`pl-health ${health.tone}`} role="status">
            <b>{health.title}</b>
            <span>{health.body}</span>
            <span className="pl-chips">
              {overdue > 0 && (
                <Button size="sm" onClick={() => pick('feeds')}>
                  {overdue} feed{overdue > 1 ? 's' : ''} overdue
                </Button>
              )}
              {quarantineCount > 0 && (
                <Button size="sm" onClick={() => pick('quarantine')}>
                  {n(quarantineCount)} quarantined
                </Button>
              )}
            </span>
          </div>

          <ol className="cc-pipeline pl-flow" aria-label="Import stages">
            {flow.map((f, i) => {
              const body = (
                <>
                  <b>{n(f.value)}</b>
                  <small>{f.label}</small>
                  <small className="pl-sub">{f.sub}</small>
                </>
              );
              return (
                <li key={f.label} className="cc-stage has">
                  {f.href && f.value > 0 ? (
                    <Link href={f.href} className="pl-stage-link">
                      {body}
                    </Link>
                  ) : (
                    body
                  )}
                  {i < flow.length - 1 && <em aria-hidden>›</em>}
                </li>
              );
            })}
          </ol>

          <div className="case-tabs imports-tabs" role="tablist" aria-label="Import sections">
            {tabs.map(([k, label, count, hot]) => (
              <button
                key={k}
                role="tab"
                aria-selected={tab === k}
                className={tab === k ? 'on' : ''}
                onClick={() => pick(k)}
              >
                {label}
                {count !== null && <span className={hot ? 'pl-hot' : ''}>{n(count)}</span>}
              </button>
            ))}
          </div>

          {tab === 'foundation' && canOpen('/foundation') && <FoundationData view="import" />}

          {tab === 'saimpadj' && canManage && (
            <div className="case-panel">
              <Card title="Import Store Day total adjustments">
                <p className="hint">
                  Upload a fixed-width total adjustment file. Rows remain <b>Unmapped</b> and do not
                  change Store Day totals until their total and sequence are mapped. Duplicate files
                  are blocked.
                </p>
                {saimpadjError && <Alert tone="error">{saimpadjError}</Alert>}
                <form onSubmit={importSaimpadj} className="cfg-form">
                  <Field label="Total adjustment file">
                    <input
                      aria-label="Total adjustment file"
                      type="file"
                      accept=".dat,.txt,.impa,text/plain"
                      onChange={(event) => {
                        setSaimpadjFile(event.target.files?.[0] ?? null);
                        setSaimpadjResult(null);
                        setSaimpadjError('');
                      }}
                    />
                  </Field>
                  <Button type="submit" variant="primary" disabled={!saimpadjFile || saimpadjBusy}>
                    {saimpadjBusy ? 'Importing…' : 'Import adjustments'}
                  </Button>
                </form>
                {saimpadjResult && (
                  <section role="status" aria-label="Total adjustment import result">
                    <h4>Import {saimpadjResult.status}</h4>
                    <p>
                      {n(saimpadjResult.record_count)} records · {n(saimpadjResult.staged_count)}
                      {' staged · '}
                      {n(saimpadjResult.rejected_count)} rejected · total mapping pending
                    </p>
                    {saimpadjResult.reject_download_url && (
                      <Button onClick={downloadSaimpadjRejects}>Download rejected rows</Button>
                    )}
                    {saimpadjResult.rejects.length > 0 && (
                      <ul aria-label="Rejected total adjustment records">
                        {saimpadjResult.rejects.map((reject) => (
                          <li key={reject.line_id}>
                            Line {reject.line_id}: {reject.reason}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                )}
              </Card>
            </div>
          )}

          {tab === 'savo' && canManage && (
            <div className="case-panel">
              <Card title="Import voucher events">
                <p className="hint">
                  Upload a fixed-width voucher event file. Issuance and redemption update voucher
                  balances. Store currency and voucher tender mappings must be configured first.
                  Duplicate files are blocked.
                </p>
                {savoError && <Alert tone="error">{savoError}</Alert>}
                <form onSubmit={importSavo} className="cfg-form">
                  <Field label="Voucher event file">
                    <input
                      aria-label="Voucher event file"
                      type="file"
                      accept=".dat,.txt,text/plain"
                      onChange={(event) => {
                        setSavoFile(event.target.files?.[0] ?? null);
                        setSavoResult(null);
                        setSavoError('');
                      }}
                    />
                  </Field>
                  <Button type="submit" variant="primary" disabled={!savoFile || savoBusy}>
                    {savoBusy ? 'Importing…' : 'Import vouchers'}
                  </Button>
                </form>
                {savoResult && (
                  <section role="status" aria-label="Voucher event import result">
                    <h4>Import {savoResult.status}</h4>
                    <p>
                      {n(savoResult.record_count)} records · {n(savoResult.applied_count)} applied ·{' '}
                      {n(savoResult.rejected_count)} rejected
                    </p>
                    {savoResult.reject_download_url && (
                      <Button onClick={downloadSavoRejects}>Download rejected rows</Button>
                    )}
                    {savoResult.rejects.length > 0 && (
                      <ul aria-label="Rejected voucher events">
                        {savoResult.rejects.map((reject) => (
                          <li key={reject.line_id}>
                            Line {reject.line_id}: {reject.reason}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                )}
              </Card>
            </div>
          )}

          {tab === 'promotions' && canManage && (
            <div className="case-panel">
              <Card title="Prepare promotion references">
                <p className="hint">
                  Upload a promotion snapshot to prepare mapped promotion and offer references.
                  Invalid, incomplete, or duplicate rows stop the preparation. The source has no
                  control total, so snapshot completeness cannot be verified here.
                </p>
                {promotionError && <Alert tone="error">{promotionError}</Alert>}
                <form onSubmit={transformPromotions} className="cfg-form">
                  <Field label="Promotion snapshot file">
                    <input
                      aria-label="Promotion snapshot file"
                      type="file"
                      accept=".txt,text/plain"
                      onChange={(event) => {
                        setPromotionFile(event.target.files?.[0] ?? null);
                        setPromotionOutput(null);
                        setPromotionError('');
                      }}
                    />
                  </Field>
                  <Button
                    type="submit"
                    variant="primary"
                    disabled={!promotionFile || promotionBusy}
                  >
                    {promotionBusy ? 'Transforming…' : 'Transform promotion file'}
                  </Button>
                </form>
                {promotionOutput && (
                  <section role="status" aria-label="Promotion reference preparation result">
                    <h4>Promotion reference file ready</h4>
                    <p>
                      {promotionOutput.inputRecords === null
                        ? 'Validated promotion snapshot'
                        : `${n(promotionOutput.inputRecords)} source records`}
                      {promotionOutput.outputRecords !== null &&
                        ` · ${n(promotionOutput.outputRecords)} promotion records`}
                    </p>
                    <Button
                      onClick={() =>
                        downloadBlob('promotion-reference-file.txt', promotionOutput.blob)
                      }
                    >
                      Download prepared promotion file
                    </Button>
                  </section>
                )}
              </Card>
            </div>
          )}

          {tab === 'sources' && (
            <div className="case-panel">
              <Card title="Sources">
                <p className="hint">
                  Configure accepted source feeds and delivery schedules. Changes are recorded in
                  the audit trail.
                  {!canManage && ' Only an IT administrator can change them.'} Requiring POS Day
                  Close keeps a store day incomplete until its close event arrives.
                </p>
                <DataTable
                  columns={[
                    {
                      key: 'source',
                      header: 'Source',
                      primary: true,
                      width: '11%',
                      render: (s) => (
                        <>
                          {sourceLabel(s.source_system)}
                          <small className="act-sub" style={{ display: 'block' }}>
                            {SOURCE_NOTES[s.source_system]}
                          </small>
                        </>
                      ),
                    },
                    {
                      key: 'state',
                      header: 'Status',
                      width: '9%',
                      render: (s) =>
                        !s.enabled ? (
                          <Badge variant="secondary" size="sm">
                            Off
                          </Badge>
                        ) : s.configured === false ? (
                          <Badge variant="warning" size="sm">
                            Not connected
                          </Badge>
                        ) : (
                          <Badge variant="success" size="sm">
                            On
                          </Badge>
                        ),
                    },
                    ...(
                      [
                        ['enabled', 'Accept data'],
                        ['in_daily_batch', 'Nightly batch'],
                        ['manual_sync', 'Manual sync / upload'],
                      ] as [SourceSwitch, string][]
                    ).map(([field, header]) => ({
                      key: field,
                      header,
                      width: field === 'enabled' ? '7%' : field === 'in_daily_batch' ? '8%' : '9%',
                      render: (s: Source) => (
                        <input
                          type="checkbox"
                          role="switch"
                          aria-label={`${header} for ${sourceLabel(s.source_system)}`}
                          checked={s[field]}
                          disabled={
                            !canManage ||
                            (field !== 'enabled' && !s.enabled) ||
                            (['OMS', 'OMSControl'].includes(s.source_system) &&
                              field === 'in_daily_batch')
                          }
                          onChange={(e) => setSwitch(s, field, e.target.checked)}
                        />
                      ),
                    })),
                    {
                      key: 'day-close',
                      header: 'Require Day Close',
                      width: '10%',
                      render: (s: Source) =>
                        s.source_system === 'POS' ? (
                          <input
                            type="checkbox"
                            role="switch"
                            aria-label="Require POS Day Close marker"
                            checked={s.require_day_close}
                            disabled={!canManage || !s.enabled}
                            onChange={(e) => setSwitch(s, 'require_day_close', e.target.checked)}
                          />
                        ) : (
                          '—'
                        ),
                    },
                    {
                      key: 'expected-deliveries',
                      header: 'Expected POS deliveries',
                      width: '13%',
                      render: (s) =>
                        s.source_system === 'POS' ? (
                          <div className="imports-source-delivery-count">
                            <input
                              aria-label="Expected POS delivery count"
                              type="number"
                              min={1}
                              max={10000}
                              step={1}
                              value={
                                expectedDeliveryDrafts.POS ??
                                String(s.expected_delivery_count ?? '')
                              }
                              disabled={!canManage || !s.enabled || !s.require_day_close}
                              onChange={(event) =>
                                setExpectedDeliveryDrafts((all) => ({
                                  ...all,
                                  POS: event.target.value,
                                }))
                              }
                            />
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={!canManage || !s.enabled || !s.require_day_close}
                              onClick={() =>
                                void setExpectedDeliveryCount(s, expectedDeliveryDrafts.POS ?? '')
                              }
                            >
                              Save
                            </Button>
                          </div>
                        ) : (
                          '—'
                        ),
                    },
                    {
                      key: 'delivery',
                      header: 'Delivery',
                      width: '14%',
                      render: (s: Source) => (
                        <div className="imports-source-delivery">
                          <select
                            aria-label={`${sourceLabel(s.source_system)} delivery mode`}
                            value={s.delivery_mode}
                            disabled={!canManage || !s.enabled}
                            onChange={(e) =>
                              void setDelivery(s, {
                                delivery_mode: e.target.value as Source['delivery_mode'],
                              })
                            }
                          >
                            <option value="end-of-day">End of day</option>
                            <option value="trickle">Trickle polling</option>
                          </select>
                          {s.pulled && s.delivery_mode === 'trickle' && (
                            <div className="imports-source-polling">
                              <input
                                aria-label={`${sourceLabel(s.source_system)} polling interval in minutes`}
                                type="number"
                                min={5}
                                max={1440}
                                step={1}
                                value={
                                  intervalDrafts[s.source_system] ?? String(s.poll_interval_minutes)
                                }
                                disabled={!canManage || !s.enabled}
                                onChange={(e) =>
                                  setIntervalDrafts((all) => ({
                                    ...all,
                                    [s.source_system]: e.target.value,
                                  }))
                                }
                              />
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={!canManage || !s.enabled}
                                onClick={() =>
                                  void setDelivery(s, {
                                    poll_interval_minutes: Number(
                                      intervalDrafts[s.source_system] ?? s.poll_interval_minutes
                                    ),
                                  })
                                }
                              >
                                Save interval
                              </Button>
                            </div>
                          )}
                        </div>
                      ),
                    },
                    {
                      key: 'last',
                      header: 'Last delivery',
                      width: '10%',
                      render: (s) => (s.last_received_at ? when(s.last_received_at) : 'Never'),
                    },
                    {
                      key: 'held',
                      header: 'Quarantined',
                      numeric: true,
                      width: '9%',
                      render: (s) => n(s.quarantined),
                    },
                  ]}
                  rows={sources}
                  rowKey={(s) => s.source_system}
                  className="imports-source-table"
                />
              </Card>
              <PosCutoffCard canManage={canManage} />
              {sources
                .filter((s) => s.source_system === 'Shopify')
                .map((s) => (
                  <ShopifySyncCard
                    key={s.source_system}
                    source={s}
                    canManage={canManage}
                    onUpdated={(u) =>
                      setSources((all) =>
                        all.map((x) => (x.source_system === u.source_system ? u : x))
                      )
                    }
                    onSynced={load}
                  />
                ))}
              {sources
                .filter((s) => s.source_system === 'Shopify' || s.source_system === 'OMS')
                .map((s) => (
                  <OnlineStoreDayCutoffCard
                    key={`${s.source_system}-cutoff`}
                    source={s}
                    canManage={canManage}
                    onUpdated={(u) =>
                      setSources((all) =>
                        all.map((x) => (x.source_system === u.source_system ? u : x))
                      )
                    }
                  />
                ))}
            </div>
          )}

          {tab === 'upload' && (
            <div className="case-panel">
              <Card title="Manual source upload">
                <p className="hint">
                  Upload a POS event log or a CSV for another enabled source. Files are validated
                  and deduplicated before ingestion. Maximum file size: 24 MB.
                </p>
                {!canManage && (
                  <Alert tone="warning">Only an IT administrator can upload source files.</Alert>
                )}
                {uploadError && <Alert tone="error">{uploadError}</Alert>}
                {canManage && (
                  <form onSubmit={uploadManualFile} className="stack stack-md">
                    <div className="form-row">
                      <label className="field">
                        <span>File format</span>
                        <select
                          value={uploadFormat}
                          disabled={uploadBusy}
                          onChange={(event) => {
                            const next = event.target.value as 'csv' | 'rtlog';
                            setUploadFormat(next);
                            setUploadPreview(null);
                            setUploadDeliveryId('');
                            if (next === 'rtlog') setUploadSource('POS');
                          }}
                        >
                          <option value="csv">CSV source extract</option>
                          <option value="rtlog">POS event log</option>
                        </select>
                      </label>
                      <label className="field">
                        <span>Source system</span>
                        <select
                          value={uploadSource}
                          disabled={uploadBusy || uploadFormat === 'rtlog'}
                          onChange={(event) => {
                            setUploadSource(event.target.value);
                            setUploadProfileId('');
                            setUploadPreview(null);
                            setUploadDeliveryId('');
                          }}
                        >
                          {sources
                            .filter((source) => source.source_system !== 'Shopify')
                            .map((source) => (
                              <option key={source.source_system} value={source.source_system}>
                                {sourceLabel(source.source_system)}
                                {!source.enabled
                                  ? ' · switched off'
                                  : !source.manual_sync
                                    ? ' · manual upload off'
                                    : ''}
                              </option>
                            ))}
                        </select>
                      </label>
                      {uploadFormat === 'rtlog' && (
                        <label className="field">
                          <span>Currency</span>
                          <input
                            required
                            minLength={3}
                            maxLength={3}
                            disabled={uploadBusy}
                            value={uploadCurrency}
                            onChange={(event) => {
                              setUploadCurrency(event.target.value.toUpperCase());
                              setUploadPreview(null);
                              setUploadDeliveryId('');
                            }}
                          />
                        </label>
                      )}
                      {uploadFormat === 'csv' && (
                        <label className="field">
                          <span>Feed profile (optional)</span>
                          <select
                            value={uploadProfileId}
                            disabled={uploadBusy}
                            onChange={(event) => {
                              setUploadProfileId(event.target.value);
                              setUploadPreview(null);
                              setUploadDeliveryId('');
                            }}
                          >
                            <option value="">Use CSV headers as canonical columns</option>
                            {uploadProfiles
                              .filter((profile) => profile.source_system === uploadSource)
                              .map((profile) => (
                                <option key={profile.id} value={profile.id}>
                                  {profile.name}
                                </option>
                              ))}
                          </select>
                        </label>
                      )}
                      <label className="field">
                        <span>{uploadFormat === 'rtlog' ? 'POS event log file' : 'CSV file'}</span>
                        <input
                          ref={uploadInputRef}
                          required
                          type="file"
                          accept={uploadFormat === 'rtlog' ? '.dat,.rtlog,.txt' : '.csv,text/csv'}
                          disabled={uploadBusy}
                          onChange={(event) => {
                            const next = event.target.files?.[0] ?? null;
                            setUploadFile(next);
                            setUploadPreview(null);
                            setUploadDeliveryId('');
                            setUploadError(
                              next && next.size > 24 * 1024 * 1024
                                ? 'The file exceeds the 24 MB upload limit.'
                                : ''
                            );
                          }}
                        />
                      </label>
                    </div>
                    {uploadFormat === 'csv' && ingestContract && (
                      <div className="cluster">
                        <p className="hint">
                          {uploadTemplateDescription}
                          {uploadTemplateColumns.length > 0 && (
                            <>
                              <code>{uploadTemplateColumns.join(', ')}</code>
                              {selectedUploadProfile
                                ? '. Add at least one data row before uploading.'
                                : '. A feed profile maps source headers to these fields; add at least one data row before uploading.'}
                            </>
                          )}
                        </p>
                        <Button
                          variant="secondary"
                          onClick={downloadUploadTemplate}
                          disabled={uploadTemplateColumns.length === 0}
                        >
                          Download CSV template
                        </Button>
                      </div>
                    )}
                    {sources.find((source) => source.source_system === uploadSource)?.enabled ===
                      false && (
                      <Alert tone="warning">This source is switched off in Sources settings.</Alert>
                    )}
                    {sources.find((source) => source.source_system === uploadSource)
                      ?.manual_sync === false && (
                      <Alert tone="warning">
                        Manual upload is switched off for this source in Sources settings.
                      </Alert>
                    )}
                    {uploadPreview && (
                      <Card title="Review before ingesting">
                        <p className="hint">
                          {uploadPreview.format === 'rtlog' ? 'POS event log' : 'CSV'} preview for{' '}
                          <strong>{uploadSource}</strong>:{' '}
                          {uploadPreview.format === 'rtlog'
                            ? `${n(uploadPreview.records_received)} transactions in file; ${n(uploadPreview.valid)} mapped records valid and ${n(uploadPreview.quarantined)} expected to be quarantined.`
                            : `${n(uploadPreview.records_received)} records; ${n(uploadPreview.valid)} valid and ${n(uploadPreview.quarantined)} expected to be quarantined.`}
                        </p>
                        {uploadPreview.summary && <p className="hint">{uploadPreview.summary}</p>}
                        {uploadPreview.stores.length > 0 && (
                          <p className="hint">Stores: {uploadPreview.stores.join(', ')}</p>
                        )}
                        {uploadPreview.business_dates.length > 0 && (
                          <p className="hint">
                            Business dates: {uploadPreview.business_dates.join(', ')}
                          </p>
                        )}
                        {uploadPreview.errors.length > 0 && (
                          <Alert tone="warning">{uploadPreview.errors.join(' · ')}</Alert>
                        )}
                        {uploadPreview.blockers.length > 0 && (
                          <Alert tone="error">
                            This event log cannot be ingested yet:{' '}
                            {uploadPreview.blockers.join(' · ')} Resolve the file or mapping issues
                            and preview again; ask IT to map unsupported event types.
                          </Alert>
                        )}
                        {uploadPreview.warnings.length > 0 && (
                          <Alert tone="warning">
                            {uploadPreview.warnings.slice(0, 10).join(' · ')}
                          </Alert>
                        )}
                      </Card>
                    )}
                    <Button
                      variant="primary"
                      type="submit"
                      disabled={
                        uploadBusy ||
                        !uploadFile ||
                        !!uploadPreview?.blockers.length ||
                        !sources.find((source) => source.source_system === uploadSource)?.enabled ||
                        !sources.find((source) => source.source_system === uploadSource)
                          ?.manual_sync
                      }
                    >
                      {uploadBusy
                        ? uploadPreview
                          ? 'Ingesting…'
                          : 'Preparing preview…'
                        : uploadPreview
                          ? uploadPreview.blockers.length > 0
                            ? 'Fix file before ingesting'
                            : uploadPreview.format === 'rtlog' && uploadPreview.quarantined > 0
                              ? 'Ingest valid records'
                              : 'Confirm and ingest'
                          : 'Review file'}
                    </Button>
                  </form>
                )}
              </Card>
              {uploadResult && (
                <Card title="Upload result">
                  <p className="hint">
                    Delivery <code>{uploadResult.delivery_id}</code> ·{' '}
                    {sourceLabel(uploadResult.source_system)}
                  </p>
                  <div className="cc-run">
                    <span>
                      {n(uploadResult.records_received)} records ·{' '}
                      {n(uploadResult.records_archived)} archived ·{' '}
                      {n(uploadResult.duplicates_skipped)} duplicates skipped ·{' '}
                      {n(uploadResult.quarantined)} quarantined
                    </span>
                    <b>{n(uploadResult.transactions_created)} transactions</b>
                  </div>
                  {uploadResult.format === 'rtlog' && (
                    <p className="hint">
                      {n(uploadResult.register_events_created)} register events created;{' '}
                      {n(uploadResult.register_events_quarantined)} quarantined;{' '}
                      {n(uploadResult.not_mapped)} transaction records were not mapped.
                    </p>
                  )}
                  {uploadResult.problems.length > 0 && (
                    <Alert tone="warning">
                      {uploadResult.problems.slice(0, 10).join(' · ')}
                      {uploadResult.problems.length > 10 && ' · More parser warnings omitted.'}
                    </Alert>
                  )}
                  {uploadResult.automatic_audit?.enabled && (
                    <div className="stack stack-sm">
                      <b>Automatic audit after import</b>
                      {uploadResult.automatic_audit.pipeline === 'jobs' &&
                      uploadResult.automatic_audit.runs.length === 0 ? (
                        <p className="hint" role="status">
                          {[
                            uploadResult.automatic_audit.settle_jobs_enqueued
                              ? `${n(uploadResult.automatic_audit.settle_jobs_enqueued)} Store Day ${uploadResult.automatic_audit.settle_jobs_enqueued === 1 ? 'job' : 'jobs'} queued`
                              : null,
                            uploadResult.automatic_audit.audit_jobs_enqueued
                              ? `${n(uploadResult.automatic_audit.audit_jobs_enqueued)} audit ${uploadResult.automatic_audit.audit_jobs_enqueued === 1 ? 'job' : 'jobs'} queued`
                              : null,
                            uploadResult.automatic_audit.bank_settlement_jobs_enqueued
                              ? `${n(uploadResult.automatic_audit.bank_settlement_jobs_enqueued)} bank settlement ${uploadResult.automatic_audit.bank_settlement_jobs_enqueued === 1 ? 'job' : 'jobs'} queued`
                              : null,
                          ]
                            .filter(Boolean)
                            .join(' · ') || 'Audit work queued.'}{' '}
                          Check <Link href="/diagnostics/health">System Health</Link> for progress.
                        </p>
                      ) : (
                        <div className="table-scroll">
                          <table className="data-table" aria-label="Automatic audit outcomes">
                            <thead>
                              <tr>
                                <th scope="col">Date and stores</th>
                                <th scope="col">Audit result</th>
                                <th scope="col">Store Day</th>
                                <th scope="col">Case investigation</th>
                                <th scope="col">Next action</th>
                              </tr>
                            </thead>
                            <tbody>
                              {uploadResult.automatic_audit.runs.map((auditRun) => {
                                const transactions =
                                  auditRun.transactions_examined ??
                                  auditRun.reconciliation?.transactions_examined ??
                                  0;
                                const cases =
                                  auditRun.cases_created ??
                                  auditRun.reconciliation?.cases_created ??
                                  0;
                                const reconciliationDeferred =
                                  auditRun.reconciliation_deferred ||
                                  auditRun.reconciliation?.deferred;
                                const deferredStores =
                                  auditRun.deferred_stores ??
                                  auditRun.reconciliation_scope?.deferred_stores ??
                                  0;
                                return (
                                  <tr
                                    key={`${auditRun.business_date}:${auditRun.store_ids.join(',')}`}
                                  >
                                    <td>
                                      {formatBusinessDate(auditRun.business_date)} ·{' '}
                                      {countLabel(auditRun.stores, 'store')}
                                    </td>
                                    <td>
                                      {auditRun.error
                                        ? auditRun.error
                                        : reconciliationDeferred
                                          ? `Deferred until close${deferredStores ? ` · ${countLabel(deferredStores, 'store')} still open` : ''}`
                                          : `${countLabel(transactions, 'transaction')} checked · ${countLabel(cases, 'case')} raised`}
                                    </td>
                                    <td>
                                      {auditRun.store_days
                                        ? `${n(auditRun.store_days.opened)} opened · ${n(auditRun.store_days.totaled)} totaled · ${n(auditRun.store_days.closed)} closed · ${n(auditRun.store_days.needs_review)} needs review · ${n(auditRun.store_days.failed)} failed`
                                        : '—'}
                                    </td>
                                    <td>
                                      {auditRun.case_investigation
                                        ? caseInvestigationLabel(auditRun.case_investigation)
                                        : '—'}
                                    </td>
                                    <td>
                                      <div className="stack stack-sm">
                                        {runHasCasesToReview(auditRun) &&
                                          auditRun.store_ids.length > 0 &&
                                          (canReviewCases ? (
                                            <Link
                                              href={`/cases?${new URLSearchParams({
                                                store: auditRun.store_ids.join(','),
                                                date_from: auditRun.business_date,
                                                date_to: auditRun.business_date,
                                              }).toString()}`}
                                            >
                                              Review cases
                                            </Link>
                                          ) : (
                                            <span className="act-sub">
                                              Sales Auditor or Finance must review these cases.
                                            </span>
                                          ))}
                                        {auditRun.error && canReconcile && (
                                          <Button
                                            size="sm"
                                            variant="secondary"
                                            disabled={reconcileBusy}
                                            onClick={() =>
                                              void runManualReconciliation(
                                                auditRun.business_date,
                                                auditRun.store_ids
                                              )
                                            }
                                          >
                                            {reconcileBusy
                                              ? 'Retrying reconciliation…'
                                              : `Retry reconciliation for ${auditRun.business_date}`}
                                          </Button>
                                        )}
                                      </div>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}
                </Card>
              )}
              {canReconcile && (
                <Card title="Audit a business day">
                  <p className="hint">
                    Run after POS transactions and control totals arrive. Covers accessible stores
                    for this date, including payment and settlement exceptions.
                  </p>
                  {reconcileError && <Alert tone="error">{reconcileError}</Alert>}
                  <form
                    className="toolbar"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void runManualReconciliation();
                    }}
                  >
                    <label className="field">
                      <span>Business date</span>
                      <input
                        required
                        type="date"
                        value={reconcileDate}
                        onChange={(event) => setReconcileDate(event.target.value)}
                      />
                    </label>
                    <Button
                      variant="primary"
                      type="submit"
                      disabled={reconcileBusy || !reconcileDate}
                    >
                      {reconcileBusy ? 'Auditing…' : 'Run reconciliation'}
                    </Button>
                  </form>
                  {manualRecon && (
                    <div className="cc-run" role="status">
                      {manualRecon.deferred ? (
                        <span>
                          Sales/source reconciliation deferred until operational close.{' '}
                          {manualRecon.reason ?? 'The Store Day Agent has not closed this day yet.'}
                        </span>
                      ) : (
                        <>
                          <span>
                            {countLabel(manualRecon.transactions_examined ?? 0, 'transaction')}{' '}
                            examined · {countLabel(manualRecon.matched_pairs ?? 0, 'matched pair')}
                            {manualRecon.store_days && (
                              <>
                                {' · '}
                                {n(manualRecon.store_days.opened)} store days opened ·{' '}
                                {n(manualRecon.store_days.totaled)} totaled ·{' '}
                                {n(manualRecon.store_days.closed)} closed ·{' '}
                                {n(manualRecon.store_days.needs_review)} need review
                              </>
                            )}
                          </span>
                          <b>{countLabel(manualRecon.cases_created ?? 0, 'case')} raised</b>
                        </>
                      )}
                    </div>
                  )}
                </Card>
              )}
            </div>
          )}

          {tab === 'runs' && (
            <section className="cc-card">
              <p className="hint" style={{ marginBottom: '.75rem' }}>
                Batches load configured source records and reconcile transactions for a business
                date. IT can retry a failed run from its details.
              </p>
              <Toolbar>
                <FilterField label="From">
                  <input
                    type="date"
                    aria-label="Batch business date from"
                    value={runStart}
                    max={runEnd || undefined}
                    onChange={(event) => {
                      clearBatchRunLink();
                      setRunStart(event.target.value);
                      setRunPage(1);
                    }}
                  />
                </FilterField>
                <FilterField label="To">
                  <input
                    type="date"
                    aria-label="Batch business date to"
                    value={runEnd}
                    min={runStart || undefined}
                    onChange={(event) => {
                      clearBatchRunLink();
                      setRunEnd(event.target.value);
                      setRunPage(1);
                    }}
                  />
                </FilterField>
                <FilterField label="Status">
                  <select
                    aria-label="Batch run status"
                    value={runStatus}
                    onChange={(event) => {
                      clearBatchRunLink();
                      setRunStatus(event.target.value);
                      setRunPage(1);
                    }}
                  >
                    <option value="">All statuses</option>
                    <option value="Running">Running</option>
                    <option value="Succeeded">Succeeded</option>
                    <option value="Partial">Partial</option>
                    <option value="Failed">Failed</option>
                  </select>
                </FilterField>
              </Toolbar>
              {runHistoryError && (
                <div className="stack-sm">
                  <Alert tone="error">{runHistoryError}</Alert>
                  {runs.length === 0 && (
                    <div>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={runHistoryLoading}
                        onClick={() => void loadRunHistory()}
                      >
                        {runHistoryLoading ? 'Retrying…' : 'Retry loading batch history'}
                      </Button>
                    </div>
                  )}
                </div>
              )}
              {!runHistoryLoading && !runHistoryError && runs.length === 0 ? (
                <EmptyState title="No batch runs yet">
                  <p>
                    {canManage
                      ? 'Change the filters or run the nightly batch to create a new run.'
                      : 'Change the filters or ask IT to start a batch run.'}
                  </p>
                </EmptyState>
              ) : runHistoryError && runs.length === 0 ? null : (
                <DataTable
                  columns={[
                    {
                      key: 'c0',
                      header: 'Business date',
                      primary: true,
                      render: (r) => r.business_date,
                      csvValue: (r) => r.business_date,
                    },
                    {
                      key: 'c1',
                      header: 'Status',
                      render: (r) => (
                        <>
                          <span className={`badge badge-sm ${runTone(r.status)}`}>
                            {statusLabel(String(r.status))}
                          </span>
                          {r.error && <small className="pl-err">{r.error}</small>}
                        </>
                      ),
                      csvValue: (r) => `${r.status}${r.error ? ` · ${r.error}` : ''}`,
                    },
                    {
                      key: 'c2',
                      header: 'Started',
                      nowrap: true,
                      render: (r) => when(r.started_at),
                      csvValue: (r) => r.started_at,
                    },
                    {
                      key: 'c3',
                      header: 'Loaded',
                      numeric: true,
                      render: (r) => n(r.transactions_loaded),
                      csvValue: (r) => r.transactions_loaded,
                    },
                    {
                      key: 'c4',
                      header: 'Matched',
                      numeric: true,
                      render: (r) => n(r.matched_pairs),
                      csvValue: (r) => r.matched_pairs,
                    },
                    {
                      key: 'c5',
                      header: 'Cases',
                      numeric: true,
                      render: (r) => n(r.cases_created),
                      csvValue: (r) => r.cases_created,
                    },
                    {
                      key: 'c6',
                      header: 'Trigger',
                      render: (r) => triggerLabel(r.trigger),
                      csvValue: (r) => triggerLabel(r.trigger),
                    },
                    {
                      key: 'c7',
                      header: 'Today’s Store Days',
                      render: (r) =>
                        r.store_day_open_status ? (
                          <>
                            <span className={`badge badge-sm ${runTone(r.store_day_open_status)}`}>
                              {statusLabel(String(r.store_day_open_status))}
                            </span>
                            <small className="act-sub">
                              {r.store_day_open_status === 'Succeeded'
                                ? `${n(r.store_days_opened)} opened · ${n(r.store_days_already_open)} already open`
                                : r.store_day_open_error}
                            </small>
                          </>
                        ) : (
                          'Not run'
                        ),
                      csvValue: (r) =>
                        r.store_day_open_status
                          ? `${r.store_day_open_status}: ${r.store_day_open_status === 'Succeeded' ? `${r.store_days_opened} opened · ${r.store_days_already_open} already open` : r.store_day_open_error || ''}`
                          : 'Not run',
                    },
                    {
                      key: 'detail',
                      header: 'Process detail',
                      csvSkip: true,
                      render: (r) => (
                        <Button
                          size="sm"
                          variant="secondary"
                          aria-label={`Open batch run ${r.business_date} ${r.id}`}
                          onClick={() => openBatchRun(r)}
                        >
                          Open run
                        </Button>
                      ),
                    },
                  ]}
                  rows={runHistoryLoading ? null : runs}
                  rowKey={(r) => String(r.id)}
                  csvFileName="batch-runs-visible.csv"
                  footer={
                    <PageNav
                      page={runPage}
                      hasMore={runHasMore}
                      pageSize={runPageSize}
                      onPageSize={(size) => {
                        setRunPageSize(size);
                        setRunPage(1);
                      }}
                      onPage={setRunPage}
                    />
                  }
                />
              )}
              {selectedRunId && (
                <div ref={runDetailRef} id="batch-run-detail">
                  <Card title="Batch process detail">
                    {runDetailLoading && <p className="hint">Loading batch run…</p>}
                    {runDetailError && <Alert tone="error">{runDetailError}</Alert>}
                    {selectedRun && (
                      <div className="stack-sm">
                        <div className="cluster">
                          <Badge
                            variant={
                              selectedRun.status === 'Succeeded'
                                ? 'success'
                                : selectedRun.status === 'Failed'
                                  ? 'error'
                                  : 'warning'
                            }
                          >
                            {selectedRun.status}
                          </Badge>
                          <span className="hint">Run ID: {selectedRun.id}</span>
                          <span className="hint">Business date: {selectedRun.business_date}</span>
                          <span className="hint">Trigger: {triggerLabel(selectedRun.trigger)}</span>
                        </div>
                        <div className="cluster">
                          <span>{n(selectedRun.transactions_loaded)} transactions loaded</span>
                          <span>{n(selectedRun.matched_pairs)} matched pairs</span>
                          <span>{n(selectedRun.cases_created)} cases created</span>
                        </div>
                        <p className="hint" style={{ margin: 0 }}>
                          Started {when(selectedRun.started_at)}
                          {selectedRun.finished_at &&
                            ` · Finished ${when(selectedRun.finished_at)}`}
                          {selectedRun.heartbeat_at &&
                            ` · Last progress ${when(selectedRun.heartbeat_at)}`}
                        </p>
                        {selectedRun.error && <Alert tone="error">{selectedRun.error}</Alert>}
                        {selectedRun.store_day_open_status && (
                          <div>
                            <b>Store-day opening: {selectedRun.store_day_open_status}</b>
                            <p className="hint" style={{ margin: 'var(--space-xs) 0' }}>
                              {selectedRun.store_day_open_status === 'Succeeded'
                                ? `${n(selectedRun.store_days_opened)} opened · ${n(selectedRun.store_days_already_open)} already open`
                                : selectedRun.store_day_open_error || 'No additional detail.'}
                            </p>
                          </div>
                        )}
                        {!!selectedRun.source_counts && (
                          <div className="cluster">
                            {Object.entries(selectedRun.source_counts).map(([source, count]) => (
                              <span key={source}>
                                {source}: {n(count)}
                              </span>
                            ))}
                          </div>
                        )}
                        {selectedRun.status === 'Failed' && canManage && (
                          <div className="stack-sm">
                            <p className="hint" style={{ margin: 0 }}>
                              Retry starts a new batch for this exact business date. Previously
                              archived source records are checked for duplicates.
                            </p>
                            <div>
                              <Button
                                variant="primary"
                                disabled={!!busy}
                                onClick={() => void retryFailedBatch()}
                              >
                                {busy === 'batch'
                                  ? 'Retrying batch…'
                                  : `Retry batch for ${selectedRun.business_date}`}
                              </Button>
                            </div>
                          </div>
                        )}
                        <div className="row-actions">
                          <Button variant="secondary" onClick={() => void copyBatchRunLink()}>
                            Copy run link
                          </Button>
                          <Button
                            variant="secondary"
                            disabled={runExporting || !selectedRun}
                            onClick={() => void downloadBatchRun()}
                          >
                            {runExporting ? 'Preparing CSV…' : 'Download run report'}
                          </Button>
                          <Button variant="secondary" onClick={closeBatchRun}>
                            Close detail
                          </Button>
                        </div>
                      </div>
                    )}
                  </Card>
                </div>
              )}
            </section>
          )}

          {tab === 'feeds' && (
            <div className="case-panel">
              <section className="cc-card">
                <h3>Feed freshness</h3>
                <p className="hint" style={{ marginBottom: '.6rem' }}>
                  Each source feed is expected on a schedule.{' '}
                  {canManage ? (
                    <>
                      Edit schedules and mappings under{' '}
                      <Link href="/settings#integrations">Settings → Integrations</Link>.
                    </>
                  ) : (
                    'Ask IT to edit schedules and mappings under Settings → Integrations.'
                  )}
                </p>
                {feedHealth.length === 0 ? (
                  <p className="cc-empty">No source-feed profiles are configured.</p>
                ) : (
                  <DataTable
                    columns={[
                      {
                        key: 'c0',
                        header: 'Profile',
                        primary: true,
                        render: (f) => (
                          <>
                            {f.name}
                            <small className="act-sub"> {sourceLabel(f.source_system)}</small>
                          </>
                        ),
                        csvValue: (f) => `${f.name} · ${sourceLabel(f.source_system)}`,
                      },
                      {
                        key: 'c1',
                        header: 'Schedule',
                        render: (f) => f.schedule || 'Not set',
                        csvValue: (f) => f.schedule || 'Not set',
                      },
                      {
                        key: 'c2',
                        header: 'Last receipt',
                        render: (f) => (
                          <>
                            {f.last_received_at ? (
                              <>
                                {when(f.last_received_at)}
                                <small className="act-sub"> {ago(f.age_hours)}</small>
                              </>
                            ) : (
                              '—'
                            )}
                          </>
                        ),
                        csvValue: (f) =>
                          f.last_received_at
                            ? `${f.last_received_at}${f.age_hours == null ? '' : ` · ${f.age_hours} hours ago`}`
                            : '—',
                      },
                      {
                        key: 'c3',
                        header: 'Freshness',
                        render: (f) => (
                          <>
                            <span className={`badge badge-sm ${feedTone(f.state)}`}>
                              {statusLabel(String(freshnessLabel(f.state)))}
                            </span>
                          </>
                        ),
                        csvValue: (f) => freshnessLabel(f.state),
                      },
                    ]}
                    rows={feedHealth}
                    rowKey={(f) => String(f.profile_id)}
                    csvFileName="source-feed-freshness-visible.csv"
                  />
                )}
              </section>
              <section className="cc-card">
                <h3>Source delivery history</h3>
                <p className="hint" style={{ marginBottom: '.6rem' }}>
                  Deliveries are archived read-only before normalization. Search and export the full
                  matching delivery history.
                </p>
                <Toolbar>
                  <FilterField label="Source">
                    <select
                      aria-label="Delivery source"
                      value={deliverySource}
                      onChange={(event) => {
                        setDeliverySource(event.target.value);
                        setDeliveryPage(1);
                      }}
                    >
                      <option value="">All sources</option>
                      {sources.map((source) => (
                        <option key={source.source_system} value={source.source_system}>
                          {sourceLabel(source.source_system)}
                        </option>
                      ))}
                    </select>
                  </FilterField>
                  <FilterField label="Received from">
                    <input
                      type="date"
                      aria-label="Delivery received from"
                      value={deliveryStart}
                      max={deliveryEnd || undefined}
                      onChange={(event) => {
                        setDeliveryStart(event.target.value);
                        setDeliveryPage(1);
                      }}
                    />
                  </FilterField>
                  <FilterField label="Received to">
                    <input
                      type="date"
                      aria-label="Delivery received to"
                      value={deliveryEnd}
                      min={deliveryStart || undefined}
                      onChange={(event) => {
                        setDeliveryEnd(event.target.value);
                        setDeliveryPage(1);
                      }}
                    />
                  </FilterField>
                  <FilterField label="Search">
                    <input
                      type="search"
                      aria-label="Search delivery IDs"
                      placeholder="Delivery ID"
                      value={deliverySearchDraft}
                      onChange={(event) => setDeliverySearchDraft(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') {
                          setDeliveryQuery(deliverySearchDraft.trim());
                          setDeliveryPage(1);
                        }
                      }}
                    />
                  </FilterField>
                  <Button
                    size="sm"
                    onClick={() => {
                      setDeliveryQuery(deliverySearchDraft.trim());
                      setDeliveryPage(1);
                    }}
                  >
                    Search
                  </Button>
                </Toolbar>
                {deliveryError && <Alert tone="error">{deliveryError}</Alert>}
                {!deliveryLoading && deliveries.length === 0 ? (
                  <EmptyState title="No source deliveries match">
                    <p>Change the source, date range, or delivery ID search.</p>
                  </EmptyState>
                ) : (
                  <DataTable
                    columns={[
                      {
                        key: 'source',
                        header: 'Source',
                        primary: true,
                        render: (delivery) => sourceLabel(delivery.source_system),
                        csvValue: (delivery) => sourceLabel(delivery.source_system),
                      },
                      {
                        key: 'delivery',
                        header: 'Delivery',
                        render: (delivery) => delivery.delivery_id,
                        csvValue: (delivery) => delivery.delivery_id,
                      },
                      {
                        key: 'received',
                        header: 'Received',
                        nowrap: true,
                        render: (delivery) => when(delivery.received_at),
                        csvValue: (delivery) => delivery.received_at,
                      },
                      {
                        key: 'records',
                        header: 'Records',
                        numeric: true,
                        render: (delivery) => n(delivery.records),
                        csvValue: (delivery) => delivery.records,
                      },
                      {
                        key: 'processed',
                        header: 'Processed',
                        numeric: true,
                        render: (delivery) => n(delivery.processed),
                        csvValue: (delivery) => delivery.processed,
                      },
                      {
                        key: 'quarantined',
                        header: 'Quarantined',
                        numeric: true,
                        render: (delivery) =>
                          delivery.quarantined > 0 ? (
                            <Button
                              size="sm"
                              variant="secondary"
                              aria-label={`Review ${delivery.quarantined} quarantined records from ${delivery.delivery_id}`}
                              onClick={() => reviewDeliveryQuarantine(delivery)}
                            >
                              {n(delivery.quarantined)} review
                            </Button>
                          ) : (
                            0
                          ),
                        csvValue: (delivery) => delivery.quarantined,
                      },
                      {
                        key: 'error',
                        header: 'Latest error',
                        render: (delivery) => delivery.last_error || '—',
                        csvValue: (delivery) => delivery.last_error || '—',
                      },
                    ]}
                    rows={deliveryLoading ? null : deliveries}
                    rowKey={(delivery) => `${delivery.source_system}-${delivery.delivery_id}`}
                    csvFileName="source-deliveries-visible.csv"
                    footer={
                      <PageNav
                        page={deliveryPage}
                        hasMore={deliveryHasMore}
                        pageSize={deliveryPageSize}
                        onPageSize={(size) => {
                          setDeliveryPageSize(size);
                          setDeliveryPage(1);
                        }}
                        onPage={setDeliveryPage}
                      />
                    }
                  />
                )}
              </section>
            </div>
          )}

          {tab === 'quarantine' && (
            <section className="cc-card">
              <p className="hint" style={{ marginBottom: '.75rem' }}>
                Records that failed validation are held here instead of being loaded. Fix the source
                and re-deliver them.
              </p>
              {quarantineSource && quarantineDeliveryId && (
                <div className="row-actions" style={{ marginBottom: 'var(--space-sm)' }}>
                  {canManage &&
                  sources.some(
                    (source) =>
                      source.source_system === quarantineSource &&
                      source.enabled &&
                      source.manual_sync
                  ) ? (
                    <Button size="sm" onClick={prepareCorrectedDelivery}>
                      Prepare corrected {sourceLabel(quarantineSource)} file
                    </Button>
                  ) : (
                    <span className="hint">
                      {canManage
                        ? 'Correct this source upstream and wait for its next configured delivery.'
                        : 'Ask IT to correct the source and arrange a new delivery.'}
                    </span>
                  )}
                </div>
              )}
              <Toolbar
                count={
                  quarantineLoading
                    ? 'Loading quarantined records…'
                    : quarantineError || quarantineRows.length === 0
                      ? undefined
                      : `Page ${quarantinePage} · ${n(quarantineRows.length)} quarantined record${quarantineRows.length === 1 ? '' : 's'} shown${quarantineHasMore ? ' · more available' : ''}`
                }
              >
                <FilterField label="Source">
                  <select
                    aria-label="Quarantine source"
                    value={quarantineSource}
                    onChange={(event) => {
                      setQuarantineSource(event.target.value);
                      setQuarantinePage(1);
                    }}
                  >
                    <option value="">All sources</option>
                    {sources.map((source) => (
                      <option key={source.source_system} value={source.source_system}>
                        {sourceLabel(source.source_system)}
                      </option>
                    ))}
                  </select>
                </FilterField>
                <FilterField label="Search">
                  <input
                    type="search"
                    aria-label="Filter by delivery ID"
                    placeholder="Delivery ID"
                    value={quarantineDeliveryId}
                    onChange={(event) => {
                      setQuarantineDeliveryId(event.target.value);
                      setQuarantinePage(1);
                    }}
                  />
                </FilterField>
                <FilterField label="Received from">
                  <input
                    type="date"
                    aria-label="Quarantine received from"
                    value={quarantineStart}
                    max={quarantineEnd || undefined}
                    onChange={(event) => {
                      setQuarantineStart(event.target.value);
                      setQuarantinePage(1);
                    }}
                  />
                </FilterField>
                <FilterField label="Received to">
                  <input
                    type="date"
                    aria-label="Quarantine received to"
                    value={quarantineEnd}
                    min={quarantineStart || undefined}
                    onChange={(event) => {
                      setQuarantineEnd(event.target.value);
                      setQuarantinePage(1);
                    }}
                  />
                </FilterField>
                <FilterField label="Search">
                  <input
                    type="search"
                    aria-label="Search quarantined record ID or reason"
                    placeholder="Record ID or reason"
                    value={quarantineSearchDraft}
                    onChange={(event) => setQuarantineSearchDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        setQuarantineQuery(quarantineSearchDraft.trim());
                        setQuarantinePage(1);
                      }
                    }}
                  />
                </FilterField>
                <Button
                  size="sm"
                  onClick={() => {
                    setQuarantineQuery(quarantineSearchDraft.trim());
                    setQuarantinePage(1);
                  }}
                >
                  Search
                </Button>
              </Toolbar>
              {quarantineError && (
                <Alert
                  tone="error"
                  action={
                    <Button size="sm" onClick={() => void loadQuarantine()}>
                      Retry quarantine
                    </Button>
                  }
                >
                  {quarantineError}
                </Alert>
              )}
              {quarantineError ? null : !quarantineLoading && quarantineRows.length === 0 ? (
                <EmptyState title="Nothing in quarantine">
                  <p>Try changing the source, delivery ID, date range, or search phrase.</p>
                </EmptyState>
              ) : (
                <DataTable
                  columns={[
                    {
                      key: 'c0',
                      header: 'Source',
                      primary: true,
                      render: (q) => sourceLabel(q.source_system),
                      csvValue: (q) => sourceLabel(q.source_system),
                    },
                    {
                      key: 'c1',
                      header: 'Delivery',
                      render: (q) => q.delivery_id,
                      csvValue: (q) => q.delivery_id,
                    },
                    {
                      key: 'c2',
                      header: 'Record',
                      render: (q) => q.source_record_id,
                      csvValue: (q) => q.source_record_id,
                    },
                    {
                      key: 'c3',
                      header: 'Received',
                      nowrap: true,
                      render: (q) => when(q.received_at),
                      csvValue: (q) => q.received_at,
                    },
                    {
                      key: 'c4',
                      header: 'Reason',
                      render: (q) => q.reason,
                      csvValue: (q) => q.reason,
                    },
                  ]}
                  rows={quarantineLoading ? null : quarantineRows}
                  rowKey={(q) => String(q.id)}
                  csvFileName="quarantined-source-records-visible.csv"
                  footer={
                    <PageNav
                      page={quarantinePage}
                      hasMore={quarantineHasMore}
                      pageSize={quarantinePageSize}
                      onPageSize={(size) => {
                        setQuarantinePageSize(size);
                        setQuarantinePage(1);
                      }}
                      onPage={setQuarantinePage}
                    />
                  }
                />
              )}
            </section>
          )}

          {tab === 'demo' && !canManage && (
            <Alert tone="warning">Demo tools are available only to IT operators.</Alert>
          )}
          {tab === 'demo' && canManage && (
            <div className="case-panel">
              <Alert tone="warning">
                Demo tools create or delete sample data. They are for testing and do not run in
                production.
              </Alert>
              <div className="case-panel case-two">
                <section className="cc-card">
                  <h3>Step by step</h3>
                  <p className="hint" style={{ marginBottom: '.6rem' }}>
                    Run the nightly batch does both steps at once. Use these to see each step on its
                    own.
                  </p>
                  <div className="cc-actions">
                    <Button
                      disabled={!!busy}
                      onClick={() =>
                        run('feed', async () => {
                          const { data } = await api.post('/api/ingest/simulate');
                          setIngestRes(data);
                          return '1. Synthetic day ingested.';
                        })
                      }
                    >
                      {busy === 'feed' ? 'Ingesting…' : '1. Ingest synthetic day'}
                    </Button>
                    <Button
                      disabled={!!busy}
                      onClick={() =>
                        run('recon', async () => {
                          const { data } = await api.post(
                            `/api/reconcile?business_date=${encodeURIComponent(reconcileDate)}`
                          );
                          const result = data.reconciliation ?? data;
                          setRecon({
                            ...result,
                            store_days: data.store_days ?? result.store_days,
                            reconciliation_scope:
                              data.reconciliation_scope ?? result.reconciliation_scope,
                          });
                          return result.deferred
                            ? '2. Sales/source reconciliation deferred until operational close.'
                            : `2. Reconciled: ${countLabel(result.cases_created, 'case')} raised.`;
                        })
                      }
                    >
                      {busy === 'recon' ? 'Reconciling…' : '2. Run reconciliation'}
                    </Button>
                  </div>
                  {ingestRes && (
                    <div className="sd-section">
                      <h3>Last ingestion</h3>
                      {Object.entries(ingestRes).map(([src, r]) => (
                        <div key={src} className="cc-run">
                          <b>{src}</b>
                          <span>
                            {r.received} received · {r.archived} archived · {r.duplicates_skipped}{' '}
                            duplicate skipped · {r.quarantined} quarantined
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                  {recon && (
                    <div className="sd-section">
                      <h3>Last reconciliation</h3>
                      <div className="cc-run">
                        <span>
                          Examined {n(recon.transactions_examined ?? 0)} · matched pairs{' '}
                          {n(recon.matched_pairs ?? 0)}
                        </span>
                        <b>{n(recon.cases_created ?? 0)} cases</b>
                      </div>
                      {Object.entries(recon.exceptions ?? {}).map(([k, v]) => (
                        <div key={k} className="cc-run">
                          <span>{humanizeKey(k)}</span>
                          <b>{v}</b>
                        </div>
                      ))}
                      {(recon.cases_created ?? 0) > 0 && (
                        <p style={{ margin: '.6rem 0 0' }}>
                          <Link href="/">Open the Command Center →</Link>
                        </p>
                      )}
                    </div>
                  )}
                </section>
                <section className="cc-card">
                  <h3>Volume test</h3>
                  <p className="hint" style={{ marginBottom: '.6rem' }}>
                    Adds 50,000 synthetic cases to test Action Center performance. They have no
                    exceptions, so they cannot be investigated.
                  </p>
                  <div className="cc-actions">
                    <Button
                      disabled={!!busy}
                      onClick={() =>
                        run('vol', async () => {
                          const { data } = await api.post(
                            '/api/action-center/scale-demo?cases=50000'
                          );
                          return `Loaded 50,000 synthetic cases (${n(data.total_cases)} total).`;
                        })
                      }
                    >
                      {busy === 'vol' ? 'Loading…' : 'Load 50k synthetic cases'}
                    </Button>
                    {confirmClr ? (
                      <span className="confirm-inline">
                        Delete all synthetic cases?
                        <Button
                          variant="danger"
                          size="sm"

                          disabled={!!busy}
                          onClick={() => {
                            setConfirmClr(false);
                            run('clr', async () => {
                              const { data } = await api.delete('/api/action-center/scale-demo');
                              return `Removed ${n(data.deleted)} synthetic cases.`;
                            });
                          }}
                        >
                          Yes, remove
                        </Button>
                        <Button
                          size="sm"

                          onClick={() => setConfirmClr(false)}
                        >
                          Cancel
                        </Button>
                      </span>
                    ) : (
                      <Button disabled={!!busy} onClick={() => setConfirmClr(true)}>
                        Remove synthetic cases
                      </Button>
                    )}
                  </div>
                </section>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
