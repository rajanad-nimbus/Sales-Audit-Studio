'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, caseMoney } from '@/lib/api';
import { apiError } from '@/lib/storeDays';
import { useMe } from '@/components/MeProvider';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  FilterField,
  MetricGrid,
  MetricTile,
  PageHeader,
  PageNav,
  Tabs,
  Toolbar,
} from '@/components/ui';
import type { Column } from '@/components/ui';
import { StoreSelect } from '@/components/StoreSelect';
import { LookupSelect } from '@/components/LookupSelect';
import { OverShortReport } from '@/components/OverShortReport';
import { VoucherLedger } from '@/components/VoucherLedger';
type Cash = {
  id: string;
  store_id: string;
  business_date: string;
  currency?: string | null;
  register_id: string | null;
  cashier_id: string | null;
  tender_type: string;
  declared_cash: string;
  paid_out: string;
  safe_drop: string;
  expected_amount: string | null;
  variance_amount: string | null;
  status: string;
};
type Position = {
  currency: string | null;
  declarations: number;
  expected_amount: string;
  accounted_amount: string;
  variance_amount: string | null; // positive = short, negative = over
  to_bank_amount: string;
  banked_amount: string;
  left_to_bank_amount: string;
};
type Deposit = {
  id: string;
  store_id: string;
  business_date: string;
  currency?: string | null;
  deposit_reference: string;
  bank_account: string | null;
  deposited_amount: string;
  expected_amount: string | null;
  variance_amount: string | null;
  status: string;
};
const validDate = (value: string | null) => {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return '';
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value ? value : '';
};
export default function CashOfficePage() {
  const { me } = useMe();
  const canManageCash = me?.role === 'finance' || me?.role === 'it';
  const [rows, setRows] = useState<Cash[]>([]),
    [deposits, setDeposits] = useState<Deposit[]>([]),
    [controlTotal, setControlTotal] = useState(0),
    [depositTotal, setDepositTotal] = useState(0),
    [notice, setNotice] = useState<string | null>(null);
  const [historyStore, setHistoryStore] = useState('');
  const [historyStart, setHistoryStart] = useState('');
  const [historyEnd, setHistoryEnd] = useState('');
  const [controlsPage, setControlsPage] = useState(1);
  const [depositsPage, setDepositsPage] = useState(1);
  const [historyReady, setHistoryReady] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [submittingCash, setSubmittingCash] = useState(false);
  const [submittingDeposit, setSubmittingDeposit] = useState(false);
  const [controlLoadError, setControlLoadError] = useState<string | null>(null);
  const [depositLoadError, setDepositLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<'cash' | 'reports' | null>(null);
  const [position, setPosition] = useState<Position | null>(null);
  const [positionTick, setPositionTick] = useState(0);
  const historyRequestId = useRef(0);
  const retryRequestIds = useRef({ controls: 0, deposits: 0 });
  const [store, setStore] = useState(''),
    [date, setDate] = useState(new Date().toISOString().slice(0, 10)),
    [register, setRegister] = useState(''),
    [cashier, setCashier] = useState(''),
    [tender, setTender] = useState('Cash'),
    [declared, setDeclared] = useState('0'),
    [paidOut, setPaidOut] = useState('0'),
    [safeDrop, setSafeDrop] = useState('0'),
    [depositRef, setDepositRef] = useState(''),
    [depositAmount, setDepositAmount] = useState('0'),
    [bankAccount, setBankAccount] = useState('');
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setHistoryStore(params.get('cash_store') ?? '');
    const legacyDate = validDate(params.get('cash_date'));
    const restoredStart = validDate(params.get('cash_start')) || legacyDate;
    const restoredEnd = validDate(params.get('cash_end')) || legacyDate;
    setHistoryStart(
      restoredStart && restoredEnd && restoredStart > restoredEnd ? restoredEnd : restoredStart
    );
    setHistoryEnd(
      restoredStart && restoredEnd && restoredStart > restoredEnd ? restoredStart : restoredEnd
    );
    const controls = Number(params.get('cash_controls_page'));
    const deposits = Number(params.get('cash_deposits_page'));
    if (Number.isInteger(controls) && controls > 0 && controls <= 100_000)
      setControlsPage(controls);
    if (Number.isInteger(deposits) && deposits > 0 && deposits <= 100_000)
      setDepositsPage(deposits);
    setHistoryReady(true);
  }, []);
  useEffect(() => {
    if (!historyReady) return;
    const url = new URL(window.location.href);
    const values: Record<string, string> = {
      cash_store: historyStore,
      cash_start: historyStart,
      cash_end: historyEnd,
      cash_controls_page: String(controlsPage),
      cash_deposits_page: String(depositsPage),
    };
    for (const [key, value] of Object.entries(values)) {
      if (value && value !== '1') url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    url.searchParams.delete('cash_date');
    window.history.replaceState(null, '', url);
  }, [historyReady, historyStore, historyStart, historyEnd, controlsPage, depositsPage]);
  useEffect(() => {
    if (!historyReady) return;
  }, [me, historyReady]);
  const load = useCallback(async () => {
    const requestId = ++historyRequestId.current;
    setPositionTick((n) => n + 1);
    setHistoryLoading(true);
    setRows([]);
    setDeposits([]);
    setControlTotal(0);
    setDepositTotal(0);
    setNotice(null);
    setControlLoadError(null);
    setDepositLoadError(null);
    try {
      const filters = {
        store_id: historyStore || undefined,
        start_date: historyStart || undefined,
        end_date: historyEnd || undefined,
      };
      const [controlsResult, depositsResult] = await Promise.allSettled([
        api.get('/api/cash-controls', {
          params: { ...filters, skip: (controlsPage - 1) * 100, limit: 100 },
        }),
        api.get('/api/cash-controls/deposits', {
          params: { ...filters, skip: (depositsPage - 1) * 100, limit: 100 },
        }),
      ]);
      if (requestId !== historyRequestId.current) return;
      if (controlsResult.status === 'fulfilled') {
        setRows(controlsResult.value.data);
        setControlTotal(
          Number(controlsResult.value.headers['x-total-count'] ?? controlsResult.value.data.length)
        );
      } else {
        setControlLoadError('Unable to load cash controls. Try again or check your access.');
      }
      if (depositsResult.status === 'fulfilled') {
        setDeposits(depositsResult.value.data);
        setDepositTotal(
          Number(depositsResult.value.headers['x-total-count'] ?? depositsResult.value.data.length)
        );
      } else {
        setDepositLoadError('Unable to load banked deposits. Try again or check your access.');
      }
    } catch {
      if (requestId !== historyRequestId.current) return;
      setControlLoadError('Unable to load cash controls. Try again or check your access.');
      setDepositLoadError('Unable to load banked deposits. Try again or check your access.');
    } finally {
      if (requestId === historyRequestId.current) setHistoryLoading(false);
    }
  }, [historyStore, historyStart, historyEnd, controlsPage, depositsPage]);
  useEffect(() => {
    if (!canManageCash || !store || !date) {
      setPosition(null);
      return;
    }
    let live = true;
    api
      .get<Position>('/api/cash-controls/position', {
        params: { store_id: store, business_date: date },
      })
      .then((r) => live && setPosition(r.data))
      .catch(() => live && setPosition(null));
    return () => {
      live = false;
    };
  }, [canManageCash, store, date, positionTick]);
  const retryHistory = async (kind: 'controls' | 'deposits') => {
    const requestId = historyRequestId.current;
    const retryId = ++retryRequestIds.current[kind];
    const path = kind === 'controls' ? '/api/cash-controls' : '/api/cash-controls/deposits';
    const page = kind === 'controls' ? controlsPage : depositsPage;
    try {
      const { data, headers } = await api.get(path, {
        params: {
          store_id: historyStore || undefined,
          start_date: historyStart || undefined,
          end_date: historyEnd || undefined,
          skip: (page - 1) * 100,
          limit: 100,
        },
      });
      if (requestId !== historyRequestId.current || retryId !== retryRequestIds.current[kind])
        return;
      if (kind === 'controls') {
        setRows(data);
        setControlTotal(Number(headers['x-total-count'] ?? data.length));
        setControlLoadError(null);
      } else {
        setDeposits(data);
        setDepositTotal(Number(headers['x-total-count'] ?? data.length));
        setDepositLoadError(null);
      }
    } catch {
      if (requestId !== historyRequestId.current || retryId !== retryRequestIds.current[kind])
        return;
      if (kind === 'controls')
        setControlLoadError('Unable to load cash controls. Try again or check your access.');
      else setDepositLoadError('Unable to load banked deposits. Try again or check your access.');
    }
  };
  useEffect(() => {
    if (!historyReady || !canManageCash) return;
    load();
  }, [load, historyReady, canManageCash]);
  const activeTab = canManageCash ? (tab ?? 'cash') : 'reports';
  const needReview = (items: { status: string }[]) =>
    items.filter((i) => i.status !== 'Balanced').length;
  const accounted = (Number(declared) || 0) + (Number(paidOut) || 0) + (Number(safeDrop) || 0);
  const historyFiltered = Boolean(historyStore || historyStart || historyEnd);
  const clearHistoryFilters = () => {
    setHistoryStore('');
    setHistoryStart('');
    setHistoryEnd('');
    setControlsPage(1);
    setDepositsPage(1);
  };
  const copyHistoryLink = async () => {
    try {
      const url = new URL(window.location.href);
      const values: Record<string, string> = {
        cash_store: historyStore,
        cash_start: historyStart,
        cash_end: historyEnd,
        cash_controls_page: String(controlsPage),
        cash_deposits_page: String(depositsPage),
      };
      for (const [key, value] of Object.entries(values)) {
        if (value && value !== '1') url.searchParams.set(key, value);
        else url.searchParams.delete(key);
      }
      url.searchParams.delete('cash_date');
      await navigator.clipboard.writeText(url.toString());
      setNotice('Cash history link copied.');
    } catch {
      setNotice('Could not copy the link. You can copy it from the address bar.');
    }
  };
  const submit = async () => {
    if (submittingCash) return;
    setSubmittingCash(true);
    try {
      const { data } = await api.post('/api/cash-controls', {
        store_id: store,
        business_date: date,
        register_id: register || null,
        cashier_id: cashier || null,
        tender_type: tender,
        declared_cash: declared,
        paid_out: paidOut,
        safe_drop: safeDrop,
      });
      await load();
      setNotice(
        `${data.status}: drawer variance ${caseMoney(data.variance_amount, data.currency)}`
      );
    } catch (e: unknown) {
      setNotice(apiError(e, 'Cash declaration failed'));
    } finally {
      setSubmittingCash(false);
    }
  };
  const recordDeposit = async () => {
    if (submittingDeposit) return;
    setSubmittingDeposit(true);
    try {
      const { data } = await api.post('/api/cash-controls/deposits', {
        store_id: store,
        business_date: date,
        deposit_reference: depositRef,
        deposited_amount: depositAmount,
        bank_account: bankAccount || null,
      });
      setDepositRef('');
      await load();
      setNotice(
        `${data.status}: deposit variance ${caseMoney(data.variance_amount, data.currency)}`
      );
    } catch (e: unknown) {
      setNotice(apiError(e, 'Deposit recording failed'));
    } finally {
      setSubmittingDeposit(false);
    }
  };
  const range = (page: number, count: number, total: number, noun: string) =>
    `Showing ${count ? (page - 1) * 100 + 1 : 0}–${(page - 1) * 100 + count} of ${total} ${noun}.`;
  const amountInput = (value: string, set: (v: string) => void) => (
    <input
      type="number"
      inputMode="decimal"
      min="0"
      step="0.01"
      value={value}
      onChange={(e) => set(e.target.value)}
    />
  );
  const loadError = (message: string, kind: 'controls' | 'deposits') => (
    <Alert
      tone="error"
      action={
        <Button size="sm" onClick={() => void retryHistory(kind)}>
          Retry
        </Button>
      }
    >
      {message}
    </Alert>
  );
  const controlColumns: Column<Cash>[] = [
    {
      key: 'store',
      header: 'Store / date',
      primary: true,
      render: (r) => `${r.store_id} · ${r.business_date}`,
    },
    { key: 'register', header: 'Register', render: (r) => r.register_id || '—' },
    { key: 'tender', header: 'Tender', render: (r) => r.tender_type },
    {
      key: 'expected',
      header: 'Expected',
      numeric: true,
      render: (r) => (r.expected_amount === null ? '—' : caseMoney(r.expected_amount, r.currency)),
    },
    {
      key: 'accounted',
      header: 'Accounted',
      numeric: true,
      render: (r) =>
        caseMoney(Number(r.declared_cash) + Number(r.paid_out) + Number(r.safe_drop), r.currency),
    },
    {
      key: 'variance',
      header: 'Variance',
      numeric: true,
      render: (r) => (r.variance_amount === null ? '—' : caseMoney(r.variance_amount, r.currency)),
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <Badge size="sm" variant={r.status === 'Balanced' ? 'success' : 'warning'}>
          {r.status}
        </Badge>
      ),
    },
  ];
  const depositColumns: Column<Deposit>[] = [
    {
      key: 'store',
      header: 'Store / date',
      primary: true,
      render: (d) => `${d.store_id} · ${d.business_date}`,
    },
    { key: 'ref', header: 'Deposit reference', render: (d) => d.deposit_reference },
    {
      key: 'expected',
      header: 'Expected banked',
      numeric: true,
      render: (d) => (d.expected_amount === null ? '—' : caseMoney(d.expected_amount, d.currency)),
    },
    {
      key: 'deposited',
      header: 'Deposited',
      numeric: true,
      render: (d) => caseMoney(d.deposited_amount, d.currency),
    },
    {
      key: 'variance',
      header: 'Variance',
      numeric: true,
      render: (d) => (d.variance_amount === null ? '—' : caseMoney(d.variance_amount, d.currency)),
    },
    {
      key: 'status',
      header: 'Status',
      render: (d) => (
        <Badge size="sm" variant={d.status === 'Balanced' ? 'success' : 'warning'}>
          {d.status}
        </Badge>
      ),
    },
  ];
  const fmt = (value: string | number) =>
    position?.currency
      ? caseMoney(value, position.currency)
      : Number(value).toLocaleString(undefined, {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        });
  const variance = position?.variance_amount == null ? null : Number(position.variance_amount);
  const positionPanel =
    store && position ? (
      <section
        aria-label="Store day cash position"
        style={{
          borderTop: '1px solid var(--border)',
          marginTop: 'var(--space-md)',
          paddingTop: 'var(--space-md)',
        }}
      >
        <h3 style={{ margin: 0 }}>
          Cash position for {store} · {date}
        </h3>
        {position.declarations === 0 ? (
          <p className="hint">
            No cash declared for this store day yet. Declare cash to see the position.
          </p>
        ) : (
          <>
            <MetricGrid>
              <MetricTile label="POS cash (should have)" value={fmt(position.expected_amount)} />
              <MetricTile label="Accounted for" value={fmt(position.accounted_amount)} />
              <MetricTile
                label={
                  variance === null || variance === 0
                    ? 'Balanced'
                    : variance > 0
                      ? 'Short by'
                      : 'Over by'
                }
                value={fmt(Math.abs(variance ?? 0))}
              />
              <MetricTile label="Left to bank" value={fmt(position.left_to_bank_amount)} />
            </MetricGrid>
            <p className="hint">
              Uses the latest count for each register or cashier, so a recount replaces the earlier
              one. Banked so far: {fmt(position.banked_amount)} of {fmt(position.to_bank_amount)}{' '}
              (declared cash + safe drops).
            </p>
          </>
        )}
      </section>
    ) : null;
  const stepChip = (n: number) => (
    <span
      aria-hidden="true"
      style={{
        display: 'inline-grid',
        placeItems: 'center',
        width: 22,
        height: 22,
        borderRadius: '50%',
        background: 'var(--primary)',
        color: 'var(--on-primary)',
        fontSize: 'var(--text-xs)',
        fontWeight: 600,
        marginRight: 8,
      }}
    >
      {n}
    </span>
  );
  const twoUp: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))',
    gap: 16,
    alignItems: 'start',
  };

  return (
    <main className="page-container">
      <PageHeader
        title="Cash Office"
        subtitle={
          canManageCash
            ? 'Declare cash, record deposits, and review variances.'
            : 'Review cash over/short and voucher balances.'
        }
      />
      {notice && (
        <Alert tone="info" onDismiss={() => setNotice(null)}>
          {notice}
        </Alert>
      )}
      {canManageCash && (
        <Tabs
          value={activeTab}
          onChange={(value) => setTab(value as 'cash' | 'reports')}
          items={[
            { id: 'cash', label: 'Cash & deposits' },
            { id: 'reports', label: 'Over / short & vouchers' },
          ]}
        />
      )}
      {canManageCash && activeTab === 'cash' && (
        <>
          <Card>
            <h2>Enter cash for a store day</h2>
            <p className="hint">
              Both entries below are recorded against this store and business date.
            </p>
            <div className="profile-form">
              <FilterField label="Store">
                <StoreSelect value={store} onChange={setStore} />
              </FilterField>
              <FilterField label="Business date">
                <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
              </FilterField>
            </div>
            {positionPanel}
          </Card>
          <div style={twoUp}>
            <Card>
              <h3>{stepChip(1)}Declare cash</h3>
              <p className="page-sub">
                Compare POS cash tenders with declared cash + paid-outs + safe drops.
              </p>
              <div className="profile-form">
                <FilterField label="Register">
                  <LookupSelect
                    kind="registers"
                    value={register}
                    onChange={setRegister}
                    storeId={store}
                  />
                </FilterField>
                <FilterField label="Cashier">
                  <LookupSelect
                    kind="cashiers"
                    value={cashier}
                    onChange={setCashier}
                    storeId={store}
                  />
                </FilterField>
                <FilterField label="Tender type">
                  <select
                    aria-label="Tender type"
                    value={tender}
                    onChange={(e) => setTender(e.target.value)}
                  >
                    <option>Cash</option>
                    <option>Card</option>
                    <option>GiftCard</option>
                  </select>
                </FilterField>
                <FilterField label="Declared cash">
                  {amountInput(declared, setDeclared)}
                </FilterField>
                <FilterField label="Paid-out">{amountInput(paidOut, setPaidOut)}</FilterField>
                <FilterField label="Safe drop">{amountInput(safeDrop, setSafeDrop)}</FilterField>
                <p className="hint" aria-live="polite" style={{ gridColumn: '1 / -1', margin: 0 }}>
                  Accounted for:{' '}
                  <strong>
                    {accounted.toLocaleString(undefined, {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                  </strong>{' '}
                  (declared cash + paid-outs + safe drops)
                </p>
                <Button variant="primary" disabled={!store || submittingCash} onClick={submit}>
                  {submittingCash ? 'Calculating…' : 'Calculate control'}
                </Button>
              </div>
            </Card>
            <Card>
              <h3>{stepChip(2)}Record banked deposit</h3>
              <p className="page-sub">
                The deposit is reconciled against Cash declarations and safe drops for the same
                store day.
              </p>
              <div className="profile-form">
                <FilterField label="Deposit reference">
                  <input value={depositRef} onChange={(e) => setDepositRef(e.target.value)} />
                </FilterField>
                <FilterField label="Deposited amount">
                  {amountInput(depositAmount, setDepositAmount)}
                </FilterField>
                <FilterField label="Bank account (optional)">
                  <input value={bankAccount} onChange={(e) => setBankAccount(e.target.value)} />
                </FilterField>
                <Button
                  variant="primary"
                  disabled={!store || !depositRef || submittingDeposit}
                  onClick={recordDeposit}
                >
                  {submittingDeposit ? 'Recording…' : 'Record deposit'}
                </Button>
              </div>
            </Card>
          </div>

          <MetricGrid>
            <MetricTile label="Cash controls" value={controlTotal} />
            <MetricTile label="Controls to review (this page)" value={needReview(rows)} />
            <MetricTile label="Banked deposits" value={depositTotal} />
            <MetricTile label="Deposits to review (this page)" value={needReview(deposits)} />
          </MetricGrid>
          <Toolbar
            label="History filters"
            canClear={historyFiltered}
            onClear={clearHistoryFilters}
            aside={
              <Button size="sm" onClick={() => void copyHistoryLink()}>
                Copy history link
              </Button>
            }
            count="Filters apply to both Cash controls and Banked deposits."
          >
            <FilterField label="Store">
              <StoreSelect
                value={historyStore}
                onChange={(value) => {
                  setHistoryStore(value);
                  setControlsPage(1);
                  setDepositsPage(1);
                }}
                emptyLabel="All stores"
              />
            </FilterField>
            <FilterField label="From">
              <input
                type="date"
                value={historyStart}
                max={historyEnd || undefined}
                aria-label="Cash history from business date"
                onChange={(event) => {
                  setHistoryStart(event.target.value);
                  setControlsPage(1);
                  setDepositsPage(1);
                }}
              />
            </FilterField>
            <FilterField label="To">
              <input
                type="date"
                value={historyEnd}
                min={historyStart || undefined}
                aria-label="Cash history to business date"
                onChange={(event) => {
                  setHistoryEnd(event.target.value);
                  setControlsPage(1);
                  setDepositsPage(1);
                }}
              />
            </FilterField>
          </Toolbar>

          <Card>
            <h2>Cash controls</h2>
            {controlLoadError && loadError(controlLoadError, 'controls')}
            {historyLoading && !controlLoadError ? (
              <p className="page-sub" role="status">
                Loading cash controls…
              </p>
            ) : (
              !controlLoadError && (
                <DataTable
                  columns={controlColumns}
                  rows={rows}
                  rowKey={(r) => r.id}
                  emptyTitle="No cash controls match these filters."
                />
              )
            )}
            <p className="page-sub">
              {range(controlsPage, rows.length, controlTotal, 'cash controls')}
            </p>
            {controlTotal > 100 && (
              <PageNav
                page={controlsPage}
                hasMore={controlsPage * 100 < controlTotal}
                onPage={setControlsPage}
              />
            )}
          </Card>

          <Card>
            <h2>Banked deposits</h2>
            {depositLoadError && loadError(depositLoadError, 'deposits')}
            {historyLoading && !depositLoadError ? (
              <p className="page-sub" role="status">
                Loading banked deposits…
              </p>
            ) : (
              !depositLoadError && (
                <DataTable
                  columns={depositColumns}
                  rows={deposits}
                  rowKey={(d) => d.id}
                  emptyTitle="No banked deposits match these filters."
                />
              )
            )}
            <p className="page-sub">
              {range(depositsPage, deposits.length, depositTotal, 'deposits')}
            </p>
            {depositTotal > 100 && (
              <PageNav
                page={depositsPage}
                hasMore={depositsPage * 100 < depositTotal}
                onPage={setDepositsPage}
              />
            )}
          </Card>
        </>
      )}
      {activeTab === 'reports' && (
        <>
          <OverShortReport />
          <VoucherLedger />
        </>
      )}
    </main>
  );
}
