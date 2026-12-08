'use client';

import { formatNumber } from '@/lib/preferences';
import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api, ACRow, Case } from '@/lib/api';
import { humanizeKey, statusLabel } from '@/lib/humanize';
import { CaseTable, SortKey, SortState } from '@/components/CaseTable';
import { SkeletonRows } from '@/components/Feedback';
import { useDataChanged } from '@/lib/sync';
import {
  Alert,
  Button,
  EmptyState,
  FilterField,
  PageHeader,
  Pager,
  Segmented,
  SavedViews,
  Toolbar,
  useNameDialog,
} from '@/components/ui';

// Server-side sort keys (Case.* columns) for each table column.
const SORT_PARAM: Record<SortKey, string> = {
  case_number: 'case_number',
  case_type: 'type',
  store_id: 'store',
  total_exception_amount: 'amount',
  total_exposure: 'exposure',
  evidence_completeness: 'evidence',
  priority: 'priority',
  status: 'status',
};
const SORT_KEY = Object.fromEntries(
  Object.entries(SORT_PARAM).map(([key, value]) => [value, key])
) as Record<string, SortKey>;
interface SavedCaseView {
  name: string;
  params: {
    q?: string;
    status?: string;
    priority?: string;
    assignee?: string;
    store?: string;
    date_from?: string;
    date_to?: string;
    sort?: string;
    dir?: 'asc' | 'desc';
    page?: string;
    page_size?: string;
  };
}
const toCase = (r: ACRow) =>
  ({
    id: r.id,
    case_number: r.case_number,
    case_type: r.case_type,
    store_id: r.store_id,
    currency: r.currency,
    amount_needs_review: r.amount_needs_review,
    status: r.status,
    priority: r.priority,
    total_exception_amount: r.amount,
    total_exposure: r.exposure,
    evidence_completeness: r.evidence,
    business_date: r.business_date,
    investigation_status: r.investigation_status,
    assigned_to: r.assigned_to,
    sla_due_at: r.sla_due_at,
    sla_state: r.sla_state,
    snoozed_until: r.snoozed_until,
  }) as unknown as Case;

export default function CasesPage() {
  const [rows, setRows] = useState<Case[]>([]);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [statuses, setStatuses] = useState<{ value: string; count: number }[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [status, setStatus] = useState('');
  const [priority, setPriority] = useState('');
  const [assignee, setAssignee] = useState('');
  const [store, setStore] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sort, setSort] = useState<SortState | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [ready, setReady] = useState(false);
  const [savedViews, setSavedViews] = useState<SavedCaseView[]>([]);
  const [savedViewsError, setSavedViewsError] = useState(false);
  const savedViewSaveQueue = useRef<Promise<unknown>>(Promise.resolve());
  const skipPageReset = useRef(false);
  const seq = useRef(0);

  // Restore filters from the URL once, then keep the URL in sync so views can be shared.
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    setQ(p.get('q') ?? '');
    setDebouncedQ(p.get('q') ?? '');
    setStatus(p.get('status') ?? '');
    setPriority(p.get('priority') ?? '');
    setAssignee(p.get('assignee') ?? '');
    setStore(p.get('store') ?? '');
    setDateFrom(p.get('date_from') ?? '');
    setDateTo(p.get('date_to') ?? '');
    const sortKey = SORT_KEY[p.get('sort') ?? ''];
    const dir = p.get('dir');
    if (sortKey && (dir === 'asc' || dir === 'desc')) setSort({ key: sortKey, dir });
    const requestedPage = Number(p.get('page'));
    if (Number.isInteger(requestedPage) && requestedPage >= 1 && requestedPage <= 100_000)
      setPage(requestedPage);
    const requestedPageSize = Number(p.get('page_size'));
    if ([25, 50, 100].includes(requestedPageSize)) setPageSize(requestedPageSize);
    skipPageReset.current = true;
    setReady(true);
  }, []);
  useEffect(() => {
    if (!ready) return;
    const p = new URLSearchParams();
    if (debouncedQ) p.set('q', debouncedQ);
    if (status) p.set('status', status);
    if (priority) p.set('priority', priority);
    if (assignee) p.set('assignee', assignee);
    if (store.trim()) p.set('store', store.trim());
    if (dateFrom) p.set('date_from', dateFrom);
    if (dateTo) p.set('date_to', dateTo);
    if (sort) {
      p.set('sort', SORT_PARAM[sort.key]);
      p.set('dir', sort.dir);
    }
    if (page > 1) p.set('page', String(page));
    if (pageSize !== 50) p.set('page_size', String(pageSize));
    const s = p.toString();
    history.replaceState(null, '', s ? `?${s}` : window.location.pathname);
  }, [
    ready,
    debouncedQ,
    status,
    priority,
    assignee,
    store,
    dateFrom,
    dateTo,
    sort,
    page,
    pageSize,
  ]);
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 300);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    if (!ready) return;
    if (skipPageReset.current) {
      skipPageReset.current = false;
      return;
    }
    setPage(1);
  }, [ready, debouncedQ, status, priority, assignee, store, dateFrom, dateTo, sort, pageSize]);

  useEffect(() => {
    let localViews: SavedCaseView[] = [];
    try {
      localViews = JSON.parse(localStorage.getItem('nimbus_cases_views') || '[]');
    } catch {
      /* ignore */
    }
    api
      .get<{ views: SavedCaseView[] }>('/api/me/saved-views/cases')
      .then(async ({ data }) => {
        if (data.views.length === 0 && localViews.length > 0) {
          setSavedViews(localViews);
          await api.put('/api/me/saved-views/cases', { views: localViews });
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

  const persistSavedViews = (next: SavedCaseView[]) => {
    setSavedViews(next);
    try {
      localStorage.setItem('nimbus_cases_views', JSON.stringify(next));
    } catch {
      /* ignore */
    }
    savedViewSaveQueue.current = savedViewSaveQueue.current
      .catch(() => undefined)
      .then(() => api.put('/api/me/saved-views/cases', { views: next }))
      .then(() => setSavedViewsError(false))
      .catch(() => setSavedViewsError(true));
  };

  const applySavedView = (view: SavedCaseView) => {
    const nextQ = view.params.q ?? '';
    const nextStatus = view.params.status ?? '';
    const nextPriority = view.params.priority ?? '';
    const nextAssignee = view.params.assignee ?? '';
    const nextStore = view.params.store ?? '';
    const nextDateFrom = view.params.date_from ?? '';
    const nextDateTo = view.params.date_to ?? '';
    const sortKey = SORT_KEY[view.params.sort ?? 'exposure'];
    const nextSort = sortKey ? { key: sortKey, dir: view.params.dir ?? 'desc' } : null;
    const nextPageSize = [25, 50, 100].includes(Number(view.params.page_size))
      ? Number(view.params.page_size)
      : 50;
    skipPageReset.current =
      debouncedQ !== nextQ ||
      status !== nextStatus ||
      priority !== nextPriority ||
      assignee !== nextAssignee ||
      store !== nextStore ||
      dateFrom !== nextDateFrom ||
      dateTo !== nextDateTo ||
      sort?.key !== nextSort?.key ||
      sort?.dir !== nextSort?.dir ||
      pageSize !== nextPageSize;
    setQ(nextQ);
    setDebouncedQ(nextQ);
    setStatus(nextStatus);
    setPriority(nextPriority);
    setAssignee(nextAssignee);
    setStore(nextStore);
    setDateFrom(nextDateFrom);
    setDateTo(nextDateTo);
    setSort(nextSort as SortState | null);
    setPageSize(nextPageSize);
    setPage(Number(view.params.page) || 1);
  };

  const { ask: askViewName, dialog: viewNameDialog } = useNameDialog();
  const saveCurrentView = async () => {
    const name = await askViewName(
      'Name this Cases view',
      savedViews.map((view) => view.name)
    );
    if (!name) return;
    const params: SavedCaseView['params'] = {
      sort: sort ? SORT_PARAM[sort.key] : 'exposure',
      dir: sort?.dir ?? 'desc',
      page: String(page),
      page_size: String(pageSize),
    };
    if (debouncedQ) params.q = debouncedQ;
    if (status) params.status = status;
    if (priority) params.priority = priority;
    if (assignee) params.assignee = assignee;
    if (store.trim()) params.store = store.trim();
    if (dateFrom) params.date_from = dateFrom;
    if (dateTo) params.date_to = dateTo;
    persistSavedViews([
      ...savedViews.filter((view) => view.name.toLocaleLowerCase() !== name.toLocaleLowerCase()),
      { name, params },
    ]);
  };

  const load = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current;
    setLoading(true);
    setError(null);
    setLoadFailed(false);
    setRows([]);
    setTotal(0);
    setPages(1);
    setStatuses([]);
    // All cases, including snoozed and closed. Counts and rows come from the same server query as the Action Center.
    const base = new URLSearchParams({ snoozed: 'all', stage: '' });
    if (debouncedQ) base.set('q', debouncedQ);
    if (status) base.set('status', status);
    if (priority) base.set('priority', priority);
    if (assignee) base.set('assignee', assignee);
    if (store.trim()) base.set('store', store.trim());
    if (dateFrom) base.set('date_from', dateFrom);
    if (dateTo) base.set('date_to', dateTo);
    const list = new URLSearchParams(base);
    list.set('page', String(page));
    list.set('page_size', String(pageSize));
    list.set('sort', sort ? SORT_PARAM[sort.key] : 'exposure');
    list.set('dir', sort ? sort.dir : 'desc');
    try {
      const [c, f] = await Promise.all([
        api.get(`/api/action-center/cases?${list}`),
        api.get(`/api/action-center/facets?snoozed=all&stage=`),
      ]);
      if (mine !== seq.current) return;
      setRows((c.data.items as ACRow[]).map(toCase));
      setTotal(c.data.total);
      setPages(c.data.pages);
      setStatuses(f.data.status);
      setError(null);
      setLoadFailed(false);
    } catch (e) {
      if (mine === seq.current) setLoadFailed(true);
      if (mine === seq.current)
        setError(
          (e as { response?: { status?: number } })?.response?.status === 403
            ? 'Your role cannot view cases.'
            : 'Could not load cases.'
        );
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [
    ready,
    debouncedQ,
    status,
    priority,
    assignee,
    store,
    dateFrom,
    dateTo,
    sort,
    page,
    pageSize,
  ]);
  useEffect(() => {
    load();
  }, [load]);
  useDataChanged(() => {
    load();
  });

  const onSort = (k: SortKey) =>
    setSort((s) =>
      s?.key === k ? (s.dir === 'asc' ? { key: k, dir: 'desc' } : null) : { key: k, dir: 'asc' }
    );
  const filtered = !!(
    debouncedQ ||
    status ||
    priority ||
    assignee ||
    store.trim() ||
    dateFrom ||
    dateTo
  );
  const allCount = statuses.reduce((a, s) => a + s.count, 0);
  const closedCount = statuses.find((s) => s.value === 'Closed')?.count ?? 0;
  const decisionCount = statuses
    .filter((s) => ['In Review', 'Pending Validation'].includes(s.value))
    .reduce((count, item) => count + item.count, 0);
  const noData = !loading && !error && !filtered && total === 0;

  const savedViewsMenu = (
    <SavedViews
      views={savedViews}
      onApply={(index) => applySavedView(savedViews[index])}
      onDelete={(index) => persistSavedViews(savedViews.filter((_, row) => row !== index))}
      onSave={saveCurrentView}
      syncError={savedViewsError}
    />
  );
  return (
    <div className="page-container">
      {viewNameDialog}
      <PageHeader title="Cases" />
      <p>
        <Link href="/demo-scenarios">Explore synthetic demo scenarios</Link>
      </p>
      {ready && !loading && !error && allCount > 0 && (
        <div className="case-queue-summary" aria-label="Case workload summary">
          <div>
            <b>{formatNumber(allCount)}</b>
            <span>all cases</span>
          </div>
          <div>
            <b>{formatNumber(allCount - closedCount)}</b>
            <span>not closed</span>
          </div>
          <div>
            <b>{formatNumber(decisionCount)}</b>
            <span>decision or validation</span>
          </div>
          <div>
            <b>{formatNumber(closedCount)}</b>
            <span>closed</span>
          </div>
        </div>
      )}
      {exportError && (
        <Alert tone="error" onDismiss={() => setExportError(null)}>
          {exportError}
        </Alert>
      )}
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
      {!noData && ready && (!loading || filtered || total > 0) && (
        <Toolbar
          count={`${formatNumber(total)} ${filtered ? 'matching' : 'total'}`}
          aside={savedViewsMenu}
          onClear={() => {
            setQ('');
            setDebouncedQ('');
            setStatus('');
            setPriority('');
            setAssignee('');
            setStore('');
            setDateFrom('');
            setDateTo('');
          }}
          canClear={filtered}
        >
          <FilterField label="Search">
            <input
              className="grow"
              type="search"
              placeholder="Search case, type or store"
              aria-label="Search cases"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </FilterField>
          <FilterField label="Status">
            <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses ({formatNumber(allCount)})</option>
              {statuses.map((s) => (
                <option key={s.value} value={s.value}>
                  {statusLabel(humanizeKey(s.value))} ({formatNumber(s.count)})
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Owner">
            <select
              aria-label="Owner"
              value={assignee}
              onChange={(event) => setAssignee(event.target.value)}
            >
              <option value="">All owners</option>
              <option value="me">Assigned to me</option>
              <option value="unassigned">Unassigned</option>
            </select>
          </FilterField>
          <FilterField label="Stores">
            <input
              aria-label="Store IDs"
              placeholder="All or comma-separated IDs"
              value={store}
              onChange={(event) => setStore(event.target.value)}
            />
          </FilterField>
          <FilterField label="Business date">
            <div className="case-date-range">
              <input
                aria-label="Business date from"
                type="date"
                value={dateFrom}
                onChange={(event) => setDateFrom(event.target.value)}
              />
              <input
                aria-label="Business date to"
                type="date"
                value={dateTo}
                onChange={(event) => setDateTo(event.target.value)}
              />
            </div>
          </FilterField>
        </Toolbar>
      )}
      {loading ? (
        <SkeletonRows rows={8} label="Loading cases" />
      ) : noData ? (
        <EmptyState title="No cases yet">
          <p>Cases appear here when an audit check finds an issue.</p>
          <p>
            <Link href="/store-days" className="btn-secondary">
              Review Store Days
            </Link>
          </p>
        </EmptyState>
      ) : (
        <CaseTable
          cases={rows}
          failed={loadFailed}
          sort={sort ?? undefined}
          onSort={onSort}
          toolbar={
            <Segmented
              options={[
                { value: '', label: 'All priorities' },
                { value: 'Critical', label: 'Critical' },
                { value: 'High', label: 'High' },
                { value: 'Normal', label: 'Normal' },
              ]}
              value={priority}
              onChange={setPriority}
            />
          }
          footer={
            total > 0 && (
              <Pager
                page={page}
                pages={pages}
                total={total}
                pageSize={pageSize}
                onPage={setPage}
                onPageSize={setPageSize}
              />
            )
          }
        />
      )}
    </div>
  );
}
