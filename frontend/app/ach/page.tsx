'use client';

import { formatBusinessDate } from '@/lib/preferences';
import { statusLabel } from '@/lib/humanize';
import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api, money } from '@/lib/api';
import { useMe } from '@/components/MeProvider';
import { StoreSelect } from '@/components/StoreSelect';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  FilterField,
  MetricGrid,
  MetricTile,
  Modal,
  PageHeader,
  Tabs,
  Toolbar,
} from '@/components/ui';

type RecordType = 'Bank' | 'Store';
interface Adjustment {
  id: string;
  record_type: RecordType;
  store_id: string | null;
  bank_id: string;
  account_reference: string;
  business_date: string;
  currency: string;
  adjustment_amount: string;
  note: string;
  status: 'Active' | 'Reversed';
  created_by: string;
  created_at: string;
}
interface AdjustmentPage {
  items: Adjustment[];
  has_more: boolean;
}
interface SettlementRow {
  bank_id: string;
  store_id: string | null;
  account_reference: string;
  currency: string;
  net_adjustment: string | number;
  active_adjustments: number;
}
interface TransferPreview {
  settlement_date: string;
  transfer_file_created: false;
  file_blockers: string[];
  items: Array<{
    store_id: string;
    store_day_status: string;
    audit_status: string | null;
    ingest_state: string;
    eligible_for_review: boolean;
    blockers: string[];
    estimated_deposit?: string | number | null;
    estimate_currency?: string | null;
    estimate_version?: number | null;
    estimate_rationale?: string | null;
    today_estimated_adjustment?: string | number | null;
    transfer_amount?: string | number | null;
    transfer_amount_status?: string;
    store_adjustments?: Array<{ currency: string; amount: string | number }>;
  }>;
}

const today = () => new Date().toISOString().slice(0, 10);
const PAGE_SIZE = 100;
const day = (value: string) => formatBusinessDate(value, { dateStyle: 'medium' });
const errorDetail = (e: unknown, fallback: string) =>
  (e as { response?: { data?: { detail?: string } } }).response?.data?.detail || fallback;

/** Net amounts per currency, e.g. "$25.50, €10.00". */
function netByCurrency(rows: SettlementRow[]) {
  const totals = new Map<string, number>();
  for (const row of rows)
    totals.set(row.currency, (totals.get(row.currency) ?? 0) + Number(row.net_adjustment));
  return [...totals].map(([cur, total]) => money(total, cur)).join(', ') || '—';
}

export default function ACHPage() {
  const { me } = useMe();
  const [initialQuery] = useState(() => {
    const query =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search);
    return {
      recordType: query?.get('record_type') === 'Store' ? ('Store' as const) : ('Bank' as const),
      store: query?.get('store_id') ?? '',
      filterDate: query?.get('business_date') ?? today(),
      filterBank: query?.get('bank_id') ?? '',
    };
  });
  const [view, setView] = useState<'adjustments' | 'readiness'>('adjustments');
  const [recordType, setRecordType] = useState<RecordType>(initialQuery.recordType);
  const [filterStore, setFilterStore] = useState(initialQuery.store);
  const [filterBank, setFilterBank] = useState(initialQuery.filterBank);
  const [filterDate, setFilterDate] = useState(initialQuery.filterDate);
  const [filterStatus, setFilterStatus] = useState<'' | 'Active' | 'Reversed'>('');
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState<AdjustmentPage | null>(null);
  const [settlementRows, setSettlementRows] = useState<SettlementRow[]>([]);
  const [settlementDate, setSettlementDate] = useState('');
  const [transferPreview, setTransferPreview] = useState<TransferPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  // Add / edit adjustment (one shared form)
  const [formMode, setFormMode] = useState<'add' | 'edit' | null>(null);
  const [editTarget, setEditTarget] = useState<Adjustment | null>(null);
  const [store, setStore] = useState('');
  const [bank, setBank] = useState('');
  const [account, setAccount] = useState('');
  const [businessDate, setBusinessDate] = useState(initialQuery.filterDate);
  const [currency, setCurrency] = useState('USD');
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [formError, setFormError] = useState('');

  // Reverse / delete
  const [reverseTarget, setReverseTarget] = useState<Adjustment | null>(null);
  const [reverseReason, setReverseReason] = useState('');
  const [reverseError, setReverseError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<Adjustment | null>(null);
  const [deleteReason, setDeleteReason] = useState('');
  const [deleteError, setDeleteError] = useState('');

  // Next-day deposit estimate
  const [estimateOpen, setEstimateOpen] = useState(false);
  const [estimateStore, setEstimateStore] = useState('');
  const [estimateAmount, setEstimateAmount] = useState('');
  const [todayEstimateAdjustment, setTodayEstimateAdjustment] = useState('');
  const [estimateCurrency, setEstimateCurrency] = useState('USD');
  const [estimateRationale, setEstimateRationale] = useState('');
  const [estimateError, setEstimateError] = useState('');

  const canWrite = me?.role === 'admin' || me?.role === 'finance';

  const load = useCallback(
    async (nextOffset = 0) => {
      setBusy(true);
      const scope = {
        record_type: recordType,
        store_id: recordType === 'Store' ? filterStore || undefined : undefined,
        bank_id: recordType === 'Bank' ? filterBank || undefined : undefined,
        business_date: filterDate || undefined,
      };
      try {
        const [adjustments, summary, preview] = await Promise.all([
          api.get<AdjustmentPage>('/api/ach/adjustments', {
            params: { ...scope, status: filterStatus || undefined, skip: nextOffset, limit: PAGE_SIZE },
          }),
          filterDate
            ? api.get<{ settlement_date: string; items: SettlementRow[] }>(
                '/api/ach/settlement-summary',
                { params: scope }
              )
            : Promise.resolve({ data: { settlement_date: '', items: [] as SettlementRow[] } }),
          filterDate
            ? api.get<TransferPreview>('/api/ach/transfer-readiness', {
                params: { business_date: filterDate, store_id: scope.store_id },
              })
            : Promise.resolve({ data: null }),
        ]);
        setResult(adjustments.data);
        setSettlementRows(summary.data.items);
        setSettlementDate(summary.data.settlement_date);
        setTransferPreview(preview.data);
        setOffset(nextOffset);
        setError('');
      } catch (e: unknown) {
        setError(errorDetail(e, 'ACH data could not be loaded.'));
        setResult(null);
        setSettlementRows([]);
        setTransferPreview(null);
      } finally {
        setBusy(false);
      }
    },
    [filterBank, filterDate, filterStatus, filterStore, recordType]
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  function startAdd() {
    setBank(recordType === 'Bank' ? filterBank : '');
    setAccount('');
    setStore(recordType === 'Store' ? filterStore : '');
    setBusinessDate(filterDate || today());
    setCurrency('USD');
    setAmount('');
    setNote('');
    setFormError('');
    setMessage('');
    setEditTarget(null);
    setFormMode('add');
  }

  function startEdit(row: Adjustment) {
    setEditTarget(row);
    setBank(row.bank_id);
    setAccount(row.account_reference);
    setStore(row.store_id || '');
    setBusinessDate(row.business_date);
    setCurrency(row.currency);
    setAmount(row.adjustment_amount);
    setNote(row.note);
    setFormError('');
    setMessage('');
    setFormMode('edit');
  }

  async function submitAdjustment(event: FormEvent) {
    event.preventDefault();
    const type = formMode === 'edit' && editTarget ? editTarget.record_type : recordType;
    const payload = {
      record_type: type,
      store_id: type === 'Store' ? store : null,
      bank_id: bank.trim(),
      account_reference: account.trim(),
      business_date: businessDate,
      currency,
      adjustment_amount: amount,
      note: note.trim(),
    };
    setBusy(true);
    setFormError('');
    try {
      if (formMode === 'edit' && editTarget) {
        await api.put(`/api/ach/adjustments/${encodeURIComponent(editTarget.id)}`, payload);
        setMessage('Adjustment updated. The change is recorded in the audit history.');
      } else {
        await api.post('/api/ach/adjustments', payload);
        setMessage(`${recordType} ACH adjustment recorded.`);
      }
      setFormMode(null);
      setEditTarget(null);
      await load(0);
    } catch (e: unknown) {
      setFormError(
        errorDetail(e, formMode === 'edit' ? 'The adjustment could not be updated.' : 'The adjustment could not be saved.')
      );
    } finally {
      setBusy(false);
    }
  }

  async function reverse() {
    if (!reverseTarget || reverseReason.trim().length < 3) return;
    setBusy(true);
    setReverseError('');
    try {
      await api.post(`/api/ach/adjustments/${encodeURIComponent(reverseTarget.id)}/reverse`, null, {
        params: { reason: reverseReason.trim() },
      });
      setReverseTarget(null);
      setReverseReason('');
      setMessage('ACH adjustment reversed and retained in the audit history.');
      await load(offset);
    } catch (e: unknown) {
      setReverseError(errorDetail(e, 'The adjustment could not be reversed.'));
    } finally {
      setBusy(false);
    }
  }

  async function deleteAdjustment() {
    if (!deleteTarget || deleteReason.trim().length < 3) return;
    setBusy(true);
    setDeleteError('');
    try {
      await api.delete(`/api/ach/adjustments/${encodeURIComponent(deleteTarget.id)}`, {
        params: { reason: deleteReason.trim() },
      });
      setDeleteTarget(null);
      setDeleteReason('');
      setMessage('ACH adjustment deleted and retained in the audit history.');
      await load(0);
    } catch (e: unknown) {
      setDeleteError(errorDetail(e, 'The adjustment could not be deleted.'));
    } finally {
      setBusy(false);
    }
  }

  async function saveEstimate(event: FormEvent) {
    event.preventDefault();
    if (!estimateStore || !filterDate || !estimateAmount || todayEstimateAdjustment === '') return;
    setBusy(true);
    setEstimateError('');
    try {
      await api.post('/api/ach/estimates', {
        store_id: estimateStore,
        business_date: filterDate,
        currency: estimateCurrency,
        estimated_deposit: estimateAmount,
        today_estimated_adjustment: todayEstimateAdjustment,
        rationale: estimateRationale.trim(),
      });
      setMessage('Next-day deposit estimate recorded with audit history.');
      setEstimateOpen(false);
      setEstimateAmount('');
      setTodayEstimateAdjustment('');
      setEstimateRationale('');
      await load(0);
    } catch (e: unknown) {
      setEstimateError(errorDetail(e, 'The estimate could not be saved.'));
    } finally {
      setBusy(false);
    }
  }

  const closeForm = useCallback(() => {
    if (!busy) {
      setFormMode(null);
      setEditTarget(null);
    }
  }, [busy]);
  const closeReverse = useCallback(() => {
    if (!busy) {
      setReverseTarget(null);
      setReverseReason('');
      setReverseError('');
    }
  }, [busy]);
  const closeDelete = useCallback(() => {
    if (!busy) {
      setDeleteTarget(null);
      setDeleteReason('');
      setDeleteError('');
    }
  }, [busy]);
  const closeEstimate = useCallback(() => {
    if (!busy) setEstimateOpen(false);
  }, [busy]);

  const formType = formMode === 'edit' && editTarget ? editTarget.record_type : recordType;
  const eligible = transferPreview?.items.filter((item) => item.eligible_for_review).length ?? 0;
  const held = (transferPreview?.items.length ?? 0) - eligible;
  const filtersActive = Boolean(
    (recordType === 'Store' ? filterStore : filterBank) || filterStatus
  );
  const activeEntries = settlementRows.reduce((sum, row) => sum + row.active_adjustments, 0);

  return (
    <main className="page-container">
      <PageHeader
        title="ACH Maintenance"
        subtitle="Manage next-day bank and store deposit adjustments and check transfer readiness. Every change is kept in the audit trail."
        actions={
          canWrite ? (
            view === 'adjustments' ? (
              <Button variant="primary" onClick={startAdd}>
                Add adjustment
              </Button>
            ) : (
              <Button
                variant="primary"
                onClick={() => {
                  setEstimateError('');
                  setEstimateOpen(true);
                }}
              >
                Record estimate
              </Button>
            )
          ) : undefined
        }
      />
      <Tabs
        value={view === 'readiness' ? 'Readiness' : recordType}
        onChange={(value) => {
          if (value === 'Readiness') setView('readiness');
          else {
            setView('adjustments');
            setRecordType(value as RecordType);
            setOffset(0);
          }
        }}
        items={[
          { id: 'Bank', label: 'Bank ACH' },
          { id: 'Store', label: 'Store ACH' },
          { id: 'Readiness', label: 'Transfer readiness' },
        ]}
      />
      {error && <Alert tone="error">{error}</Alert>}
      {message && (
        <Alert tone="success" onDismiss={() => setMessage('')}>
          {message}
        </Alert>
      )}

      <Toolbar
        label="ACH filters"
        canClear={filtersActive}
        onClear={() => {
          setFilterStore('');
          setFilterBank('');
          setFilterStatus('');
          setOffset(0);
        }}
        count={
          filterDate && settlementDate
            ? `Business day ${day(filterDate)} · settles ${day(settlementDate)}`
            : undefined
        }
      >
        <FilterField label="Business day">
          <input
            type="date"
            value={filterDate}
            onChange={(event) => {
              setFilterDate(event.target.value);
              setOffset(0);
            }}
          />
        </FilterField>
        {view === 'adjustments' && recordType === 'Store' && (
          <FilterField label="Store">
            <StoreSelect
              value={filterStore}
              onChange={(value) => {
                setFilterStore(value);
                setOffset(0);
              }}
              emptyLabel="All stores"
            />
          </FilterField>
        )}
        {view === 'adjustments' && recordType === 'Bank' && (
          <FilterField label="Bank ID">
            <input
              value={filterBank}
              maxLength={50}
              placeholder="All banks"
              onChange={(event) => {
                setFilterBank(event.target.value);
                setOffset(0);
              }}
            />
          </FilterField>
        )}
        {view === 'adjustments' && (
          <FilterField label="Status">
            <select
              value={filterStatus}
              onChange={(event) => {
                setFilterStatus(event.target.value as '' | 'Active' | 'Reversed');
                setOffset(0);
              }}
            >
              <option value="">All statuses</option>
              <option value="Active">Active</option>
              <option value="Reversed">Reversed</option>
            </select>
          </FilterField>
        )}
        <Button size="sm" disabled={busy} onClick={() => void load(0)}>
          Refresh
        </Button>
      </Toolbar>

      {view === 'adjustments' && (
        <>
          {filterDate && (
            <MetricGrid>
              <MetricTile label="Net manual adjustment" value={netByCurrency(settlementRows)} />
              <MetricTile label="Active entries" value={activeEntries} />
              <MetricTile
                label="Settlement date"
                value={settlementDate ? day(settlementDate) : '—'}
              />
            </MetricGrid>
          )}

          {filterDate && (
            <Card>
              <section aria-label="Next-day settlement summary">
                <h2>Next-day settlement summary</h2>
                <p className="hint">
                  Active adjustments only. This is the manual adjustment amount, not the full
                  transfer.
                </p>
                {settlementRows.length ? (
                  <div className="table-container">
                    <table className="data-table">
                      <thead>
                        <tr>
                          {recordType === 'Store' && <th>Store</th>}
                          <th>Bank</th>
                          <th>Account number</th>
                          <th>Currency</th>
                          <th className="num">Net adjustment</th>
                          <th className="num">Entries</th>
                        </tr>
                      </thead>
                      <tbody>
                        {settlementRows.map((row) => (
                          <tr
                            key={`${row.store_id ?? ''}:${row.bank_id}:${row.account_reference ?? ''}:${row.currency}`}
                          >
                            {recordType === 'Store' && <td>{row.store_id}</td>}
                            <td>
                              {recordType === 'Store' ? (
                                <a
                                  href={`/ach?record_type=Bank&business_date=${encodeURIComponent(filterDate)}&bank_id=${encodeURIComponent(row.bank_id)}`}
                                >
                                  {row.bank_id}
                                </a>
                              ) : (
                                row.bank_id
                              )}
                            </td>
                            <td>{row.account_reference}</td>
                            <td>{row.currency}</td>
                            <td className="num">{money(row.net_adjustment, row.currency)}</td>
                            <td className="num">{row.active_adjustments}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="cc-empty">No active adjustments for this business day.</p>
                )}
              </section>
            </Card>
          )}

          <Card>
            <h2>{recordType} ACH adjustments</h2>
            <p className="hint" style={{ marginBottom: 12 }}>
              Active adjustments affect the next-day transfer. Reversed entries stay visible for
              audit.
            </p>
            {busy && !result ? (
              <p role="status">Loading adjustments…</p>
            ) : result?.items.length ? (
              <>
                <div className="table-container">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Business day</th>
                        {recordType === 'Store' && <th>Store</th>}
                        <th>Bank</th>
                        <th>Account number</th>
                        <th className="num">Adjustment</th>
                        <th>Reason</th>
                        <th>Status</th>
                        <th>Entered by</th>
                        {canWrite && <th>Actions</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {result.items.map((row) => (
                        <tr key={row.id}>
                          <td>{day(row.business_date)}</td>
                          {recordType === 'Store' && <td>{row.store_id}</td>}
                          <td>
                            {recordType === 'Store' ? (
                              <a
                                href={`/ach?record_type=Bank&business_date=${encodeURIComponent(row.business_date)}&bank_id=${encodeURIComponent(row.bank_id)}`}
                              >
                                Bank details · {row.bank_id}
                              </a>
                            ) : (
                              row.bank_id
                            )}
                          </td>
                          <td>{row.account_reference || '—'}</td>
                          <td className="num">{money(row.adjustment_amount, row.currency)}</td>
                          <td>{row.note}</td>
                          <td>
                            <Badge size="sm" variant={row.status === 'Active' ? 'success' : 'secondary'}>
                              {statusLabel(String(row.status))}
                            </Badge>
                          </td>
                          <td>{row.created_by}</td>
                          {canWrite && (
                            <td>
                              {row.status === 'Active' ? (
                                <div className="toolbar">
                                  <Button size="sm" disabled={busy} onClick={() => startEdit(row)}>
                                    Edit
                                  </Button>
                                  <Button
                                    size="sm"
                                    disabled={busy}
                                    onClick={() => {
                                      setReverseTarget(row);
                                      setReverseReason('');
                                      setReverseError('');
                                      setMessage('');
                                    }}
                                  >
                                    Reverse
                                  </Button>
                                  <Button
                                    size="sm"
                                    disabled={busy}
                                    onClick={() => {
                                      setDeleteTarget(row);
                                      setDeleteReason('');
                                      setDeleteError('');
                                      setMessage('');
                                    }}
                                  >
                                    Delete
                                  </Button>
                                </div>
                              ) : (
                                '—'
                              )}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="ac-pager">
                  <span>
                    Showing {offset + 1}–{offset + result.items.length}
                    {result.has_more ? '+' : ''}
                  </span>
                  <span className="ac-spacer" />
                  <Button
                    size="sm"
                    disabled={busy || offset === 0}
                    onClick={() => void load(Math.max(0, offset - PAGE_SIZE))}
                  >
                    Previous
                  </Button>
                  <Button
                    size="sm"
                    disabled={busy || !result.has_more}
                    onClick={() => void load(offset + PAGE_SIZE)}
                  >
                    Next
                  </Button>
                </div>
              </>
            ) : (
              <EmptyState title={`No ${recordType.toLowerCase()} ACH adjustments match these filters.`}>
                {canWrite
                  ? 'Change the filters, or use Add adjustment to record one.'
                  : 'Change the filters to see other entries.'}
              </EmptyState>
            )}
          </Card>
        </>
      )}

      {view === 'readiness' && (
        <>
          {transferPreview && (
            <MetricGrid>
              <MetricTile label="Store Days" value={transferPreview.items.length} />
              <MetricTile label="Eligible for review" value={eligible} />
              <MetricTile label="Held" value={held} />
            </MetricGrid>
          )}
          {!!transferPreview?.file_blockers.length && (
            <Alert tone="warning">
              <strong>
                {transferPreview.file_blockers.length === 1
                  ? 'One setup item blocks transfer file generation'
                  : `${transferPreview.file_blockers.length} setup items block transfer file generation`}
              </strong>
              <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                {transferPreview.file_blockers.map((blocker) => (
                  <li key={blocker}>{blocker}</li>
                ))}
              </ul>
            </Alert>
          )}
          <Card>
            <h2>ACH transfer readiness</h2>
            <p className="hint">
              {transferPreview
                ? `Settlement date ${day(transferPreview.settlement_date)}. `
                : ''}
              No transfer file is generated by this preview.
            </p>
            {transferPreview?.items.length ? (
              <div className="table-container">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Store</th>
                      <th>Store Day</th>
                      <th>Sales audit state</th>
                      <th>Ingest</th>
                      <th className="num">Next-day estimate</th>
                      <th className="num">Today estimate adjustment</th>
                      <th className="num">Manual adjustments</th>
                      <th className="num">Transfer amount</th>
                      <th>Review</th>
                    </tr>
                  </thead>
                  <tbody>
                    {transferPreview.items.map((item) => {
                      const cur = item.estimate_currency || 'USD';
                      return (
                        <tr key={item.store_id}>
                          <td>{item.store_id}</td>
                          <td>{statusLabel(item.store_day_status)}</td>
                          <td>{item.audit_status ? statusLabel(item.audit_status) : '—'}</td>
                          <td>{statusLabel(item.ingest_state)}</td>
                          <td className="num">
                            {item.estimated_deposit == null ? 'Missing' : money(item.estimated_deposit, cur)}
                          </td>
                          <td className="num">
                            {item.today_estimated_adjustment == null
                              ? 'Missing'
                              : money(item.today_estimated_adjustment, cur)}
                          </td>
                          <td className="num">
                            {(item.store_adjustments || [])
                              .map((adj) => money(adj.amount, adj.currency))
                              .join(', ') || '—'}
                          </td>
                          <td className="num">
                            {item.transfer_amount == null
                              ? item.transfer_amount_status || 'Unavailable'
                              : money(item.transfer_amount, cur)}
                          </td>
                          <td>
                            <Badge size="sm" variant={item.eligible_for_review ? 'success' : 'warning'}>
                              {item.eligible_for_review ? 'Eligible' : item.blockers.join('; ') || 'Held'}
                            </Badge>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <EmptyState title="No Store Days found for this business day.">
                Pick another business day to check readiness.
              </EmptyState>
            )}
          </Card>
        </>
      )}

      {formMode && (
        <Modal
          title={`${formMode === 'edit' ? 'Edit' : 'Add'} ${formType.toLowerCase()} ACH adjustment`}
          onClose={closeForm}
          footer={
            <>
              <Button disabled={busy} onClick={closeForm}>
                Cancel
              </Button>
              <Button
                variant="primary"
                type="submit"
                form="ach-adjustment-form"
                disabled={
                  busy ||
                  !bank.trim() ||
                  !account.trim() ||
                  !amount ||
                  !note.trim() ||
                  (formType === 'Store' && !store)
                }
              >
                {formMode === 'edit' ? 'Save changes' : 'Record adjustment'}
              </Button>
            </>
          }
        >
          <p className="hint">
            Enter the bank account number and the next-day manual adjustment. Use a negative amount
            to reduce the transfer.
          </p>
          {formError && <Alert tone="error">{formError}</Alert>}
          <form id="ach-adjustment-form" onSubmit={(event) => void submitAdjustment(event)} className="profile-form">
            {formType === 'Store' && <StoreSelect value={store} onChange={setStore} />}
            <label className="field">
              <span>Bank ID</span>
              <input required maxLength={50} value={bank} onChange={(event) => setBank(event.target.value)} />
            </label>
            <label className="field">
              <span>Bank account number</span>
              <input required maxLength={100} value={account} onChange={(event) => setAccount(event.target.value)} />
            </label>
            <label className="field">
              <span>Business day</span>
              <input required type="date" value={businessDate} onChange={(event) => setBusinessDate(event.target.value)} />
            </label>
            <label className="field">
              <span>Currency</span>
              <input required minLength={3} maxLength={3} value={currency} onChange={(event) => setCurrency(event.target.value.toUpperCase())} />
            </label>
            <label className="field">
              <span>Next-day adjustment</span>
              <input required type="number" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} />
            </label>
            <label className="field">
              <span>Reason</span>
              <input required maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
            </label>
          </form>
        </Modal>
      )}

      {estimateOpen && (
        <Modal
          title="Record next-day deposit estimate"
          onClose={closeEstimate}
          footer={
            <>
              <Button disabled={busy} onClick={closeEstimate}>
                Cancel
              </Button>
              <Button
                variant="primary"
                type="submit"
                form="ach-estimate-form"
                disabled={
                  busy ||
                  !filterDate ||
                  !estimateStore ||
                  !estimateAmount ||
                  todayEstimateAdjustment === '' ||
                  estimateRationale.trim().length < 3
                }
              >
                Save estimate
              </Button>
            </>
          }
        >
          <p className="hint">
            For business day {filterDate ? day(filterDate) : '—'}. This Finance estimate is
            versioned and audited. It does not create or release a transfer file.
          </p>
          {estimateError && <Alert tone="error">{estimateError}</Alert>}
          <form id="ach-estimate-form" onSubmit={(event) => void saveEstimate(event)} className="profile-form">
            <StoreSelect label="Estimate store" value={estimateStore} onChange={setEstimateStore} />
            <label className="field">
              <span>Next-day estimated deposit</span>
              <input type="number" min="0" step="0.01" value={estimateAmount} onChange={(event) => setEstimateAmount(event.target.value)} required />
            </label>
            <label className="field">
              <span>Today estimated-deposit adjustment</span>
              <input type="number" step="0.01" value={todayEstimateAdjustment} onChange={(event) => setTodayEstimateAdjustment(event.target.value)} required />
            </label>
            <label className="field">
              <span>Currency</span>
              <input value={estimateCurrency} minLength={3} maxLength={3} onChange={(event) => setEstimateCurrency(event.target.value.toUpperCase())} required />
            </label>
            <label className="field">
              <span>Rationale</span>
              <input value={estimateRationale} maxLength={500} onChange={(event) => setEstimateRationale(event.target.value)} required />
            </label>
          </form>
        </Modal>
      )}

      {deleteTarget && (
        <Modal
          title={`Delete ${deleteTarget.record_type} ACH adjustment`}
          onClose={closeDelete}
          footer={
            <>
              <Button disabled={busy} onClick={closeDelete}>
                Cancel
              </Button>
              <Button
                variant="danger"
                disabled={busy || deleteReason.trim().length < 3}
                onClick={() => void deleteAdjustment()}
              >
                {busy ? 'Deleting…' : 'Confirm deletion'}
              </Button>
            </>
          }
        >
          <p>
            Delete the <strong>{money(deleteTarget.adjustment_amount, deleteTarget.currency)}</strong>{' '}
            adjustment for {day(deleteTarget.business_date)}? It is removed from the active summary
            and stays in the audit history.
          </p>
          <label className="field">
            <span>Reason for deletion</span>
            <textarea
              autoFocus
              required
              maxLength={500}
              value={deleteReason}
              onChange={(event) => setDeleteReason(event.target.value)}
            />
          </label>
          <p className="hint">Enter at least three characters. This reason is recorded in the audit trail.</p>
          {deleteError && <Alert tone="error">{deleteError}</Alert>}
        </Modal>
      )}

      {reverseTarget && (
        <Modal
          title="Reverse ACH adjustment"
          onClose={closeReverse}
          footer={
            <>
              <Button disabled={busy} onClick={closeReverse}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={busy || reverseReason.trim().length < 3}
                onClick={() => void reverse()}
              >
                {busy ? 'Reversing…' : 'Confirm reversal'}
              </Button>
            </>
          }
        >
          <p>
            This removes <strong>{money(reverseTarget.adjustment_amount, reverseTarget.currency)}</strong>{' '}
            from the active settlement summary. The adjustment stays in the audit history.
          </p>
          <label className="field">
            <span>Reason for reversal</span>
            <textarea
              autoFocus
              required
              maxLength={500}
              value={reverseReason}
              onChange={(event) => setReverseReason(event.target.value)}
              aria-describedby="ach-reverse-reason-hint"
            />
          </label>
          <p id="ach-reverse-reason-hint" className="hint">
            Enter at least three characters. This reason is recorded in the audit trail.
          </p>
          {reverseError && <Alert tone="error">{reverseError}</Alert>}
        </Modal>
      )}
    </main>
  );
}
