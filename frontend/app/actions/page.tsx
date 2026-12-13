'use client';

import {
  codeLabel,
  humanizeKey,
  investigationStatusLabel,
  plural,
  statusLabel,
} from '@/lib/humanize';
import { formatNumber } from '@/lib/preferences';
import { downloadBlob } from '@/lib/csv';
import { apiError } from '@/lib/storeDays';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, ACRow, BatchStatus, caseMoney, compact, CurrencyAmount } from '@/lib/api';
import { useRouter } from 'next/navigation';
import { useDataChanged } from '@/lib/sync';
import { useMe } from '@/components/MeProvider';
import { actionCenterActionsForRole } from '@/lib/actionCenter';
import {
  Alert,
  Badge,
  Button,
  Field,
  FilterField,
  SavedViews,
  Toolbar,
  useNameDialog,
} from '@/components/ui';

interface F {
  q: string;
  stage: string;
  case_type: string;
  store: string;
  priority: string;
  assignee: string;
  sla: string;
  min_amount: string;
  date_from: string;
  date_to: string;
  snoozed: string;
}
const EMPTY: F = {
  q: '',
  stage: 'open',
  case_type: '',
  store: '',
  priority: '',
  assignee: '',
  sla: '',
  min_amount: '',
  date_from: '',
  date_to: '',
  snoozed: '',
};
type Facets = Record<
  'status' | 'priority' | 'case_type' | 'store',
  { value: string; count: number }[]
>;
interface Summary {
  needs_decision: number;
  sla_breached: number;
  at_risk: number;
  unassigned: number;
  mine: number;
  snoozed: number;
  open_total: number;
  open_exposure: string | null;
  amounts_by_currency?: CurrencyAmount[];
  currency: string | null;
  stale_amount_cases: number;
  stores_affected: number;
  closed: number;
  straight_through_rate: number | null;
  by_day: { date: string; count: number }[];
}
interface Group {
  key: string;
  count: number;
  amount: string | null;
  exposure: string | null;
  currency: string | null;
  stale_amount_cases: number;
  breached: number;
  oldest_hours: number;
}
interface ActionSort {
  sort: string;
  dir: 'asc' | 'desc';
}
interface SavedActionView {
  name: string;
  f: F;
  sort: ActionSort;
  groupBy?: string;
  pageSize?: 20 | 50 | 100;
}

const PRESETS: { name: string; f: Partial<F>; sort?: string; dir?: string }[] = [
  { name: 'Needs decision', f: { stage: 'decision' }, sort: 'exposure', dir: 'desc' },
  { name: 'SLA breached', f: { sla: 'breached' }, sort: 'sla', dir: 'asc' },
  { name: 'Unassigned', f: { assignee: 'unassigned' }, sort: 'exposure', dir: 'desc' },
  { name: 'My queue', f: { assignee: 'me' }, sort: 'sla', dir: 'asc' },
  {
    name: 'High exposure',
    f: { min_amount: '1000', stage: 'decision' },
    sort: 'exposure',
    dir: 'desc',
  },
  { name: 'Snoozed', f: { snoozed: 'only' }, sort: 'sla', dir: 'asc' },
];
const GROUPS = [
  ['', 'None'],
  ['case_type', 'Type'],
  ['store', 'Store'],
  ['day', 'Day'],
  ['priority', 'Priority'],
  ['assignee', 'Owner'],
];
const currencyAmount = (amount: string | number, currency: string | null | undefined) => (
  <>
    {currency ? caseMoney(amount, currency) : formatNumber(Number(amount))}
    <small className="ac-currency-code">{currency || 'Currency unknown'}</small>
  </>
);
const SORTS = new Set([
  'sla',
  'exposure',
  'amount',
  'age',
  'store',
  'type',
  'date',
  'case_number',
  'status',
  'priority',
  'evidence',
]);
const GROUP_KEYS = new Set(GROUPS.map(([key]) => key));
const PAGE_SIZES = new Set([20, 50, 100]);
const BULK_RESULT_LABELS: Record<string, { title: string; verb: string }> = {
  assign: { title: 'Assignment', verb: 'assigned' },
  investigate: { title: 'Investigation', verb: 'investigated' },
  approve: { title: 'Recommendation approval', verb: 'approved' },
  advance: { title: 'Workflow advance', verb: 'advanced' },
  snooze: { title: 'Snooze', verb: 'snoozed' },
  unassign: { title: 'Unassignment', verb: 'unassigned' },
  unsnooze: { title: 'Unsnooze', verb: 'unsnoozed' },
  priority: { title: 'Priority update', verb: 'updated' },
};
const FILTER_FOR_GROUP: Record<string, keyof F> = {
  case_type: 'case_type',
  store: 'store',
  priority: 'priority',
  assignee: 'assignee',
  day: 'date_from',
};
const ACTIONS: { id: string; label: string; params?: object; danger?: boolean }[] = [
  { id: 'assign', label: 'Assign to me', params: { assignee: 'me' } },
  { id: 'investigate', label: 'Investigate' },
  { id: 'approve', label: 'Approve' },
  { id: 'advance', label: 'Advance' },
  { id: 'snooze', label: 'Snooze 24h', params: { hours: 24 } },
  { id: 'unsnooze', label: 'Unsnooze' },
  { id: 'unassign', label: 'Unassign' },
];

const qs = (f: F, extra: Record<string, string | number> = {}) => {
  const p = new URLSearchParams();
  Object.entries({ ...f, ...extra }).forEach(([k, v]) => {
    if (v !== '' && v !== undefined) p.set(k, String(v));
  });
  return p.toString();
};
const slaText = (r: ACRow) => {
  if (r.sla_state === 'none' || !r.sla_due_at) return '-';
  const h = Math.round((new Date(r.sla_due_at).getTime() - Date.now()) / 3600000);
  return h < 0 ? `${-h}h over` : `${h}h left`;
};

export default function ActionCenter() {
  const { me } = useMe();
  const [f, setF] = useState<F>(EMPTY);
  const skipReset = useRef(1); // effect runs to ignore: the mount, plus one more if a saved view is restored
  const [restored, setRestored] = useState(false);
  useEffect(() => {
    // A shared URL is authoritative. Otherwise restore the last view so Back from a case
    // lands in the same queue.
    const params = new URLSearchParams(window.location.search);
    const urlKeys = new Set([
      ...Object.keys(EMPTY),
      'sort',
      'dir',
      'group_by',
      'page',
      'page_size',
    ]);
    const hasUrlView = [...params.keys()].some((key) => urlKeys.has(key));
    if (hasUrlView) {
      const next = { ...EMPTY };
      (Object.keys(EMPTY) as (keyof F)[]).forEach((key) => {
        const value = params.get(key);
        if (value !== null) next[key] = value;
      });
      setF(next);
      const sortKey = params.get('sort');
      const direction = params.get('dir');
      if (sortKey && SORTS.has(sortKey))
        setSort({ sort: sortKey, dir: direction === 'desc' ? 'desc' : 'asc' });
      const group = params.get('group_by');
      if (group && GROUP_KEYS.has(group)) setGroupBy(group);
      const requestedSize = Number(params.get('page_size'));
      if (PAGE_SIZES.has(requestedSize)) setPageSize(requestedSize);
      const requestedPage = Number(params.get('page'));
      if (Number.isInteger(requestedPage) && requestedPage > 0 && requestedPage <= 10_000)
        setPage(requestedPage);
    } else {
      try {
        const saved = JSON.parse(sessionStorage.getItem('nimbus_actions_view') || 'null');
        if (saved) {
          skipReset.current += 1;
          setF({ ...EMPTY, ...saved.f });
          if (saved.sort) setSort(saved.sort);
          setGroupBy(saved.groupBy ?? '');
          setPageSize(saved.pageSize ?? 50);
          setPage(saved.page ?? 1);
        }
      } catch {
        /* ignore */
      }
    }
    setRestored(true);
  }, []);
  const [sort, setSort] = useState<ActionSort>({ sort: 'sla', dir: 'asc' });
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [groupBy, setGroupBy] = useState('');
  const [rows, setRows] = useState<ACRow[]>([]);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [groups, setGroups] = useState<Group[]>([]);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [batch, setBatch] = useState<BatchStatus | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [allMatching, setAllMatching] = useState(false);
  const [cursor, setCursor] = useState(0);
  const router = useRouter();
  const openCase = (id: string) => router.push(`/cases/${id}`);
  const [confirm, setConfirm] = useState<{
    id: string;
    label: string;
    params?: object;
    ids?: string[];
    selectAll?: Record<string, unknown>;
    excludeIds?: string[];
  } | null>(null);
  const confirmDialogRef = useRef<HTMLDivElement>(null);
  const [teamQuery, setTeamQuery] = useState('');
  const [teamAssignee, setTeamAssignee] = useState('me');
  const [teamAssignees, setTeamAssignees] = useState<
    { user_identifier: string; display_name: string }[]
  >([]);
  const [teamAssigneeTotal, setTeamAssigneeTotal] = useState(0);
  const [teamAssigneeError, setTeamAssigneeError] = useState('');
  const [teamAssigneeLoading, setTeamAssigneeLoading] = useState(false);
  const [proposed, setProposed] = useState<
    {
      case_id: string;
      case_number: string;
      case_type: string;
      amount: string;
      exposure: string | null;
      currency: string | null;
      disposition: string;
      confidence: string;
      finding: string;
      evidence_ids: string[];
    }[]
  >([]);
  const [proposedCount, setProposedCount] = useState(0);
  const [proposedTruncated, setProposedTruncated] = useState(false);
  const [proposedError, setProposedError] = useState<string | null>(null);
  const [proposedLoading, setProposedLoading] = useState(false);
  const proposalSeq = useRef(0);
  const [result, setResult] = useState<any>(null);
  const [continuation, setContinuation] = useState<{
    id: string;
    label: string;
    params: object;
    selectAll: Record<string, unknown>;
    excludeIds: string[];
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [bulkRunning, setBulkRunning] = useState(false);
  const [loading, setLoading] = useState(false);
  const [views, setViews] = useState<SavedActionView[]>([]);
  const [viewsError, setViewsError] = useState(false);
  const viewSaveQueue = useRef<Promise<unknown>>(Promise.resolve());
  const seq = useRef(0);

  const loadAgentProposals = useCallback(async () => {
    const mine = ++proposalSeq.current;
    if (!['finance', 'admin'].includes(me?.role ?? '')) {
      setProposed([]);
      setProposedCount(0);
      setProposedTruncated(false);
      setProposedError(null);
      return;
    }
    setProposedLoading(true);
    setProposedError(null);
    try {
      const { data } = await api.get('/api/agent/eligible');
      if (mine !== proposalSeq.current) return;
      setProposed(data.cases ?? []);
      setProposedCount(data.count ?? data.cases?.length ?? 0);
      setProposedTruncated(Boolean(data.truncated));
    } catch (error) {
      if (mine !== proposalSeq.current) return;
      setProposed([]);
      setProposedCount(0);
      setProposedTruncated(false);
      const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail;
      setProposedError(
        typeof detail === 'string' && /Sales Audit configuration is unavailable/i.test(detail)
          ? 'Agent approval proposals are unavailable because Sales Audit configuration could not be verified.'
          : 'Could not load agent approval proposals. No approval list is available.'
      );
    } finally {
      if (mine === proposalSeq.current) setProposedLoading(false);
    }
  }, [me?.role]);

  useEffect(() => {
    if (me?.role !== 'analyst' || confirm?.id !== 'assign') return;
    let active = true;
    setTeamAssignees([]);
    setTeamAssigneeTotal(0);
    setTeamAssigneeError('');
    setTeamAssigneeLoading(true);
    const timer = window.setTimeout(() => {
      api
        .get('/api/action-center/assignees', { params: { q: teamQuery || undefined } })
        .then(({ data }) => {
          if (!active) return;
          setTeamAssignees(data.items);
          setTeamAssigneeTotal(data.total);
          setTeamAssigneeError('');
        })
        .catch(() => {
          if (active) setTeamAssigneeError('Could not load verified Sales Auditors.');
        })
        .finally(() => {
          if (active) setTeamAssigneeLoading(false);
        });
    }, 180);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [me?.role, confirm?.id, teamQuery]);

  useEffect(() => {
    let active = true;
    let localViews: SavedActionView[] = [];
    try {
      localViews = JSON.parse(localStorage.getItem('nimbus_views') || '[]');
    } catch {
      /* ignore */
    }
    api
      .get<{ views: SavedActionView[] }>('/api/me/saved-views/action_center')
      .then(async ({ data }) => {
        if (!active) return;
        if (data.views.length === 0 && localViews.length > 0) {
          setViews(localViews);
          await api.put('/api/me/saved-views/action_center', { views: localViews });
        } else {
          setViews(data.views);
        }
        if (active) setViewsError(false);
      })
      .catch(() => {
        if (!active) return;
        setViews(localViews);
        setViewsError(true);
      });
    return () => {
      active = false;
    };
  }, []);
  const persistViews = (v: SavedActionView[]) => {
    setViews(v);
    try {
      localStorage.setItem('nimbus_views', JSON.stringify(v));
    } catch {
      /* ignore */
    }
    viewSaveQueue.current = viewSaveQueue.current
      .catch(() => undefined)
      .then(() => api.put('/api/me/saved-views/action_center', { views: v }))
      .then(() => setViewsError(false))
      .catch(() => setViewsError(true));
  };

  const load = useCallback(async () => {
    const mine = ++seq.current;
    setLoading(true);
    setRows([]);
    setGroups([]);
    setTotal(0);
    setPages(1);
    setError(null);
    try {
      const calls: Promise<any>[] = [
        api.get(`/api/action-center/facets?${qs(f)}`),
        api.get('/api/action-center/summary'),
        api.get('/api/batch/status'),
      ];
      if (groupBy) calls.push(api.get(`/api/action-center/groups?${qs(f, { by: groupBy })}`));
      else
        calls.push(
          api.get(`/api/action-center/cases?${qs(f, { ...sort, page, page_size: pageSize })}`)
        );
      const [fc, sm, bs, main] = await Promise.all(calls);
      if (mine !== seq.current) return;
      setFacets(fc.data);
      setSummary(sm.data);
      setBatch(bs.data);
      if (groupBy) setGroups(main.data);
      else {
        setRows(main.data.items);
        setTotal(main.data.total);
        setPages(main.data.pages);
      }
      setError(null);
    } catch (e: any) {
      if (mine === seq.current)
        setError(
          e?.response?.status === 401
            ? 'Please sign in to use the Action Center.'
            : e?.response?.status === 403
              ? 'Your role cannot view the Action Center.'
              : 'Could not load data.'
        );
    }
    if (mine === seq.current) setLoading(false);
  }, [f, sort, page, pageSize, groupBy]);

  useEffect(() => {
    void loadAgentProposals();
  }, [loadAgentProposals]);

  useEffect(() => {
    load();
  }, [load]);
  useDataChanged(() => {
    load();
  });
  useEffect(() => {
    const tick = () => {
      if (!document.hidden) load();
    };
    const t = setInterval(tick, 30000);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(t);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [load]);
  useEffect(() => {
    if (skipReset.current > 0) {
      skipReset.current -= 1;
      return;
    }
    setPage(1);
    setSelected(new Set());
    setAllMatching(false);
    setCursor(0);
  }, [f, groupBy, pageSize]);
  useEffect(() => {
    if (!restored) return;
    try {
      sessionStorage.setItem(
        'nimbus_actions_view',
        JSON.stringify({ f, sort, groupBy, pageSize, page })
      );
    } catch {
      /* ignore */
    }
  }, [restored, f, sort, groupBy, pageSize, page]);
  useEffect(() => {
    if (!restored) return;
    const params = new URLSearchParams(qs(f));
    params.set('sort', sort.sort);
    params.set('dir', sort.dir);
    if (groupBy) params.set('group_by', groupBy);
    if (pageSize !== 50) params.set('page_size', String(pageSize));
    if (page > 1) params.set('page', String(page));
    const query = params.toString();
    history.replaceState(
      null,
      '',
      query ? `${window.location.pathname}?${query}` : window.location.pathname
    );
  }, [restored, f, sort, groupBy, pageSize, page]);

  const set = (patch: Partial<F>) => setF((x) => ({ ...x, ...patch }));
  const applyPreset = (p: (typeof PRESETS)[number]) => {
    setF({ ...EMPTY, ...p.f });
    setSort({ sort: p.sort ?? 'sla', dir: p.dir === 'desc' ? 'desc' : 'asc' });
    setGroupBy('');
  };
  const advCount = (
    ['case_type', 'store', 'priority', 'sla', 'min_amount', 'date_from', 'date_to'] as (keyof F)[]
  ).filter((k) => f[k] !== '').length;
  const chips = (Object.keys(f) as (keyof F)[]).filter((k) => f[k] !== EMPTY[k]);
  const filterLabel = (key: keyof F) => (key === 'assignee' ? 'Owner' : humanizeKey(key));
  const toggleSort = (key: string) =>
    setSort((s) =>
      s.sort === key
        ? { sort: key, dir: s.dir === 'asc' ? 'desc' : 'asc' }
        : { sort: key, dir: key === 'sla' || key === 'store' || key === 'type' ? 'asc' : 'desc' }
    );

  const pageIds = rows.map((r) => r.id);
  const allOnPage = pageIds.length > 0 && pageIds.every((i) => selected.has(i));
  const someOnPage = pageIds.some((i) => selected.has(i));
  const count = allMatching ? total : selected.size;
  const selectedExposure = useMemo(() => {
    const chosen = rows.filter((r) => selected.has(r.id));
    const currencies = new Set(chosen.map((r) => r.currency));
    return currencies.size === 1 &&
      chosen[0]?.currency &&
      !chosen.some((r) => r.amount_needs_review)
      ? { value: chosen.reduce((s, r) => s + Number(r.exposure), 0), currency: chosen[0].currency }
      : null;
  }, [rows, selected]);

  useEffect(() => {
    if (!confirm) return;
    const dialog = confirmDialogRef.current;
    if (!dialog) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])'
        )
      ).filter((element) => !element.hidden && element.getAttribute('aria-hidden') !== 'true');
    (
      dialog.querySelector<HTMLElement>('[data-initial-focus]:not(:disabled)') ?? focusable()[0]
    )?.focus();

    const keepFocusInside = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const controls = focusable();
      if (controls.length === 0) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const first = controls[0];
      const last = controls[controls.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === first || active === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !dialog.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };
    dialog.addEventListener('keydown', keepFocusInside);
    return () => {
      dialog.removeEventListener('keydown', keepFocusInside);
      previousFocus?.focus();
    };
  }, [confirm]);

  const runBulk = async () => {
    if (!confirm || bulkRunning) return;
    setBulkRunning(true);
    try {
      const params: Record<string, unknown> = { ...(confirm.params ?? {}) };
      if (confirm.id === 'assign' && me?.role === 'analyst') {
        params.assignee = teamAssignee;
      }
      const body: any = { action: confirm.id, params };
      const selectAll =
        confirm.selectAll ??
        (allMatching ? Object.fromEntries(Object.entries(f).filter(([, v]) => v !== '')) : null);
      if (selectAll) body.select_all = selectAll;
      else body.ids = confirm.ids ?? [...selected];
      if (confirm.excludeIds?.length) body.exclude_ids = confirm.excludeIds;
      const { data } = await api.post('/api/action-center/bulk', body);
      setResult(data);
      const processedIds = Array.isArray(data.batch_ids) ? data.batch_ids : [];
      const excludedIds = [...(confirm.excludeIds ?? []), ...processedIds];
      setContinuation(
        data.truncated && selectAll && processedIds.length && excludedIds.length <= 10_000
          ? {
              id: confirm.id,
              label: confirm.label,
              params,
              selectAll,
              excludeIds: excludedIds,
            }
          : null
      );
      if (!confirm.ids) {
        setSelected(new Set());
        setAllMatching(false);
      }
    } catch (e: unknown) {
      setResult({ error: apiError(e, 'Bulk action failed') });
    } finally {
      setBulkRunning(false);
    }
    setConfirm(null);
    load();
    if (confirm.id === 'approve') void loadAgentProposals();
  };

  const download = async () => {
    if (exporting) return;
    setExporting(true);
    setExportError(null);
    try {
      const { data } = await api.get(
        `/api/action-center/export.csv?${qs(f, { sort: sort.sort, dir: sort.dir })}`,
        { responseType: 'blob' }
      );
      downloadBlob('action-center.csv', data);
    } catch (error) {
      const status = (error as { response?: { status?: number } })?.response?.status;
      setExportError(
        status === 413
          ? 'The export exceeds the case limit. Narrow the filters and try again.'
          : 'Could not download the Action Center CSV. Try again.'
      );
    } finally {
      setExporting(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === 'Escape' && confirm) {
        setConfirm(null);
        return;
      }
      if (
        ['INPUT', 'SELECT', 'TEXTAREA'].includes(t.tagName) ||
        t.closest('button, a, [role="button"]') ||
        confirm ||
        groupBy
      )
        return;
      if (e.key === 'j') setCursor((c) => Math.min(c + 1, rows.length - 1));
      else if (e.key === 'k') setCursor((c) => Math.max(c - 1, 0));
      else if (e.key === 'x' && rows[cursor])
        setSelected((s) => {
          const n = new Set(s);
          n.has(rows[cursor].id) ? n.delete(rows[cursor].id) : n.add(rows[cursor].id);
          return n;
        });
      else if (e.key === 'Enter' && rows[cursor]) openCase(rows[cursor].id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rows, cursor, confirm, groupBy]);

  const tile = (
    label: string,
    value: string | number,
    hint: string,
    onClick?: () => void,
    tone?: string
  ) => (
    <button className={`ac-tile ${tone ?? ''}`} onClick={onClick} disabled={!onClick}>
      <small>{label}</small>
      <b>{value}</b>
      {hint && <em>{hint}</em>}
    </button>
  );
  const sortHead = (label: string, key: string) => (
    <th aria-sort={sort.sort === key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
      <button className="ac-th" onClick={() => toggleSort(key)}>
        {label}
        {sort.sort === key ? (sort.dir === 'asc' ? ' ↑' : ' ↓') : ''}
      </button>
    </th>
  );

  const { ask: askViewName, dialog: viewNameDialog } = useNameDialog();
  const batchRecoveryAction =
    me?.role === 'finance' ? (
      <Link href="/diagnostics/health">Open System Health</Link>
    ) : ['admin', 'it'].includes(me?.role ?? '') ? (
      <Link href="/imports">Open Imports</Link>
    ) : undefined;
  const batchRecoveryHint =
    me?.role === 'analyst' ? ' Ask Finance or IT to review this batch.' : '';
  return (
    <div className="ac">
      {viewNameDialog}
      <div className="ac-main">
        <div className="cc-top">
          <div>
            <h1>Action Center</h1>
            <span className="cc-live">
              {loading
                ? 'Updating…'
                : `${compact(total || 0)} matching ${total === 1 ? 'case' : 'cases'}`}
              {!loading &&
                proposedCount > 0 &&
                ` · ${formatNumber(proposedCount)} agent proposal${proposedCount === 1 ? '' : 's'}`}{' '}
              {batch?.data_as_of && `· data as of ${batch.data_as_of}`}
            </span>
          </div>
          <div className="cc-controls">
            <Link href="/actions/learning">Learned rules</Link>
            <Button size="sm" onClick={load}>
              Refresh
            </Button>
            <Button size="sm" onClick={download} disabled={exporting}>
              {exporting ? 'Exporting…' : 'Export CSV'}
            </Button>
          </div>
        </div>

        {batch && batch.freshness !== 'fresh' && !batch.last_failed && (
          <Alert tone="warning" action={batchRecoveryAction}>
            {batch.freshness === 'never'
              ? 'Daily transaction batch has not run.'
              : 'Batch data may be out of date.'}
            {batchRecoveryHint}
          </Alert>
        )}
        {batch?.last_failed && (
          <Alert tone="error" action={batchRecoveryAction}>
            The latest batch failed. Case data may be out of date.{batchRecoveryHint}
          </Alert>
        )}
        {error && (
          <Alert
            tone="error"
            action={
              <Button size="sm" variant="secondary" onClick={() => void load()}>
                Retry
              </Button>
            }
          >
            {error}
          </Alert>
        )}
        {exportError && (
          <Alert tone="error" onDismiss={() => setExportError(null)}>
            {exportError}
          </Alert>
        )}

        {summary && (
          <div className="ac-tiles">
            {tile('Needs decision', compact(summary.needs_decision), '', () =>
              applyPreset(PRESETS[0])
            )}
            {tile(
              'SLA breached',
              compact(summary.sla_breached),
              `${compact(summary.at_risk)} at risk`,
              () => applyPreset(PRESETS[1]),
              summary.sla_breached ? 'bad' : ''
            )}
            {tile('Unassigned', compact(summary.unassigned), '', () => applyPreset(PRESETS[2]))}
            {tile('My queue', compact(summary.mine), '', () => applyPreset(PRESETS[3]))}
          </div>
        )}

        <div className="quick-views">
          <span className="quick-views-label">Quick views</span>
          {PRESETS.filter((p) => p.name === 'High exposure' || p.name === 'Snoozed').map((p) => (
            <button key={p.name} className="quick-view" onClick={() => applyPreset(p)}>
              {p.name}
            </button>
          ))}
          <SavedViews
            views={views}
            onApply={(i) => {
              const v = views[i];
              setF(v.f);
              setSort(v.sort);
              setGroupBy(v.groupBy ?? '');
              setPageSize(v.pageSize ?? 50);
              setPage(1);
            }}
            onDelete={(i) => persistViews(views.filter((_, j) => j !== i))}
            onSave={async () => {
              const name = await askViewName(
                'Name this Action Center view',
                views.map((view) => view.name)
              );
              if (name) {
                persistViews([
                  ...views.filter(
                    (view) => view.name.toLocaleLowerCase() !== name.toLocaleLowerCase()
                  ),
                  { name, f, sort, groupBy, pageSize: pageSize as 20 | 50 | 100 },
                ]);
              }
            }}
            syncError={viewsError}
          />
        </div>

        <Toolbar
          more={
            <>
              <FilterField label="Type">
                <select value={f.case_type} onChange={(e) => set({ case_type: e.target.value })}>
                  <option value="">Any type</option>
                  {facets?.case_type.map((x) => (
                    <option key={x.value} value={x.value}>
                      {codeLabel(x.value)} ({compact(x.count)})
                    </option>
                  ))}
                </select>
              </FilterField>
              <FilterField label="Store">
                <select value={f.store} onChange={(e) => set({ store: e.target.value })}>
                  <option value="">Any store</option>
                  {facets?.store.map((x) => (
                    <option key={x.value} value={x.value}>
                      {x.value} ({compact(x.count)})
                    </option>
                  ))}
                </select>
              </FilterField>
              <FilterField label="Priority">
                <select value={f.priority} onChange={(e) => set({ priority: e.target.value })}>
                  <option value="">Any priority</option>
                  {facets?.priority.map((x) => (
                    <option key={x.value} value={x.value}>
                      {x.value} ({compact(x.count)})
                    </option>
                  ))}
                </select>
              </FilterField>
              <FilterField label="SLA">
                <select value={f.sla} onChange={(e) => set({ sla: e.target.value })}>
                  <option value="">Any SLA</option>
                  <option value="breached">Breached</option>
                  <option value="at_risk">At risk (8h)</option>
                </select>
              </FilterField>
              <FilterField label="Minimum amount">
                <input
                  type="number"
                  min={0}
                  placeholder="0.00"
                  value={f.min_amount}
                  onChange={(e) => set({ min_amount: e.target.value })}
                />
              </FilterField>
              <FilterField label="From">
                <input
                  type="date"
                  value={f.date_from}
                  onChange={(e) => set({ date_from: e.target.value })}
                />
              </FilterField>
              <FilterField label="To">
                <input
                  type="date"
                  value={f.date_to}
                  onChange={(e) => set({ date_to: e.target.value })}
                />
              </FilterField>
            </>
          }
          moreActive={advCount}
          canClear={chips.length > 0}
          onClear={() => setF(EMPTY)}
          aside={
            <FilterField label="Group by">
              <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
                {GROUPS.map(([k, l]) => (
                  <option key={k} value={k}>
                    {k === '' ? 'No grouping' : l}
                  </option>
                ))}
              </select>
            </FilterField>
          }
        >
          <FilterField label="Search">
            <input
              type="search"
              placeholder="Case, store or type"
              value={f.q}
              onChange={(e) => set({ q: e.target.value })}
              aria-label="Search"
            />
          </FilterField>
          <FilterField label="Stage">
            <select
              value={f.stage}
              onChange={(e) => set({ stage: e.target.value })}
              aria-label="Stage"
            >
              <option value="">Any stage (incl. done)</option>
              <option value="open">Open work</option>
              <option value="decision">Needs decision</option>
              <option value="progress">In progress</option>
              <option value="done">Done</option>
            </select>
          </FilterField>
          <FilterField label="Owner">
            <select
              value={f.assignee}
              onChange={(e) => set({ assignee: e.target.value })}
              aria-label="Owner"
            >
              <option value="">Anyone</option>
              <option value="me">Me</option>
              <option value="unassigned">Unassigned</option>
            </select>
          </FilterField>
        </Toolbar>
        {chips.length > 0 && (
          <div className="ac-active">
            {chips.map((k) => (
              <button
                key={k}
                className="ac-chip"
                aria-label={`Remove filter ${filterLabel(k)}`}
                onClick={() => set({ [k]: EMPTY[k] })}
              >
                {filterLabel(k)}: {f[k]} ✕
              </button>
            ))}
          </div>
        )}

        {result && (
          <div
            className={`alert ac-result-alert ${result.error || result.skipped_count ? 'alert-warning' : ''}`}
            role={result.error ? 'alert' : 'status'}
            aria-label="Bulk action result"
          >
            {result.error ? (
              <div className="ac-result-copy">{result.error}</div>
            ) : (
              <div className="ac-result-copy">
                <p className="ac-result-summary">
                  <b>{BULK_RESULT_LABELS[result.action]?.title ?? humanizeKey(result.action)}</b>:{' '}
                  {result.ok} of {plural(result.requested, 'case')}{' '}
                  {BULK_RESULT_LABELS[result.action]?.verb ?? 'processed'}
                  {result.skipped_count ? `, ${result.skipped_count} skipped` : ''}.
                  {result.action === 'approve' && result.ok > 0 && (
                    <>
                      {' '}
                      Approved cases remain open until their action and required validation are
                      complete.
                    </>
                  )}
                </p>
                {result.truncated && (
                  <>
                    <p>
                      Only the first {result.requested} cases were included. Cases beyond that limit
                      were not processed (up to {result.limits?.agent_actions} for agent actions or{' '}
                      {result.limits?.bulk} for other actions).
                    </p>
                    {continuation ? (
                      <Button
                        size="sm"
                        onClick={() => {
                          setConfirm({
                            id: continuation.id,
                            label: `Continue ${humanizeKey(continuation.id)} on remaining cases`,
                            params: continuation.params,
                            selectAll: continuation.selectAll,
                            excludeIds: continuation.excludeIds,
                          });
                        }}
                      >
                        Continue with next batch
                      </Button>
                    ) : (
                      <p>
                        Narrow the filters before starting another batch. This run did not return
                        enough case IDs to continue safely, or the continuation limit was reached.
                      </p>
                    )}
                  </>
                )}
                {result.skipped?.length > 0 && (
                  <section aria-label="Skipped cases">
                    <b>Skipped cases</b>
                    <ul>
                      {result.skipped.map(
                        (
                          item: { case_id?: string; case_number: string; reason: string },
                          index: number
                        ) => (
                          <li key={`${item.case_number}-${index}`}>
                            {item.case_id ? (
                              <Link href={`/cases/${item.case_id}#records`}>
                                Open skipped case {item.case_number}
                              </Link>
                            ) : (
                              <b>{item.case_number}</b>
                            )}
                            : {item.reason}
                          </li>
                        )
                      )}
                    </ul>
                    {result.skipped_count > result.skipped.length && (
                      <p>
                        Showing {result.skipped.length} of {result.skipped_count} skipped cases.
                        Review the remaining cases in the Action Center.
                      </p>
                    )}
                  </section>
                )}
              </div>
            )}
            <button className="ac-link" onClick={() => setResult(null)}>
              Dismiss
            </button>
          </div>
        )}

        {proposedError && (
          <Alert
            tone="error"
            action={
              <Button
                size="sm"
                disabled={proposedLoading}
                onClick={() => void loadAgentProposals()}
              >
                {proposedLoading ? 'Retrying…' : 'Retry proposals'}
              </Button>
            }
          >
            {proposedError}{' '}
            {proposedError.includes('Sales Audit configuration') && (
              <Link href="/diagnostics/health">Review System Health</Link>
            )}
          </Alert>
        )}

        {proposed.length > 0 && (
          <div className="ac-bulk" style={{ position: 'static' }}>
            <b>
              {proposedCount} case{proposedCount === 1 ? '' : 's'} proposed by the agent
            </b>
            <span>· Finance approval is required before any action.</span>
            {proposedTruncated && (
              <p role="status">
                Showing {proposed.length} of {proposedCount} eligible cases. Approval applies only
                to the cases shown below.
              </p>
            )}
            <section aria-label="Agent-proposed cases">
              <div className="table-scroll">
                <table className="data-table ac-proposal-table" aria-label="Agent-proposed cases">
                  <colgroup>
                    <col style={{ width: '19%' }} />
                    <col style={{ width: '10%' }} />
                    <col style={{ width: '11%' }} />
                    <col style={{ width: '8%' }} />
                    <col style={{ width: '20%' }} />
                    <col style={{ width: '17%' }} />
                    <col style={{ width: '15%' }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th scope="col">Case</th>
                      <th scope="col">Case type</th>
                      <th scope="col">Recommendation</th>
                      <th scope="col">Confidence</th>
                      <th scope="col">Grounded finding</th>
                      <th scope="col">Cited records</th>
                      <th scope="col">Financial impact</th>
                    </tr>
                  </thead>
                  <tbody>
                    {proposed.map((c) => (
                      <tr key={c.case_id}>
                        <th scope="row">
                          <Link
                            href={`/cases/${encodeURIComponent(c.case_id)}#records`}
                            aria-label={`${c.case_number} · Open case evidence`}
                          >
                            {c.case_number}
                          </Link>
                        </th>
                        <td>{codeLabel(c.case_type)}</td>
                        <td>{humanizeKey(c.disposition)}</td>
                        <td>{c.confidence}</td>
                        <td>{c.finding}</td>
                        <td>
                          <span
                            className="ac-proposal-citation-count"
                            title={c.evidence_ids.join('\n')}
                            aria-label={`${plural(c.evidence_ids.length, 'cited record')}: ${c.evidence_ids.join(', ')}`}
                          >
                            {plural(c.evidence_ids.length, 'cited record')}
                          </span>
                        </td>
                        <td>
                          <dl className="ac-proposal-impact">
                            <div>
                              <dt>Exception amount</dt>
                              <dd>{currencyAmount(c.amount, c.currency)}</dd>
                            </div>
                            <div>
                              <dt>Exposure</dt>
                              <dd>
                                {c.exposure === null || c.exposure === undefined
                                  ? 'Unavailable'
                                  : currencyAmount(c.exposure, c.currency)}
                              </dd>
                            </div>
                          </dl>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <span className="ac-spacer" />
            <Button
              variant="primary"
              size="sm"

              onClick={() =>
                setConfirm({
                  id: 'approve',
                  label: 'Approve agent-proposed cases',
                  ids: proposed.map((c) => c.case_id),
                })
              }
            >
              Approve {proposed.length} shown
            </Button>
          </div>
        )}

        {count > 0 && (
          <div className="ac-bulk">
            <b>{compact(count)} selected</b>
            {!allMatching && selectedExposure && selectedExposure.value > 0 && (
              <span>
                · {caseMoney(selectedExposure.value, selectedExposure.currency)}{' '}
                {selectedExposure.currency} exposure on this page
              </span>
            )}
            {!allMatching && allOnPage && total > rows.length && (
              <button className="ac-link" onClick={() => setAllMatching(true)}>
                Select all {compact(total)} matching
              </button>
            )}
            {allMatching && <span>· all matching the current filters</span>}
            <span className="ac-spacer" />
            {ACTIONS.filter(
              (action) =>
                actionCenterActionsForRole(me?.role).includes(action.id) &&
                (action.id !== 'snooze' || f.snoozed !== 'only') &&
                (action.id !== 'unsnooze' || f.snoozed === 'only')
            ).map((a) => (
              <Button
                size="sm"
                key={a.id}
                onClick={() => {
                  if (a.id === 'assign' && me?.role === 'analyst') {
                    setTeamQuery('');
                    setTeamAssignee('me');
                    setConfirm({ ...a, label: 'Assign cases to a teammate' });
                  } else {
                    setConfirm(a);
                  }
                }}
              >
                {a.id === 'assign' && me?.role === 'analyst' ? 'Assign to teammate' : a.label}
              </Button>
            ))}
            <button
              className="ac-link"
              onClick={() => {
                setSelected(new Set());
                setAllMatching(false);
              }}
            >
              Clear
            </button>
          </div>
        )}

        {groupBy ? (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  <th>{GROUPS.find((g) => g[0] === groupBy)?.[1]}</th>
                  <th>Cases</th>
                  <th>Exception amount</th>
                  <th>Exposure</th>
                  <th>SLA breached</th>
                  <th>Oldest</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => (
                  <tr
                    key={g.key}
                    className="ac-row"
                    onClick={() => {
                      const k = FILTER_FOR_GROUP[groupBy];
                      set({ [k]: g.key === 'Unassigned' ? 'unassigned' : g.key } as Partial<F>);
                      setGroupBy('');
                    }}
                  >
                    <td className="font-medium">{g.key}</td>
                    <td>{formatNumber(g.count)}</td>
                    <td>
                      {g.stale_amount_cases
                        ? 'Review required'
                        : g.amount === null
                          ? 'Multiple or unknown currencies'
                          : currencyAmount(g.amount, g.currency)}
                    </td>
                    <td>
                      {g.stale_amount_cases
                        ? 'Review required'
                        : g.exposure === null
                          ? 'Multiple or unknown currencies'
                          : currencyAmount(g.exposure, g.currency)}
                    </td>
                    <td>
                      {g.breached ? (
                        <Badge variant="error" size="sm">
                          {formatNumber(g.breached)}
                        </Badge>
                      ) : (
                        '-'
                      )}
                    </td>
                    <td>{g.oldest_hours}h</td>
                  </tr>
                ))}
                {groups.length === 0 && (
                  <tr>
                    <td colSpan={6} className="cc-empty" style={{ padding: '1rem' }}>
                      {loading ? (
                        'Loading…'
                      ) : error ? (
                        'Could not load groups.'
                      ) : (
                        <div className="ac-empty-message">
                          <span>
                            {chips.length === 0
                              ? 'No groups to show.'
                              : 'No groups match these filters.'}
                          </span>
                          {chips.length > 0 && (
                            <Button size="sm" variant="secondary" onClick={() => setF(EMPTY)}>
                              Clear filters
                            </Button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="table-container ac-queue-table">
            <table className="data-table ac-queue">
              <colgroup>
                <col style={{ width: '3.5%' }} />
                <col style={{ width: '16%' }} />
                <col style={{ width: '11%' }} />
                <col style={{ width: '9%' }} />
                <col style={{ width: '6.5%' }} />
                <col style={{ width: '7.5%' }} />
                <col style={{ width: '7%' }} />
                <col style={{ width: '6.5%' }} />
                <col style={{ width: '20%' }} />
                <col style={{ width: '6.5%' }} />
                <col style={{ width: '6.5%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th style={{ width: 36 }}>
                    <input
                      type="checkbox"
                      checked={allOnPage}
                      aria-checked={someOnPage && !allOnPage ? 'mixed' : allOnPage}
                      ref={(element) => {
                        if (element) element.indeterminate = someOnPage && !allOnPage;
                      }}
                      onChange={() =>
                        setSelected((current) => {
                          const next = new Set(current);
                          pageIds.forEach((id) => (allOnPage ? next.delete(id) : next.add(id)));
                          return next;
                        })
                      }
                      aria-label="Select page"
                    />
                  </th>
                  <th>Case</th>
                  {sortHead('Type', 'type')}
                  {sortHead('Store', 'store')}
                  {sortHead('Amount', 'amount')}
                  {sortHead('Exposure', 'exposure')}
                  <th scope="col">Evidence</th>
                  <th>Status</th>
                  <th>Owner</th>
                  {sortHead('SLA', 'sla')}
                  {sortHead('Age', 'age')}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr
                    key={r.id}
                    className={`ac-row${cursor === i ? ' cursor' : ''}`}
                    onClick={() => openCase(r.id)}
                  >
                    <td data-label="Select" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={selected.has(r.id)}
                        aria-label={`Select ${r.case_number}`}
                        onChange={() =>
                          setSelected((s) => {
                            const n = new Set(s);
                            n.has(r.id) ? n.delete(r.id) : n.add(r.id);
                            return n;
                          })
                        }
                      />
                    </td>
                    <td className="font-medium" data-label="Case">
                      <button
                        type="button"
                        className="ac-case-link"
                        aria-label={`Open ${r.case_number}`}
                        onClick={(event) => {
                          event.stopPropagation();
                          openCase(r.id);
                        }}
                      >
                        <span className="ac-case-main">
                          <span className="ac-case-number">{r.case_number}</span>
                          {r.priority !== 'Normal' && (
                            <span
                              className={`badge badge-sm ${r.priority === 'Critical' ? 'badge-error' : 'badge-secondary'}`}
                            >
                              {statusLabel(String(r.priority))}
                            </span>
                          )}
                        </span>
                        <small>
                          {r.business_date} · Investigation:{' '}
                          {investigationStatusLabel(r.investigation_status)}
                        </small>
                      </button>
                    </td>
                    <td data-label="Type">{codeLabel(r.case_type)}</td>
                    <td data-label="Store">{r.store_id}</td>
                    <td data-label="Amount">
                      {r.amount_needs_review
                        ? 'Review required'
                        : currencyAmount(r.amount, r.currency)}
                    </td>
                    <td data-label="Exposure">
                      {r.amount_needs_review
                        ? 'Review required'
                        : currencyAmount(r.exposure, r.currency)}
                    </td>
                    <td data-label="Evidence">
                      <Badge
                        variant={
                          r.evidence >= 100 ? 'success' : r.evidence > 0 ? 'warning' : 'secondary'
                        }
                        size="sm"
                      >
                        {formatNumber(r.evidence)}%
                      </Badge>
                    </td>
                    <td data-label="Status">{r.status}</td>
                    <td
                      data-label="Owner"
                      className="ac-owner"
                      title={r.assigned_to ?? 'Unassigned'}
                    >
                      {r.assigned_to ?? 'Unassigned'}
                    </td>
                    <td
                      data-label="SLA"
                      className={
                        r.sla_state === 'breached'
                          ? 'text-error'
                          : r.sla_state === 'at_risk'
                            ? 'ac-warn'
                            : ''
                      }
                    >
                      {slaText(r)}
                    </td>
                    <td data-label="Age">
                      {r.age_hours < 48 ? `${r.age_hours}h` : `${Math.round(r.age_hours / 24)}d`}
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={11} className="cc-empty empty-row">
                      {loading ? (
                        'Loading…'
                      ) : error ? (
                        'Could not load cases.'
                      ) : (
                        <div className="ac-empty-message">
                          <span>
                            {chips.length === 0
                              ? 'No cases need action.'
                              : 'No cases match these filters.'}
                          </span>
                          {chips.length > 0 && (
                            <Button size="sm" variant="secondary" onClick={() => setF(EMPTY)}>
                              Clear filters
                            </Button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            <div className="ac-pager">
              <span>
                {total === 0
                  ? '0'
                  : `${formatNumber((page - 1) * pageSize + 1)}–${formatNumber(Math.min(page * pageSize, total))}`}{' '}
                of {formatNumber(total)}
              </span>
              <span className="ac-spacer" />
              <select
                value={pageSize}
                onChange={(e) => setPageSize(Number(e.target.value))}
                aria-label="Rows per page"
              >
                {[25, 50, 100].map((n) => (
                  <option key={n} value={n}>
                    {n} / page
                  </option>
                ))}
              </select>
              <Button
                size="sm"

                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </Button>
              <span>
                Page {page} of {formatNumber(pages)}
              </span>
              <Button
                size="sm"

                disabled={page >= pages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </div>
          </div>
        )}
        <p className="ac-hint">Shortcuts: j / k move, x select, Enter open, Esc close.</p>
      </div>

      {confirm && (
        <div
          ref={confirmDialogRef}
          className="ac-modal"
          role="dialog"
          aria-modal="true"
          aria-labelledby="bulk-confirmation-title"
          aria-describedby="bulk-confirmation-description"
          tabIndex={-1}
        >
          <div className="ac-modal-box">
            <h2 id="bulk-confirmation-title">{confirm.label}</h2>
            <p id="bulk-confirmation-description">
              {confirm.excludeIds?.length ? (
                <>
                  This next batch applies to cases matching the saved filters, excluding{' '}
                  <b>{confirm.excludeIds.length} cases already processed</b>.
                </>
              ) : (
                <>
                  This applies to <b>{plural(confirm.ids?.length ?? count, 'case')}</b>
                  {!confirm.ids && allMatching ? ' matching your current filters' : ''}.
                </>
              )}
            </p>
            {confirm.id === 'investigate' && (
              <p className="ac-hint">
                Investigations run on at most 200 cases. Completed cases save independently; failed
                cases are listed for individual retry.
              </p>
            )}
            {confirm.id === 'approve' && (
              <p className="ac-hint">
                Approvals run on at most 200 cases. Cases above $5,000 of financial movement or
                without a policy pass are skipped and listed afterwards.
              </p>
            )}
            {confirm.id === 'advance' && (
              <p className="ac-hint">This action runs on at most 200 cases per batch.</p>
            )}
            {confirm.id === 'approve' && (
              <p className="ac-hint">
                Approval starts a separate workflow for each case. It does not close cases; the
                approved action must be completed and required validation must pass.
              </p>
            )}
            {allMatching && (
              <p className="ac-hint">Bulk actions touch at most 1,000 cases per run.</p>
            )}
            {confirm.id === 'assign' && me?.role === 'analyst' && (
              <div className="stack stack-sm">
                <Field label="Search verified Sales Auditors">
                  <input
                    value={teamQuery}
                    onChange={(event) => {
                      setTeamQuery(event.target.value);
                      setTeamAssignee('me');
                    }}
                    placeholder="Name or email"
                  />
                </Field>
                <Field label="Assign cases to">
                  <select
                    value={teamAssignee}
                    onChange={(event) => setTeamAssignee(event.target.value)}
                  >
                    <option value="me">Myself ({me.user})</option>
                    {teamAssignees.map((person) => (
                      <option key={person.user_identifier} value={person.user_identifier}>
                        {person.display_name} · {person.user_identifier}
                      </option>
                    ))}
                  </select>
                </Field>
                <p className="ac-hint">
                  {teamAssigneeLoading
                    ? 'Loading verified Sales Auditors…'
                    : teamAssigneeError ||
                      `${teamAssigneeTotal > teamAssignees.length ? `Showing ${teamAssignees.length} of ${formatNumber(teamAssigneeTotal)} matches; refine the search. ` : `${formatNumber(teamAssigneeTotal)} verified Sales Auditor${teamAssigneeTotal === 1 ? '' : 's'} match. `}Finance decisions remain restricted to Finance.`}
                </p>
              </div>
            )}
            <div className="cc-actions" style={{ justifyContent: 'flex-end' }}>
              <Button data-initial-focus disabled={bulkRunning} onClick={() => setConfirm(null)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={
                  bulkRunning ||
                  (confirm.id === 'assign' &&
                    me?.role === 'analyst' &&
                    (teamAssigneeLoading || !!teamAssigneeError))
                }
                onClick={runBulk}
              >
                {bulkRunning
                  ? confirm.id === 'investigate'
                    ? 'Investigating…'
                    : 'Applying…'
                  : 'Confirm'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
