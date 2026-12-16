'use client';

import { apiError } from '@/lib/storeDays';
import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/preferences';
import { useToast } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import { Alert, Badge, Button, Card, DataTable, Field, PageHeader, Tabs } from '@/components/ui';

type Ref = {
  id: string;
  category: string;
  code: string;
  name: string;
  active: boolean;
  attributes: Record<string, unknown> | null;
  updated_at: string;
};
type FoundationPage = {
  items: Ref[];
  total: number;
  category_counts: Record<string, number>;
};
type ImportPreview = {
  valid: boolean;
  preview_token?: string;
  run_id?: string;
  errors: { row: number; message: string }[];
  rows: {
    category: string;
    code: string;
    name: string;
    active: boolean;
    level?: string | null;
    attributes?: Record<string, unknown>;
    action: string;
  }[];
  counts: Record<string, number>;
};
type ImportRun = {
  id: string;
  process_name: string;
  file_name: string;
  categories: string[];
  template_name: string | null;
  status: string;
  rows_total: number;
  created: number;
  updated: number;
  unchanged: number;
  errors: { row: number; message: string }[];
  error: string | null;
  uploaded_by: string;
  started_at: string;
  finished_at: string | null;
};
type ImportRunPage = { items: ImportRun[]; total: number; offset: number; limit: number };
type ImportApplyResult = {
  created: number;
  updated: number;
  unchanged: number;
  affected_store_days: number;
  audit_handoff: {
    enabled?: boolean;
    pipeline?: string;
    settle_jobs_enqueued?: number;
    audit_jobs_enqueued?: number;
    error?: string;
    runs?: { error?: string }[];
  } | null;
};
const IMPORT_RUN_PAGE_SIZE = 30;

/** ERP-owned reference categories are reviewed here and updated through a sync batch upload. */
const GROUPS: { id: string; label: string; cats: string[]; blurb: string }[] = [
  {
    id: 'stores',
    label: 'Stores',
    cats: ['Store'],
    blurb:
      'ERP-synced store records. Include iana_timezone when the approved future-date rule is used.',
  },
  {
    id: 'products',
    label: 'Products',
    cats: ['Product', 'Item'],
    blurb: 'ERP-synced Products used to validate transaction lines, keyed by Product code.',
  },
  {
    id: 'calendar',
    label: 'Calendar',
    cats: ['BusinessCalendar'],
    blurb: 'Company and store trading dates used to identify expected Store Days.',
  },
  {
    id: 'tenders',
    label: 'Tenders',
    cats: ['Tender'],
    blurb: 'Payment types accepted at the point of sale.',
  },
  {
    id: 'registers',
    label: 'Registers & cashiers',
    cats: ['Register', 'Cashier'],
    blurb: 'Register and cashier references with their effective dates.',
  },
  {
    id: 'accounts',
    label: 'Bank accounts & tax',
    cats: ['BankAccount', 'TaxCode'],
    blurb: 'Bank accounts and tax codes used to validate sales and settlement data.',
  },
  {
    id: 'partner-inventory-maps',
    label: 'Source mappings',
    cats: [
      'Partner',
      'Supplier',
      'Warehouse',
      'InventoryStatus',
      'SalesAuditCode',
      'Currency',
      'SalesAuditErrorSystem',
      'StoreDay',
      'StorePOS',
      'StoreBanner',
      'SalesAuditVariableUPC',
      'SalesAuditPromotion',
    ],
    blurb: 'Source mappings for partner, supplier, warehouse and inventory-status codes.',
  },
  {
    id: 'reference-fields',
    label: 'Reference fields',
    cats: ['ReferenceField'],
    blurb: 'Stable reference codes and their transaction level for imported receipt data.',
  },
] as const;

const PAGE_SIZE = 200;
const LABELS: Record<string, string> = {
  Store: 'Store',
  Item: 'Product',
  Product: 'Product',
  BusinessCalendar: 'Calendar',
  ReferenceField: 'Reference field',
  Tender: 'Tender',
  Register: 'Register',
  Cashier: 'Cashier',
  BankAccount: 'Bank account',
  TaxCode: 'Tax code',
  Partner: 'Partner',
  Supplier: 'Supplier',
  Warehouse: 'Warehouse',
  InventoryStatus: 'Inventory status',
  SalesAuditCode: 'System code',
  Currency: 'Currency',
  SalesAuditErrorSystem: 'Error-system mapping',
  StoreDay: 'Store/day setup',
  StorePOS: 'Store/register mapping',
  StoreBanner: 'Store/banner mapping',
  SalesAuditVariableUPC: 'Variable product-code format',
  SalesAuditPromotion: 'Promotion/component mapping',
};
const sourceOf = (r: Ref) => (r.attributes?.source ? 'Synced' : 'Not recorded');

export function FoundationData({ view = 'data' }: { view?: 'data' | 'import' }) {
  const searchParams = useSearchParams();
  const search = searchParams.toString();
  const [queryImportView, setQueryImportView] = useState(false);
  const [directUploadRoute, setDirectUploadRoute] = useState(false);
  const importView = view === 'import' || queryImportView;
  const toast = useToast();
  const { me } = useMe();
  const canUploadBatch = ['admin', 'finance', 'it'].includes(me?.role ?? '');
  const [refs, setRefs] = useState<Ref[] | null>(null);
  const [total, setTotal] = useState(0);
  const [categoryCounts, setCategoryCounts] = useState<Record<string, number>>({});
  const [page, setPage] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<string>(GROUPS[0].id);
  const [query, setQuery] = useState('');
  const [referenceCategoryFilter, setReferenceCategoryFilter] = useState('');
  const [caseId, setCaseId] = useState('');
  const [caseContext, setCaseContext] = useState('');

  useEffect(() => {
    const params = new URLSearchParams(search);
    const isDirectUpload = params.get('view') === 'upload';
    setQueryImportView(isDirectUpload);
    setDirectUploadRoute(isDirectUpload);
    setCaseId(params.get('case_id')?.trim() ?? '');
    setCaseContext(
      ['case_id', 'store_id', 'business_date', 'transaction_id', 'category']
        .map((key) => [key, params.get(key)?.trim() ?? ''] as const)
        .filter(([, value]) => Boolean(value))
        .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`)
        .join('&')
    );
    const requestedTab = params.get(view === 'import' || isDirectUpload ? 'foundation_tab' : 'tab');
    if (requestedTab && GROUPS.some((item) => item.id === requestedTab)) {
      setTab(requestedTab);
    }
    const requestedCategory = params.get('category')?.trim() ?? '';
    const requestedGroup = GROUPS.find((item) => item.id === requestedTab);
    if (requestedCategory && requestedGroup?.cats.includes(requestedCategory)) {
      setReferenceCategoryFilter(requestedCategory);
    }
    if (requestedTab && ['stores', 'products', 'registers'].includes(requestedTab)) {
      setQuery(params.get('code')?.trim() ?? '');
    }
  }, [search, view]);
  const [importPreview, setImportPreview] = useState<{
    fileName: string;
    processName: string;
    csvText: string;
    result: ImportPreview;
  } | null>(null);
  const [importing, setImporting] = useState(false);
  const [importRuns, setImportRuns] = useState<ImportRun[] | null>(null);
  const [importRunTotal, setImportRunTotal] = useState(0);
  const [importRunQuery, setImportRunQuery] = useState('');
  const [importRunStatus, setImportRunStatus] = useState('');
  const [importRunOffset, setImportRunOffset] = useState(0);
  const [linkedProcessId, setLinkedProcessId] = useState('');
  const [importRunsLoading, setImportRunsLoading] = useState(false);
  const [selectedImportRun, setSelectedImportRun] = useState<ImportRun | null>(null);
  const [processName, setProcessName] = useState('');
  const [importCategories, setImportCategories] = useState<string[]>([]);
  const importFile = useRef<HTMLInputElement>(null);
  const selectedImportRunRef = useRef<HTMLDivElement>(null);
  const importRunsRequest = useRef(0);

  const group = GROUPS.find((g) => g.id === tab) ?? GROUPS[0];
  const loadImportRuns = useCallback(async () => {
    if (!canUploadBatch) return;
    const requestId = ++importRunsRequest.current;
    setImportRunsLoading(true);
    try {
      const { data } = await api.get<ImportRunPage>('/api/foundation/import/runs', {
        params: {
          q: importRunQuery.trim() || undefined,
          status: importRunStatus || undefined,
          offset: importRunOffset,
          limit: IMPORT_RUN_PAGE_SIZE,
        },
      });
      if (requestId !== importRunsRequest.current) return;
      setImportRuns(data.items);
      setImportRunTotal(data.total);
    } catch {
      if (requestId === importRunsRequest.current) setImportRuns(null);
    } finally {
      if (requestId === importRunsRequest.current) setImportRunsLoading(false);
    }
  }, [canUploadBatch, importRunOffset, importRunQuery, importRunStatus]);

  useEffect(() => {
    const syncProcessFromUrl = () => {
      const processId = new URLSearchParams(window.location.search).get('process_id')?.trim() ?? '';
      setLinkedProcessId(processId);
      setImportRunQuery(processId);
      setImportRunOffset(0);
      setSelectedImportRun(null);
    };
    syncProcessFromUrl();
    window.addEventListener('popstate', syncProcessFromUrl);
    return () => window.removeEventListener('popstate', syncProcessFromUrl);
  }, []);

  useEffect(() => {
    if (!linkedProcessId || !importRuns) return;
    const match = importRuns.find((run) => run.id === linkedProcessId);
    if (match) setSelectedImportRun(match);
  }, [linkedProcessId, importRuns]);

  useEffect(() => {
    if (selectedImportRun) selectedImportRunRef.current?.scrollIntoView({ block: 'nearest' });
  }, [selectedImportRun]);

  const openImportRun = (run: ImportRun) => {
    setSelectedImportRun(run);
    setLinkedProcessId(run.id);
    setImportRunQuery(run.id);
    setImportRunOffset(0);
    const url = new URL(window.location.href);
    url.searchParams.set('process_id', run.id);
    window.history.pushState({}, '', url);
  };

  const clearLinkedProcess = () => {
    if (!linkedProcessId) return;
    setLinkedProcessId('');
    setSelectedImportRun(null);
    const url = new URL(window.location.href);
    url.searchParams.delete('process_id');
    window.history.replaceState(null, '', url);
  };

  const closeImportRun = () => {
    setSelectedImportRun(null);
    setLinkedProcessId('');
    setImportRunQuery('');
    setImportRunOffset(0);
    const url = new URL(window.location.href);
    url.searchParams.delete('process_id');
    window.history.pushState({}, '', url);
  };

  const copyImportRunLink = async () => {
    if (!selectedImportRun) return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast('Process link copied.', 'success');
    } catch {
      setError('Could not copy the process link. You can copy it from the address bar.');
    }
  };

  useEffect(() => {
    if (!canUploadBatch) return;
    const timer = window.setTimeout(() => void loadImportRuns(), 180);
    return () => window.clearTimeout(timer);
  }, [canUploadBatch, loadImportRuns]);

  useEffect(() => {
    let cancelled = false;
    if (importView) return;
    const timer = window.setTimeout(async () => {
      if (page === 0) setRefs(null);
      else setLoadingMore(true);
      try {
        const { data } = await api.get<FoundationPage>('/api/foundation', {
          params: {
            categories: (group.cats.includes(referenceCategoryFilter)
              ? [referenceCategoryFilter]
              : group.cats
            ).join(','),
            q: query.trim() || undefined,
            limit: PAGE_SIZE,
            offset: page * PAGE_SIZE,
          },
        });
        if (cancelled) return;
        setRefs((current) => (page === 0 ? data.items : [...(current ?? []), ...data.items]));
        setTotal(data.total);
        setCategoryCounts(data.category_counts);
        setError(null);
      } catch (e) {
        if (!cancelled) setError(apiError(e, 'Could not load foundation data.'));
      } finally {
        if (!cancelled) setLoadingMore(false);
      }
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [group, page, query, importView, referenceCategoryFilter]);

  const countOf = (cats: readonly string[]) =>
    cats.reduce((sum, current) => sum + (categoryCounts[current] ?? 0), 0);

  const pick = (id: string) => {
    setTab(id);
    setQuery('');
    setPage(0);
    setImportPreview(null);
    const nextGroup = GROUPS.find((item) => item.id === id);
    if (!nextGroup?.cats.includes(referenceCategoryFilter)) {
      setReferenceCategoryFilter('');
    }
    const params = new URLSearchParams(window.location.search);
    params.set(importView ? 'foundation_tab' : 'tab', id);
    window.history.replaceState(null, '', `${window.location.pathname}?${params.toString()}`);
  };
  const downloadTemplate = () => {
    const headers: Record<string, string> = {
      products: 'category,code,name,active,attr_effective_from,attr_effective_to',
      stores: 'category,code,name,active,attr_iana_timezone,attributes_json',
      registers: 'category,code,name,active,attr_effective_from,attr_effective_to',
      calendar: 'category,code,name,active,attr_business_date,attr_store_id,attr_is_open',
      'reference-fields': 'category,code,name,active,attr_level,attr_description',
    };
    const content = `${headers[group.id] ?? 'category,code,name,active,attributes_json'}\r\n`;
    const url = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `foundation-${group.id}-template.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };
  const previewImport = async (file?: File) => {
    if (!canUploadBatch || !file) return;
    setImportPreview(null);
    setError(null);
    setImporting(true);
    try {
      const csvText = await file.text();
      const selectedProcessName = processName.trim() || file.name;
      const categories = [...group.cats];
      const { data } = await api.post<ImportPreview>('/api/foundation/import/preview', {
        csv_text: csvText,
        categories,
        file_name: file.name,
        process_name: selectedProcessName,
        template_name: null,
      });
      setImportPreview({
        fileName: file.name,
        processName: selectedProcessName,
        csvText,
        result: data,
      });
      setImportCategories(categories);
      void loadImportRuns();
    } catch (e) {
      setError(apiError(e, 'Could not preview this CSV file.'));
    } finally {
      setImporting(false);
      if (importFile.current) importFile.current.value = '';
    }
  };
  const applyImport = async () => {
    if (
      !canUploadBatch ||
      !importPreview?.result.valid ||
      !importPreview.result.preview_token ||
      !importPreview.result.run_id
    )
      return;
    setImporting(true);
    setError(null);
    try {
      const { data } = await api.post<ImportApplyResult>('/api/foundation/import', {
        csv_text: importPreview.csvText,
        categories: importCategories,
        template_name: null,
        preview_token: importPreview.result.preview_token,
        run_id: importPreview.result.run_id,
        file_name: importPreview.fileName,
        process_name: importPreview.processName,
      });
      setImportPreview(null);
      void loadImportRuns();
      const summary = `Sync batch applied: ${data.created} created, ${data.updated} updated, ${data.unchanged} unchanged.`;
      if (data.audit_handoff?.error) {
        setError(`Sync batch applied. ${data.audit_handoff.error}`);
      } else if (data.affected_store_days > 0 && !data.audit_handoff?.enabled) {
        toast(
          `${summary} ${data.affected_store_days} affected Store Days need audit follow-up; automatic scheduling is off.`,
          'info'
        );
      } else if (data.audit_handoff?.enabled && data.audit_handoff.pipeline === 'jobs') {
        toast(
          `${summary} ${data.audit_handoff.settle_jobs_enqueued ?? 0} open-day settles and ${data.audit_handoff.audit_jobs_enqueued ?? 0} closed-day audits queued. Closed-day totals still need Finance re-totaling.`,
          'success'
        );
      } else if (data.audit_handoff?.enabled) {
        const failedRuns = data.audit_handoff.runs?.filter((run) => run.error).length ?? 0;
        if (failedRuns > 0) {
          setError(
            `${summary} Audit follow-up ran, but ${failedRuns} run(s) failed. Review the affected Store Days.`
          );
        } else {
          toast(`${summary} Audit follow-up completed for affected Store Days.`, 'success');
        }
      } else {
        toast(summary, 'success');
      }
    } catch (e) {
      if ((e as { response?: { status?: number } })?.response?.status === 409) {
        setImportPreview(null);
        void loadImportRuns();
      }
      setError(apiError(e, 'Could not apply this ERP batch.'));
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="page-container">
      {!importView && <PageHeader title="Foundation data" />}
      {directUploadRoute && <PageHeader title="Foundation data sync" />}
      {importView && caseId && (
        <p className="foundation-return-link">
          <Link href={`/cases/${encodeURIComponent(caseId)}`}>Return to case</Link>
        </p>
      )}
      <Tabs
        value={tab}
        onChange={(id) => {
          pick(id);
        }}
        items={GROUPS.map((g) => ({
          id: g.id,
          label: g.label,
          count: importView ? undefined : countOf(g.cats),
        }))}
      />
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      {!importView && (
        <Card title={group.label}>
          <div className="foundation-body">
            <p className="hint">
              ERP-owned reference data is read-only here. Upload a batch to add or update records.
            </p>
            {referenceCategoryFilter && group.cats.includes(referenceCategoryFilter) && (
              <div className="foundation-category-filter">
                <Badge variant="info" size="sm">
                  Showing {referenceCategoryFilter} references
                </Badge>
                <Button
                  variant="secondary"
                  onClick={() => {
                    setReferenceCategoryFilter('');
                    setPage(0);
                  }}
                >
                  Show registers and cashiers
                </Button>
              </div>
            )}
            {group.id === 'accounts' && (
              <Link className="btn-secondary" href="/foundation/bank-stores">
                Manage bank stores
              </Link>
            )}
            {canUploadBatch && (
              <Link
                className="btn-secondary"
                href={`/foundation?view=upload&foundation_tab=${encodeURIComponent(group.id)}${caseContext ? `&${caseContext}` : ''}${query.trim() ? `&code=${encodeURIComponent(query.trim())}` : ''}`}
              >
                Upload ERP batch
              </Link>
            )}
            {(countOf(group.cats) > 8 || Boolean(query)) && (
              <input
                aria-label={`Search ${referenceCategoryFilter || group.label}`}
                placeholder={`Search ${(referenceCategoryFilter || group.label).toLowerCase()} by code or name`}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPage(0);
                }}
              />
            )}
            <DataTable
              columns={[
                { key: 'code', header: 'Code', primary: true, render: (r) => r.code },
                { key: 'name', header: 'Name', render: (r) => r.name },
                ...(group.cats.length > 1
                  ? [{ key: 'type', header: 'Type', render: (r: Ref) => LABELS[r.category] }]
                  : []),
                ...(group.id === 'products'
                  ? [
                      {
                        key: 'effective-range',
                        header: 'Valid dates',
                        render: (r: Ref) => {
                          const from = String(r.attributes?.effective_from ?? '');
                          const to = String(r.attributes?.effective_to ?? '');
                          return from ? `${from} – ${to || 'No end date'}` : 'Not recorded';
                        },
                      },
                    ]
                  : []),
                ...(group.id === 'registers'
                  ? [
                      {
                        key: 'effective-range',
                        header: 'Valid dates',
                        render: (r: Ref) => {
                          const from = String(r.attributes?.effective_from ?? '');
                          const to = String(r.attributes?.effective_to ?? '');
                          return from ? `${from} – ${to || 'No end date'}` : 'Not recorded';
                        },
                      },
                      {
                        key: 'operator-status',
                        header: 'Status',
                        render: (r: Ref) => (r.active ? 'Active' : 'Inactive'),
                      },
                    ]
                  : []),
                ...(group.id === 'reference-fields'
                  ? [
                      {
                        key: 'level',
                        header: 'Level',
                        render: (r: Ref) => String(r.attributes?.level ?? ''),
                      },
                    ]
                  : []),
                ...(group.id === 'calendar'
                  ? [
                      {
                        key: 'business-date',
                        header: 'Business date',
                        render: (r: Ref) => String(r.attributes?.business_date ?? ''),
                      },
                      {
                        key: 'scope',
                        header: 'Scope',
                        render: (r: Ref) => String(r.attributes?.store_id ?? 'Company'),
                      },
                      {
                        key: 'trading',
                        header: 'Trading',
                        render: (r: Ref) => (r.attributes?.is_open === true ? 'Open' : 'Closed'),
                      },
                    ]
                  : []),
                ...(group.id === 'stores'
                  ? [
                      {
                        key: 'sales-audit-imports',
                        header: 'Expected sales imports',
                        render: (r: Ref) => {
                          const configured = Array.isArray(r.attributes?.sales_audit_imports)
                            ? r.attributes.sales_audit_imports.filter(
                                (value): value is 'POS' | 'OMS' =>
                                  value === 'POS' || value === 'OMS'
                              )
                            : [];
                          return configured.length ? configured.join(', ') : 'Not specified';
                        },
                      },
                      {
                        key: 'store-day-type',
                        header: 'Store Day setup',
                        render: (r: Ref) =>
                          r.attributes?.online_store === true ? 'Online' : 'Physical',
                      },
                      {
                        key: 'expected-pos-registers',
                        header: 'Expected POS registers',
                        render: (r: Ref) => {
                          const expected = Array.isArray(r.attributes?.expected_pos_registers)
                            ? r.attributes.expected_pos_registers.filter(
                                (value): value is string =>
                                  typeof value === 'string' && Boolean(value.trim())
                              )
                            : [];
                          return expected.length ? expected.join(', ') : 'Not specified';
                        },
                      },
                    ]
                  : []),
                {
                  key: 'source',
                  header: 'Source',
                  render: (r) => (
                    <Badge variant={sourceOf(r) === 'Synced' ? 'info' : 'secondary'} size="sm">
                      {sourceOf(r)}
                    </Badge>
                  ),
                },
                {
                  key: 'status',
                  header: 'Status',
                  render: (r) => (
                    <Badge variant={r.active ? 'success' : 'secondary'} size="sm">
                      {r.active ? 'Active' : 'Inactive'}
                    </Badge>
                  ),
                },
                {
                  key: 'updated',
                  header: 'Updated',
                  nowrap: true,
                  render: (r) => formatDateTime(r.updated_at, { dateStyle: 'medium' }),
                },
              ]}
              rows={refs}
              rowKey={(r) => r.id}
              emptyTitle={
                referenceCategoryFilter && group.cats.includes(referenceCategoryFilter)
                  ? `No ${referenceCategoryFilter.toLowerCase()} references found`
                  : `No ${group.label.toLowerCase()} yet`
              }
              emptyHint={
                referenceCategoryFilter && group.cats.includes(referenceCategoryFilter)
                  ? canUploadBatch
                    ? 'Check the POS identifier against its source record. If the reference is valid in ERP, upload a sync batch and rerun validation.'
                    : 'Check the POS identifier against its source record. If the reference is valid in ERP, Finance or IT can upload a sync batch; rerun validation after sync.'
                  : 'Upload an ERP sync batch to populate these records.'
              }
            />
            {refs && refs.length < total && (
              <p className="hint">
                Showing {refs.length} of {total} matching record(s).
                <Button
                  variant="secondary"
                  onClick={() => setPage((current) => current + 1)}
                  disabled={loadingMore}
                >
                  {loadingMore ? 'Loading…' : 'Load more'}
                </Button>
              </p>
            )}
          </div>
        </Card>
      )}
      {importView &&
        (canUploadBatch ? (
          <Card title={`Upload ERP batch · ${group.label}`}>
            <div className="foundation-body">
              <p className="hint">
                Upload an ERP source snapshot. Review every change before applying the batch.
              </p>
              <div className="form-row">
                <Button variant="secondary" onClick={downloadTemplate}>
                  Download CSV template
                </Button>
                <Field label="Batch name">
                  <input
                    value={processName}
                    maxLength={100}
                    disabled={importing || Boolean(importPreview)}
                    onChange={(event) => setProcessName(event.target.value)}
                    placeholder="Defaults to the file name"
                  />
                </Field>
                <input
                  ref={importFile}
                  type="file"
                  accept=".csv,text/csv"
                  hidden
                  onChange={(event) => void previewImport(event.target.files?.[0])}
                />
                <Button
                  variant="primary"
                  disabled={importing}
                  onClick={() => importFile.current?.click()}
                >
                  {importing ? 'Reading file…' : 'Upload ERP batch'}
                </Button>
              </div>
            </div>
          </Card>
        ) : (
          <Alert tone="warning">
            ERP reference data is read-only for your role. Finance or IT must upload, review and
            apply sync batches.
          </Alert>
        ))}
      {importView && canUploadBatch && importPreview && (
        <Card title={`Batch preview · ${importPreview.fileName}`}>
          {importPreview.result.valid ? (
            <>
              <p className="hint">
                Review each record and its ERP fields. The batch applies as one transaction.
              </p>
              <div className="toolbar-count">
                {importPreview.result.counts.create ?? 0} create ·{' '}
                {importPreview.result.counts.update ?? 0} update ·{' '}
                {importPreview.result.counts.unchanged ?? 0} unchanged
              </div>
              <div className="table-scroll" style={{ maxHeight: '24rem', overflowY: 'auto' }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Action</th>
                      <th>Type</th>
                      <th>Code</th>
                      <th>Name</th>
                      <th>ERP fields</th>
                      {group.id === 'reference-fields' && <th>Level</th>}
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {importPreview.result.rows.map((row) => (
                      <tr key={`${row.category}:${row.code}`}>
                        <td>{row.action}</td>
                        <td>{LABELS[row.category] ?? row.category}</td>
                        <td>{row.code}</td>
                        <td>{row.name}</td>
                        <td>
                          <code>{row.attributes ? JSON.stringify(row.attributes) : '—'}</code>
                        </td>
                        {group.id === 'reference-fields' && <td>{row.level ?? '—'}</td>}
                        <td>{row.active ? 'Active' : 'Inactive'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="row-actions" style={{ marginTop: '1rem' }}>
                <Button disabled={importing} onClick={() => void applyImport()}>
                  {importing ? 'Applying…' : 'Apply ERP batch'}
                </Button>
                <Button
                  variant="secondary"
                  disabled={importing}
                  onClick={() => setImportPreview(null)}
                >
                  Cancel
                </Button>
              </div>
            </>
          ) : (
            <>
              <Alert tone="error">
                The file has validation issues. Fix these rows and upload it again.
              </Alert>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Row</th>
                      <th>Issue</th>
                    </tr>
                  </thead>
                  <tbody>
                    {importPreview.result.errors.map((item, index) => (
                      <tr key={`${item.row}:${index}`}>
                        <td>{item.row}</td>
                        <td>{item.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Button variant="secondary" onClick={() => setImportPreview(null)}>
                Close preview
              </Button>
            </>
          )}
        </Card>
      )}
      {importView && canUploadBatch && importRuns !== null && (
        <Card title="ERP sync batch history">
          <p className="hint">Each upload records its result, actor and validation issues.</p>
          <div className="form-row foundation-import-filters">
            <Field label="Find batch">
              <input
                value={importRunQuery}
                maxLength={100}
                placeholder="Batch, file, uploader or batch ID"
                onChange={(event) => {
                  clearLinkedProcess();
                  setImportRunQuery(event.target.value);
                  setImportRunOffset(0);
                }}
              />
            </Field>
            <Field label="Status">
              <select
                value={importRunStatus}
                onChange={(event) => {
                  clearLinkedProcess();
                  setImportRunStatus(event.target.value);
                  setImportRunOffset(0);
                }}
              >
                <option value="">All statuses</option>
                {['Previewed', 'Validation failed', 'Succeeded', 'Stale', 'Failed'].map(
                  (status) => (
                    <option key={status} value={status}>
                      {status}
                    </option>
                  )
                )}
              </select>
            </Field>
            {(importRunsLoading || importRunTotal > 0) && (
              <span className="hint">
                {importRunsLoading
                  ? 'Updating batch history…'
                  : `${importRunTotal} ${importRunTotal === 1 ? 'batch' : 'batches'}`}
              </span>
            )}
          </div>
          <DataTable
            className="foundation-import-history"
            columns={[
              {
                key: 'batch',
                header: 'Batch / file',
                primary: true,
                width: '17%',
                render: (r) => (
                  <div className="foundation-import-batch-name">
                    <span>{r.process_name}</span>
                    {r.process_name !== r.file_name && <small>File: {r.file_name}</small>}
                  </div>
                ),
              },
              {
                key: 'data-types',
                header: 'Data types',
                width: '13%',
                render: (r) => {
                  const labels = [...new Set(r.categories.map((value) => LABELS[value] ?? value))];
                  return (
                    <div className="foundation-import-batch-name">
                      <span>{labels.join(', ') || '—'}</span>
                      {r.template_name && <small>Template: {r.template_name}</small>}
                    </div>
                  );
                },
              },
              {
                key: 'status',
                header: 'Status',
                width: '10%',
                render: (r) => (
                  <Badge
                    variant={
                      r.status === 'Succeeded'
                        ? 'success'
                        : ['Failed', 'Validation failed'].includes(r.status)
                          ? 'error'
                          : r.status === 'Stale'
                            ? 'warning'
                            : 'secondary'
                    }
                    size="sm"
                  >
                    {r.status}
                  </Badge>
                ),
              },
              {
                key: 'rows',
                header: 'Result',
                numeric: true,
                width: '18%',
                render: (r) =>
                  r.status === 'Succeeded'
                    ? `${r.created} created · ${r.updated} updated · ${r.unchanged} unchanged`
                    : r.rows_total,
              },
              {
                key: 'issue',
                header: 'Issues',
                width: '13%',
                render: (r) => (
                  <div className="stack stack-xs">
                    {r.error && <span>{r.error}</span>}
                    {r.errors.length > 0 && (
                      <Button variant="secondary" onClick={() => openImportRun(r)}>
                        Review {r.errors.length} row issue{r.errors.length === 1 ? '' : 's'}
                      </Button>
                    )}
                    {!r.error && r.errors.length === 0 && '—'}
                  </div>
                ),
              },
              {
                key: 'run-details',
                header: 'Run details',
                width: '17%',
                render: (r) => (
                  <div className="foundation-import-batch-name">
                    <span>{formatDateTime(r.started_at)}</span>
                    <small>Uploaded by {r.uploaded_by}</small>
                  </div>
                ),
              },
              {
                key: 'review',
                header: 'Detail',
                width: '12%',
                render: (r) => (
                  <Button
                    variant="secondary"
                    aria-label={`Open ERP sync batch ${r.process_name}`}
                    onClick={() => openImportRun(r)}
                  >
                    Open batch
                  </Button>
                ),
              },
            ]}
            rows={importRunsLoading ? null : importRuns}
            rowKey={(r) => r.id}
            emptyTitle={
              importRunQuery.trim() || importRunStatus
                ? 'No matching batches'
                : 'No sync batches yet'
            }
            emptyHint={
              importRunQuery.trim() || importRunStatus
                ? 'Clear the filters or preview an ERP batch to start a sync.'
                : 'Preview an ERP batch to start a sync.'
            }
          />
          {importRunTotal > 0 && (
            <div className="row-actions" style={{ marginTop: '1rem' }}>
              <Button
                variant="secondary"
                disabled={importRunsLoading || importRunOffset === 0}
                onClick={() =>
                  setImportRunOffset((current) => Math.max(0, current - IMPORT_RUN_PAGE_SIZE))
                }
              >
                Previous
              </Button>
              <span className="hint">
                Showing {importRunOffset + 1}–
                {Math.min(importRunOffset + IMPORT_RUN_PAGE_SIZE, importRunTotal)} of{' '}
                {importRunTotal} batches
              </span>
              <Button
                variant="secondary"
                disabled={
                  importRunsLoading || importRunOffset + IMPORT_RUN_PAGE_SIZE >= importRunTotal
                }
                onClick={() => setImportRunOffset((current) => current + IMPORT_RUN_PAGE_SIZE)}
              >
                Next
              </Button>
            </div>
          )}
        </Card>
      )}
      {importView && canUploadBatch && selectedImportRun && (
        <div ref={selectedImportRunRef} id="import-process">
          <Card title={`Import process · ${selectedImportRun.process_name}`}>
            <p className="hint">
              {selectedImportRun.file_name} ·{' '}
              {[
                ...new Set(selectedImportRun.categories.map((value) => LABELS[value] ?? value)),
              ].join(', ')}
            </p>
            <div className="cluster" style={{ marginBlock: 'var(--space-sm)' }}>
              <Badge
                variant={
                  selectedImportRun.status === 'Succeeded'
                    ? 'success'
                    : ['Failed', 'Validation failed'].includes(selectedImportRun.status)
                      ? 'error'
                      : selectedImportRun.status === 'Stale'
                        ? 'warning'
                        : 'secondary'
                }
              >
                {selectedImportRun.status}
              </Badge>
              <span className="hint">Process ID: {selectedImportRun.id}</span>
              <span className="hint">{selectedImportRun.rows_total} row(s) received</span>
              <span className="hint">
                Started {formatDateTime(selectedImportRun.started_at)} ·{' '}
                {selectedImportRun.uploaded_by}
              </span>
              {selectedImportRun.finished_at && (
                <span className="hint">
                  Finished {formatDateTime(selectedImportRun.finished_at)}
                </span>
              )}
              <span className="hint">
                {selectedImportRun.created} created · {selectedImportRun.updated} updated ·{' '}
                {selectedImportRun.unchanged} unchanged
              </span>
            </div>
            {selectedImportRun.error && <Alert tone="error">{selectedImportRun.error}</Alert>}
            {selectedImportRun.errors.length > 0 ? (
              <div className="table-scroll" style={{ maxHeight: '24rem', overflowY: 'auto' }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Row</th>
                      <th>Issue</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedImportRun.errors.map((issue, index) => (
                      <tr key={`${issue.row}:${index}`}>
                        <td>{issue.row}</td>
                        <td>{issue.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="hint">No row-level validation issues were recorded for this process.</p>
            )}
            <div className="row-actions">
              <Button variant="secondary" onClick={() => void copyImportRunLink()}>
                Copy process link
              </Button>
              <Button variant="secondary" onClick={closeImportRun}>
                Close process
              </Button>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
