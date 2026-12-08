'use client';

import { datasetLabel } from '@/lib/humanize';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/preferences';
import { SkeletonRows, useToast } from '@/components/Feedback';
import {
  Alert,
  Button,
  Card,
  DataTable,
  Field,
  FilterField,
  Pager,
  Toolbar,
} from '@/components/ui';
import { SettingsSection } from '@/components/settings/SettingsSection';

interface Policy {
  id: string;
  dataset: string;
  retain_days: number;
  archive_before_purge: boolean;
}
interface Run {
  id: string;
  dataset: string;
  eligible_records: number;
  archived_records: number;
  purged_records: number;
  status: string;
  created_at: string;
  archive_location: string | null;
  archive_hash: string | null;
  error: string | null;
  performed_by: string;
}
interface RunsResult {
  items: Run[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
interface RetentionPreview {
  dataset: string;
  cutoff: string;
  eligible_records: number;
  batch_records: number;
  more_eligible: boolean;
  preview_token: string;
  archive_before_purge: boolean;
  retention_supported: boolean;
}
const apiError = (e: unknown, fallback: string) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? fallback;
const RETENTION_DATASETS = ['canonical_transactions', 'source_records', 'batch_runs'];

export default function RetentionPage() {
  const toast = useToast();
  const [policies, setPolicies] = useState<Policy[] | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [runTotal, setRunTotal] = useState(0);
  const [runPages, setRunPages] = useState(1);
  const [runPage, setRunPage] = useState(1);
  const [runPageSize, setRunPageSize] = useState(50);
  const [runQuery, setRunQuery] = useState('');
  const [runDataset, setRunDataset] = useState('');
  const [runStatus, setRunStatus] = useState('');
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsNotice, setRunsNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [retentionPreview, setRetentionPreview] = useState<RetentionPreview | null>(null);
  const [purgeDataset, setPurgeDataset] = useState<string | null>(null);
  const [purgeConfirmation, setPurgeConfirmation] = useState('');
  const [newDataset, setNewDataset] = useState(RETENTION_DATASETS[0]);
  const [newRetainDays, setNewRetainDays] = useState(365);
  const [newArchiveBeforePurge, setNewArchiveBeforePurge] = useState(true);

  const load = useCallback(
    async (isCurrent: () => boolean = () => true) => {
      setRunsLoading(true);
      try {
        const [p, r] = await Promise.all([
          api.get('/api/operations/retention'),
          api.get<RunsResult>('/api/operations/retention/runs', {
            params: {
              q: runQuery.trim() || undefined,
              dataset: runDataset || undefined,
              status: runStatus || undefined,
              page: runPage,
              page_size: runPageSize,
            },
          }),
        ]);
        if (!isCurrent()) return;
        setPolicies(p.data);
        setRuns(r.data.items);
        setRunTotal(r.data.total);
        setRunPages(r.data.pages);
        setError(null);
      } catch (e) {
        if (isCurrent()) setError(apiError(e, 'Could not load retention policies.'));
      } finally {
        if (isCurrent()) setRunsLoading(false);
      }
    },
    [runQuery, runDataset, runStatus, runPage, runPageSize]
  );
  useEffect(() => {
    let current = true;
    const timer = window.setTimeout(() => void load(() => current), 180);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [load]);

  const preview = async (dataset: string) => {
    try {
      const { data } = await api.get(`/api/operations/retention/${dataset}/preview`);
      setRetentionPreview(data);
      setPurgeDataset(null);
      setPurgeConfirmation('');
      setNote(
        data.retention_supported
          ? `${datasetLabel(dataset)}: ${data.eligible_records} records are eligible after ${formatDateTime(data.cutoff, { dateStyle: 'medium' })}. This is a preview. Nothing is removed.`
          : `${datasetLabel(dataset)}: ${data.eligible_records} records match the configured age. Audit events are append-only and hash-chained, so retention cannot archive or remove them.`
      );
    } catch (e) {
      setError(apiError(e, 'Could not preview this policy.'));
    }
  };
  const save = async (p: Policy, days: number, archiveBeforePurge = p.archive_before_purge) => {
    if (p.dataset === 'audit_events') return;
    setBusy(true);
    try {
      await api.put(`/api/operations/retention/${p.dataset}`, {
        retain_days: days,
        archive_before_purge: archiveBeforePurge,
      });
      toast('Retention policy saved.', 'success');
      await load();
    } catch (e) {
      toast(apiError(e, 'Could not save the policy.'), 'error');
    } finally {
      setBusy(false);
    }
  };
  const createPolicy = async () => {
    if (!newDataset || newRetainDays < 30) return;
    setBusy(true);
    try {
      await api.put(`/api/operations/retention/${newDataset}`, {
        retain_days: newRetainDays,
        archive_before_purge: newArchiveBeforePurge,
      });
      toast('Retention policy saved.', 'success');
      await load();
    } catch (e) {
      toast(apiError(e, 'Could not save the policy.'), 'error');
    } finally {
      setBusy(false);
    }
  };
  const archive = async (
    p: Policy,
    confirmPurge = false,
    preview: RetentionPreview | null = null
  ) => {
    if (p.dataset === 'audit_events') return;
    setBusy(true);
    try {
      const { data } = await api.post(`/api/operations/retention/${p.dataset}/run`, {
        confirm_purge: confirmPurge,
        ...(confirmPurge && preview
          ? { preview_token: preview.preview_token, preview_cutoff: preview.cutoff }
          : {}),
      });
      if (confirmPurge) {
        toast(`Retention purge completed: ${data.purged_records} records removed.`, 'success');
        setPurgeDataset(null);
        setPurgeConfirmation('');
        setRetentionPreview(null);
      } else {
        toast(
          `Archive complete: ${data.archived_records} records archived and retained in active data.`,
          'success'
        );
      }
      await load();
    } catch (e) {
      toast(apiError(e, 'Could not archive.'), 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsSection
      title="Data retention"
      description="Set retention by dataset. Configured limits run automatically each day after 02:00 UTC; manual purges still require a fresh preview and typed confirmation. Audit events remain append-only."
    >
      <Alert tone="info">
        Automatic runs archive before purging when enabled, process bounded batches, and protect
        records referenced by downstream data. Review each run in History.
      </Alert>
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      {note && (
        <Alert tone="info" onDismiss={() => setNote(null)}>
          {note}
        </Alert>
      )}
      <Card title="Policies">
        {!policies ? (
          <SkeletonRows rows={3} label="Loading retention policies" />
        ) : policies.length === 0 ? (
          <p className="cc-empty">No retention policies are configured yet.</p>
        ) : (
          <DataTable
            columns={[
              {
                key: 'dataset',
                header: 'Dataset',
                primary: true,
                render: (p) =>
                  p.dataset === 'audit_events'
                    ? `${datasetLabel(p.dataset)} (append-only)`
                    : datasetLabel(p.dataset),
                csvValue: (p) =>
                  p.dataset === 'audit_events'
                    ? `${datasetLabel(p.dataset)} (append-only)`
                    : datasetLabel(p.dataset),
              },
              {
                key: 'days',
                header: 'Retain (days)',
                numeric: true,
                render: (p) => (
                  <input
                    aria-label={`${datasetLabel(p.dataset)} retention days`}
                    type="number"
                    min={30}
                    defaultValue={p.retain_days}
                    style={{ width: '6rem' }}
                    disabled={p.dataset === 'audit_events'}
                    onBlur={(e) => {
                      const d = Number(e.target.value);
                      if (d >= 30 && d !== p.retain_days) save(p, d);
                    }}
                  />
                ),
                csvValue: (p) => p.retain_days,
              },
              {
                key: 'archive',
                header: 'Archive first',
                render: (p) =>
                  p.dataset === 'audit_events' ? (
                    'Not applicable'
                  ) : (
                    <select
                      aria-label={`${datasetLabel(p.dataset)} archive before purge`}
                      value={String(p.archive_before_purge)}
                      disabled={busy}
                      onChange={(event) =>
                        void save(p, p.retain_days, event.target.value === 'true')
                      }
                    >
                      <option value="true">Yes</option>
                      <option value="false">No</option>
                    </select>
                  ),
                csvValue: (p) =>
                  p.dataset === 'audit_events'
                    ? 'Not applicable'
                    : p.archive_before_purge
                      ? 'Yes'
                      : 'No',
              },
              {
                key: 'actions',
                header: '',
                csvSkip: true,
                render: (p) => (
                  <div className="action-buttons">
                    <Button size="sm" onClick={() => preview(p.dataset)}>
                      Preview
                    </Button>
                    {p.dataset === 'audit_events' ? (
                      <span className="hint">Append-only</span>
                    ) : (
                      <Button size="sm" disabled={busy} onClick={() => archive(p)}>
                        Archive eligible
                      </Button>
                    )}
                  </div>
                ),
              },
            ]}
            rows={policies}
            rowKey={(p) => p.id}
            csvFileName="retention-policies-visible.csv"
          />
        )}
        {retentionPreview?.retention_supported && retentionPreview.eligible_records > 0 && (
          <div className="stack stack-sm" style={{ marginTop: '1rem' }}>
            <p className="hint">
              Preview for {datasetLabel(retentionPreview.dataset)}:{' '}
              {retentionPreview.eligible_records} records are eligible before{' '}
              {formatDateTime(retentionPreview.cutoff, { dateStyle: 'medium' })}. This run covers{' '}
              {retentionPreview.batch_records} records
              {retentionPreview.more_eligible ? ' in the first batch' : ''}.
              {retentionPreview.archive_before_purge
                ? ' The configured archive will be written before records are removed.'
                : ' This policy does not archive records before removal.'}
            </p>
            {purgeDataset === retentionPreview.dataset ? (
              <Alert tone="warning">
                <div className="stack stack-sm">
                  <strong>
                    Purge {retentionPreview.batch_records} {datasetLabel(purgeDataset)} records?
                  </strong>
                  <p>
                    This removes the reviewed first batch from active data
                    {retentionPreview.archive_before_purge
                      ? ' after writing the configured archive.'
                      : ' without creating an archive.'}{' '}
                    {retentionPreview.more_eligible &&
                      ' More eligible records will remain for a later run.'}{' '}
                    The system refuses this confirmation if the retention policy or reviewed
                    candidates changed. This action cannot be undone from this page.
                  </p>
                  <label className="field">
                    Type PURGE to confirm
                    <input
                      aria-label="Type PURGE to confirm retention purge"
                      value={purgeConfirmation}
                      autoComplete="off"
                      onChange={(event) => setPurgeConfirmation(event.target.value)}
                    />
                  </label>
                  <div className="action-buttons">
                    <Button
                      variant="danger"
                      disabled={busy || purgeConfirmation !== 'PURGE'}
                      onClick={() => {
                        const policy = policies?.find((item) => item.dataset === purgeDataset);
                        if (policy) void archive(policy, true, retentionPreview);
                      }}
                    >
                      Archive and purge records
                    </Button>
                    <Button
                      disabled={busy}
                      onClick={() => {
                        setPurgeDataset(null);
                        setPurgeConfirmation('');
                      }}
                    >
                      Cancel
                    </Button>
                  </div>
                </div>
              </Alert>
            ) : (
              <Button
                variant="danger"
                disabled={busy}
                onClick={() => {
                  setPurgeDataset(retentionPreview.dataset);
                  setPurgeConfirmation('');
                }}
              >
                Purge expired records…
              </Button>
            )}
          </div>
        )}
      </Card>
      <Card title="Add a retention policy">
        {policies ? (
          (() => {
            const available = RETENTION_DATASETS.filter(
              (dataset) => !policies.some((policy) => policy.dataset === dataset)
            );
            if (available.length === 0) {
              return <p className="cc-empty">All supported retention policies are configured.</p>;
            }
            const selectedDataset = available.includes(newDataset) ? newDataset : available[0];
            return (
              <div className="cfg-form">
                <Field label="Dataset">
                  <select
                    aria-label="New retention dataset"
                    value={selectedDataset}
                    onChange={(event) => setNewDataset(event.target.value)}
                  >
                    {available.map((dataset) => (
                      <option key={dataset} value={dataset}>
                        {datasetLabel(dataset)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Retain for (days)" hint="At least 30 days are required.">
                  <input
                    aria-label="New retention days"
                    type="number"
                    min={30}
                    value={newRetainDays}
                    onChange={(event) => setNewRetainDays(Number(event.target.value))}
                  />
                </Field>
                <Field
                  label="Archive before purge"
                  hint="When enabled, each purge writes an archive before removing active records."
                >
                  <input
                    aria-label="Archive before purge for new policy"
                    type="checkbox"
                    checked={newArchiveBeforePurge}
                    onChange={(event) => setNewArchiveBeforePurge(event.target.checked)}
                  />
                </Field>
                <Button
                  variant="primary"
                  disabled={busy || newRetainDays < 30}
                  onClick={() => void createPolicy()}
                >
                  Add retention policy
                </Button>
              </div>
            );
          })()
        ) : (
          <SkeletonRows rows={2} label="Loading available retention datasets" />
        )}
      </Card>
      <Card title="History">
        <Toolbar count={`${runTotal} matching runs`}>
          <FilterField label="Search">
            <input
              className="grow"
              type="search"
              aria-label="Search retention runs"
              placeholder="Search run, archive, error, or operator"
              value={runQuery}
              maxLength={255}
              onChange={(event) => {
                setRunQuery(event.target.value);
                setRunPage(1);
              }}
            />
          </FilterField>
          <FilterField label="Dataset">
            <select
              aria-label="Filter retention runs by dataset"
              value={runDataset}
              onChange={(event) => {
                setRunDataset(event.target.value);
                setRunPage(1);
              }}
            >
              <option value="">All datasets</option>
              {(policies ?? []).map((policy) => (
                <option key={policy.dataset} value={policy.dataset}>
                  {datasetLabel(policy.dataset)}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Status">
            <select
              aria-label="Filter retention runs by status"
              value={runStatus}
              onChange={(event) => {
                setRunStatus(event.target.value);
                setRunPage(1);
              }}
            >
              <option value="">All statuses</option>
              <option value="Succeeded">Succeeded</option>
              <option value="Failed">Failed</option>
            </select>
          </FilterField>
        </Toolbar>
        {runsNotice && (
          <Alert tone="warning" onDismiss={() => setRunsNotice(null)}>
            {runsNotice}
          </Alert>
        )}
        {runsLoading ? (
          <SkeletonRows rows={3} label="Loading retention run history" />
        ) : runTotal === 0 ? (
          <p className="cc-empty">
            {runQuery.trim() || runDataset || runStatus
              ? 'No retention runs match these filters.'
              : 'No retention runs yet.'}
          </p>
        ) : (
          <DataTable
            columns={[
              {
                key: 'dataset',
                header: 'Dataset',
                primary: true,
                render: (r) => datasetLabel(r.dataset),
                csvValue: (r) => datasetLabel(r.dataset),
              },
              {
                key: 'status',
                header: 'Status',
                render: (r) => r.status,
                csvValue: (r) => r.status,
              },
              {
                key: 'eligible',
                header: 'Eligible',
                numeric: true,
                render: (r) => r.eligible_records,
                csvValue: (r) => r.eligible_records,
              },
              {
                key: 'archived',
                header: 'Archived',
                numeric: true,
                render: (r) => r.archived_records,
                csvValue: (r) => r.archived_records,
              },
              {
                key: 'purged',
                header: 'Purged',
                numeric: true,
                render: (r) => r.purged_records,
                csvValue: (r) => r.purged_records,
              },
              {
                key: 'archive',
                header: 'Archive',
                render: (r) => r.archive_location || '—',
                csvValue: (r) => r.archive_location || '—',
              },
              {
                key: 'hash',
                header: 'Archive hash',
                render: (r) =>
                  r.archive_hash ? (
                    <code title={r.archive_hash}>{r.archive_hash.slice(0, 12)}…</code>
                  ) : (
                    '—'
                  ),
                csvValue: (r) => r.archive_hash || '—',
              },
              {
                key: 'error',
                header: 'Run detail',
                render: (r) =>
                  r.error ? (
                    <span title={r.error}>
                      {r.error.length > 140 ? `${r.error.slice(0, 140)}…` : r.error}
                    </span>
                  ) : (
                    'Completed'
                  ),
                csvValue: (r) => r.error || 'Completed',
              },
              {
                key: 'operator',
                header: 'Performed by',
                render: (r) => r.performed_by,
                csvValue: (r) => r.performed_by,
              },
              {
                key: 'when',
                header: 'When',
                nowrap: true,
                render: (r) => formatDateTime(r.created_at),
                csvValue: (r) => r.created_at,
              },
            ]}
            rows={runs}
            rowKey={(r) => String(r.id)}
            csvFileName="retention-runs-visible.csv"
            footer={
              <Pager
                page={runPage}
                pages={runPages}
                total={runTotal}
                pageSize={runPageSize}
                pageSizes={[25, 50, 100, 200]}
                onPage={setRunPage}
                onPageSize={(size) => {
                  setRunPageSize(size);
                  setRunPage(1);
                }}
              />
            }
          />
        )}
      </Card>
    </SettingsSection>
  );
}
