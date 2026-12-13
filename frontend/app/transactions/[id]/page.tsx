'use client';

import {
  auditOriginLabel,
  auditImpactLabel,
  codeLabel,
  humanizeKey,
  plural,
  sourceLabel,
  statusLabel,
} from '@/lib/humanize';
import { use, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api, caseMoney, money } from '@/lib/api';
import { formatDateTime } from '@/lib/preferences';
import { CopyButton, SkeletonRows } from '@/components/Feedback';
import { StatusBadge } from '@/components/CaseTable';
import { CaseLink, useMe } from '@/components/MeProvider';
import {
  ActionMenu,
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Drawer,
  StructuredValue,
  summarizeValue,
} from '@/components/ui';
import TransactionComments from '@/components/TransactionComments';
import TransactionAuditTrail from '@/components/TransactionAuditTrail';
import { ItemLines } from '@/components/transactions/ItemLines';
import { posAttributeLine } from '@/components/transactions/posAttributes';

interface Linked {
  id: string;
  transaction_number?: string | null;
  business_date: string;
  store_id: string;
  chain_id: string | null;
  banner_id: string | null;
  source_system: string;
  transaction_type: string;
  amount: string;
  currency?: string | null;
  reconciliation_status: string;
  payment_reference: string | null;
  link_type?: 'payment' | 'settlement' | 'cross_field' | 'both';
  customer_id?: string | null;
  customer_identification_type?: string | null;
  customer_details?: Record<string, string> | null;
  customer_attributes?: Record<string, string> | null;
  cashier_id?: string | null;
  salesperson_id?: string | null;
  user_references?: Record<string, string> | null;
}
interface DLine {
  line_no: number;
  item_code: string;
  description: string | null;
  quantity: number;
  unit_price: string;
  original_unit_price: string | null;
  price_override_reason: string | null;
  source_attributes: Record<string, string | number | boolean | null> | null;
  gross_amount: string;
  tax_code: string | null;
  tax_rate: string;
  tax_amount: string;
  discount_amount: string;
  return_reason: string | null;
}
interface DDetail {
  status: 'No detail' | 'Balanced' | 'Unbalanced';
  line_count: number;
  lines_truncated: boolean;
  lines: DLine[];
  discount_count: number;
  discounts_truncated: boolean;
  discounts: {
    id: string;
    kind: string;
    code: string | null;
    description: string | null;
    line_no: number | null;
    amount: string;
  }[];
  tax_count: number;
  taxes_truncated: boolean;
  taxes: {
    id: string;
    tax_code: string;
    tax_name: string;
    rate: string;
    taxable_amount: string;
    tax_amount: string;
  }[];
  tender_count: number;
  tenders_truncated: boolean;
  tenders: {
    id: string;
    tender_type: string;
    amount: string;
    reference: string | null;
    authorization: string | null;
    source_attributes: Record<string, string | number | boolean | null> | null;
  }[];
  totals: {
    gross: string;
    discounts: string;
    tax: string;
    net: string;
    expected_total: string;
    tendered: string;
  } | null;
  total_variance: string | null;
  tender_variance: string | null;
}
type PagedDetailSection = 'discounts' | 'taxes' | 'tenders';
type DetailRowsBySection = Pick<DDetail, PagedDetailSection>;
interface VoucherEvidence {
  items: {
    voucher_number: string;
    contexts: { source: string; detail: string | null; amount: string | null }[];
    status: string;
    amount: string;
    currency: string | null;
    issued_store_id: string | null;
    redeemed_store_id: string | null;
    redeemed_on: string | null;
    transaction_linked: boolean;
    ledger_transaction_mismatch: boolean;
  }[];
  truncated: boolean;
}
interface DReturns {
  is_return: boolean;
  items_truncated?: boolean;
  items_offset?: number;
  items_total?: number;
  returns_offset?: number;
  returns_total?: number;
  returns_access_limited?: boolean;
  original_reference?: string | null;
  original_restricted?: boolean;
  return_history_limited?: boolean;
  reason?: string | null;
  over_returned?: boolean;
  original?: {
    id: string;
    store_id?: string;
    business_date: string;
    amount: string;
    currency?: string | null;
    source_record_id: string | null;
  } | null;
  cross_store_candidates?: {
    id: string;
    store_id: string;
    business_date: string;
    amount: string;
    currency?: string | null;
    source_record_id: string | null;
  }[];
  cross_store_candidates_truncated?: boolean;
  items?: {
    item_code: string;
    description: string | null;
    returned_qty: string;
    sold_qty: string | null;
    already_returned_qty: string;
    reason: string | null;
    over_returned: boolean;
  }[];
  returns?: {
    id: string;
    business_date: string;
    amount: string;
    currency?: string | null;
    reason: string | null;
    status: string;
    items: { item_code: string; quantity: string }[];
    items_truncated: boolean;
    item_count?: number;
  }[];
  returns_truncated?: boolean;
}
type ReturnComparisonItem = NonNullable<DReturns['items']>[number];
type ReturnLineItem = { item_code: string; quantity: string };
type LinkedReturn = NonNullable<DReturns['returns']>[number];
interface Detail extends Linked {
  source_transaction_group_id?: string | null;
  exchange_group?: {
    source_transaction_group_id: string;
    components: {
      id: string;
      transaction_type: 'Sale' | 'Return';
      amount: string;
      currency: string;
      source_record_id: string | null;
      tenders: { type: string; amount: string }[];
    }[];
  } | null;
  store_day_status: string | null;
  reference_field_definitions?: { code: string; name: string; level: string }[];
  detail: DDetail;
  returns: DReturns | null;
  event_timestamp: string;
  processing_timestamp: string;
  register_id: string | null;
  tender_type: string | null;
  currency: string;
  settlement_reference: string | null;
  settlement_date: string;
  transaction_subtype: string | null;
  channel_id: string;
  quantity: number | null;
  source_lineage: string;
  disposition: string;
  paid_out_details: Record<string, string>;
  source_record_id: string | null;
  source: null | {
    source_system: string;
    source_record_id: string;
    source_version: string;
    delivery_id: string;
    status: string;
    received_at: string;
    source_event_time: string;
    payload_hash: string;
    quarantine_reason: string | null;
    payload: { text: string | null; truncated: boolean };
  };
  cases: { id: string; case_number: string; case_type: string; status: string; link: string }[];
  cases_truncated: boolean;
  errors: {
    id: string;
    code: string;
    family: string;
    detection_origin: string;
    severity: string;
    confidence: string;
    status: string;
    close_impact: string;
    amount: string;
    case_id: string;
    case_number: string;
    case_status: string;
  }[];
  errors_truncated: boolean;
  linked_transactions: Linked[];
  linked_transactions_truncated?: boolean;
  adjustments: {
    id: string;
    adjustment_type: string;
    status: string;
    rationale: string;
    proposed_by: string;
    created_at: string;
  }[];
  adjustments_truncated: boolean;
}
const tone = (s: string) =>
  s === 'Matched' ? 'badge-success' : s === 'Exception' ? 'badge-error' : 'badge-warning';
const linkTypeLabel = (type: Linked['link_type']) =>
  type === 'payment'
    ? 'Payment ref'
    : type === 'settlement'
      ? 'Settlement ref'
      : type === 'cross_field'
        ? 'Reference field differs'
        : type === 'both'
          ? 'Payment + settlement refs'
          : 'Shared reference';
const when = (iso: string) => formatDateTime(iso);
interface FieldChange {
  id: string;
  field: string;
  before: unknown;
  after: unknown;
  change: unknown;
  status: string;
  applied: boolean;
  rationale: string;
  proposed_by: string;
  proposed_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  invalid?: boolean;
}
interface ChangeHistory {
  currency: string;
  truncated: boolean;
  changes: FieldChange[];
}
const MONEY_FIELDS = ['Amount', 'Tax'];
const shown = (c: FieldChange, value: unknown, currency: string) =>
  value === null || value === undefined
    ? '—'
    : MONEY_FIELDS.includes(c.field)
      ? money(String(value), currency)
      : typeof value === 'string'
        ? value
        : value && typeof value === 'object' && !Array.isArray(value)
          ? Object.entries(value as Record<string, unknown>)
              .map(([key, item]) => {
                const label = humanizeKey(key);
                const display =
                  key === 'rate'
                    ? `${(Number(item) * 100).toFixed(2)}%`
                    : ['taxable_amount', 'tax_amount', 'amount'].includes(key)
                      ? money(String(item), currency)
                      : summarizeValue(item);
                return `${label}: ${display}`;
              })
              .join(' · ')
          : summarizeValue(value);

// Change-history fields arrive as backend names, e.g. "MissingTransaction" or "Retailer reference reference_1".
const fieldLabel = (field: string) =>
  /\s/.test(field) ? field.replace(/\breference_(\d+)\b/g, 'ref $1') : humanizeKey(field);
const tenderLabel = (tenderType: string) => (tenderType === 'GiftCard' ? 'Gift Card' : tenderType);
// Mapping versions such as "pos-map-v1" read as "POS mapping v1".
const lineageLabel = (lineage: string | null | undefined) => {
  if (!lineage) return '—';
  const m = lineage.match(/^([a-z]+)-map-v(\d+)$/i);
  return m
    ? `${m[1].length <= 3 ? m[1].toUpperCase() : humanizeKey(m[1])} mapping v${m[2]}`
    : lineage;
};

const parsedPayload = (text: string): unknown => {
  const t = text.trim();
  if (!/^[[{]/.test(t)) return null;
  try {
    return JSON.parse(t);
  } catch {
    return null;
  }
};

function expectedItemLineCount(source: Detail['source']): number | null {
  if (!source || source.payload.truncated || !source.payload.text) return null;
  const payload = parsedPayload(source.payload.text);
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  const record = payload as Record<string, unknown>;
  const nested = record.payload;
  const nestedRecord =
    nested && typeof nested === 'object' && !Array.isArray(nested)
      ? (nested as Record<string, unknown>)
      : null;
  let expected = record.expected_line_count ?? nestedRecord?.expected_line_count;
  if (typeof expected === 'string' && /^\d+$/.test(expected.trim()))
    expected = Number(expected.trim());
  return typeof expected === 'number' && Number.isSafeInteger(expected) && expected >= 0
    ? expected
    : null;
}

export default function TransactionDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const { me } = useMe();
  const [d, setD] = useState<Detail | null>(null);
  const [additionalErrors, setAdditionalErrors] = useState<Detail['errors']>([]);
  const [transactionErrorsHasMore, setTransactionErrorsHasMore] = useState(false);
  const [transactionErrorsLoading, setTransactionErrorsLoading] = useState(false);
  const [transactionErrorsError, setTransactionErrorsError] = useState('');
  const transactionErrorsRequestId = useRef(0);
  const [linkedTransactionsLoading, setLinkedTransactionsLoading] = useState(false);
  const [linkedTransactionsError, setLinkedTransactionsError] = useState('');
  const linkedTransactionsRequestId = useRef(0);
  const [additionalReturnItems, setAdditionalReturnItems] = useState<
    Record<string, ReturnLineItem[]>
  >({});
  const [returnItemsLoading, setReturnItemsLoading] = useState<string | null>(null);
  const [returnItemsError, setReturnItemsError] = useState<Record<string, string>>({});
  const returnItemsRequestId = useRef(0);
  const [moreReturnsLoading, setMoreReturnsLoading] = useState(false);
  const [moreReturnsError, setMoreReturnsError] = useState('');
  const moreReturnsRequestId = useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [retryLoad, setRetryLoad] = useState(0);
  const [history, setHistory] = useState<ChangeHistory | null>(null);
  const [voucherEvidence, setVoucherEvidence] = useState<VoucherEvidence | null>(null);
  const [refreshingAudit, setRefreshingAudit] = useState(false);
  const [refreshAuditMessage, setRefreshAuditMessage] = useState('');
  const auditRefreshRequestId = useRef(0);
  const [auditRefreshVersion, setAuditRefreshVersion] = useState(0);
  const [detailRowsLoading, setDetailRowsLoading] = useState<PagedDetailSection | null>(null);
  const [detailRowsError, setDetailRowsError] = useState<PagedDetailSection | null>(null);
  const detailRowsRequestId = useRef(0);
  const [payloadOpen, setPayloadOpen] = useState(false);
  // Keep deep links to transaction sections useful while both sections remain visible.
  useEffect(() => {
    if (!d) return;
    const section = window.location.hash.slice(1);
    if (section === 'overview' || section === 'details') {
      document.getElementById(section)?.scrollIntoView?.({ block: 'start' });
    } else if (section === 'source-record') {
      document.getElementById('transaction-source-record')?.scrollIntoView?.({ block: 'start' });
    }
  }, [d, id]);
  // A link to the history or the related list scrolls to it once the transaction has loaded.
  const loaded = d !== null;
  useEffect(() => {
    if (!loaded) return;
    const target = {
      '#history': 'transaction-history',
      '#transaction-audit-trail': 'transaction-audit-trail',
      '#related': 'transaction-related',
      '#transaction-related': 'transaction-related',
      '#comments': 'transaction-comments',
      '#transaction-comments': 'transaction-comments',
    }[window.location.hash];
    // With no corrections there is no history section, so #history lands on the audit trail.
    if (target)
      (
        document.getElementById(target) ?? document.getElementById('transaction-audit-trail')
      )?.scrollIntoView({ block: 'start' });
  }, [loaded]);
  useEffect(() => {
    let active = true;
    setHistory(null);
    api
      .get<ChangeHistory>(`/api/transactions/${id}/changes`)
      .then((r) => {
        if (active) setHistory(r.data);
      })
      .catch(() => {
        if (active) setHistory(null);
      });
    return () => {
      active = false;
    };
  }, [id]);
  useEffect(() => {
    if (!['finance', 'it'].includes(me?.role ?? '')) {
      setVoucherEvidence(null);
      return;
    }
    let active = true;
    api
      .get<VoucherEvidence>(`/api/vouchers/transactions/${id}/context`)
      .then(({ data }) => {
        if (active) setVoucherEvidence(data);
      })
      .catch(() => {
        if (active) setVoucherEvidence({ items: [], truncated: false });
      });
    return () => {
      active = false;
    };
  }, [id, me?.role]);
  useEffect(() => {
    transactionErrorsRequestId.current += 1;
    linkedTransactionsRequestId.current += 1;
    returnItemsRequestId.current += 1;
    moreReturnsRequestId.current += 1;
    auditRefreshRequestId.current += 1;
    detailRowsRequestId.current += 1;
    let active = true;
    setD(null);
    setAdditionalErrors([]);
    setTransactionErrorsHasMore(false);
    setTransactionErrorsLoading(false);
    setTransactionErrorsError('');
    setLinkedTransactionsLoading(false);
    setLinkedTransactionsError('');
    setAdditionalReturnItems({});
    setReturnItemsLoading(null);
    setReturnItemsError({});
    setMoreReturnsLoading(false);
    setMoreReturnsError('');
    setDetailRowsLoading(null);
    setDetailRowsError(null);
    setRefreshingAudit(false);
    setRefreshAuditMessage('');
    setError(null);
    api
      .get(`/api/transactions/${id}`)
      .then((r) => {
        if (!active) return;
        setD(r.data);
        setTransactionErrorsHasMore(r.data.errors_truncated);
        setError(null);
      })
      .catch((cause: unknown) => {
        if (!active) return;
        const status = (cause as { response?: { status?: number } })?.response?.status;
        setError(
          status === 404
            ? 'Transaction not found'
            : status === 403
              ? 'You do not have access to this transaction.'
              : 'Could not load this transaction. Check your connection and retry.'
        );
      });
    return () => {
      active = false;
      transactionErrorsRequestId.current += 1;
      linkedTransactionsRequestId.current += 1;
      returnItemsRequestId.current += 1;
      moreReturnsRequestId.current += 1;
      detailRowsRequestId.current += 1;
    };
  }, [id, retryLoad]);

  const loadMoreTransactionErrors = async () => {
    if (!d || transactionErrorsLoading) return;
    const requestId = ++transactionErrorsRequestId.current;
    setTransactionErrorsLoading(true);
    setTransactionErrorsError('');
    try {
      const offset = d.errors.length + additionalErrors.length;
      const { data } = await api.get<{
        items: Detail['errors'];
        has_more: boolean;
      }>(`/api/transactions/${encodeURIComponent(id)}/errors`, { params: { offset } });
      if (requestId !== transactionErrorsRequestId.current) return;
      setAdditionalErrors((current) => [...current, ...data.items]);
      setTransactionErrorsHasMore(data.has_more);
    } catch {
      if (requestId === transactionErrorsRequestId.current) {
        setTransactionErrorsError('Could not load more transaction audit errors.');
      }
    } finally {
      if (requestId === transactionErrorsRequestId.current) setTransactionErrorsLoading(false);
    }
  };

  const loadMoreLinkedTransactions = async () => {
    if (!d || linkedTransactionsLoading || !d.linked_transactions_truncated) return;
    const requestId = ++linkedTransactionsRequestId.current;
    const transactionId = d.id;
    const offset = d.linked_transactions.length;
    setLinkedTransactionsLoading(true);
    setLinkedTransactionsError('');
    try {
      const { data } = await api.get<{
        items: Linked[];
        has_more: boolean;
      }>(`/api/transactions/${encodeURIComponent(transactionId)}/linked-transactions`, {
        params: { offset, limit: 20 },
      });
      if (requestId !== linkedTransactionsRequestId.current) return;
      setD((current) => {
        if (!current || current.id !== transactionId) return current;
        return {
          ...current,
          linked_transactions: [...current.linked_transactions, ...data.items],
          linked_transactions_truncated: data.has_more,
        };
      });
    } catch {
      if (requestId === linkedTransactionsRequestId.current) {
        setLinkedTransactionsError('Could not load more linked transactions. Retry when ready.');
      }
    } finally {
      if (requestId === linkedTransactionsRequestId.current) setLinkedTransactionsLoading(false);
    }
  };

  const loadMoreDetailRows = async (section: PagedDetailSection) => {
    if (!d || detailRowsLoading) return;
    const requestId = ++detailRowsRequestId.current;
    const transactionId = d.id;
    const offset = d.detail[section].length;
    const endpoint = {
      discounts: 'discount-lines',
      taxes: 'tax-lines',
      tenders: 'tender-lines',
    }[section];
    setDetailRowsLoading(section);
    setDetailRowsError(null);
    try {
      const { data } = await api.get<{ items: DetailRowsBySection[typeof section] }>(
        `/api/transactions/${encodeURIComponent(transactionId)}/${endpoint}`,
        { params: { offset, limit: 100 } }
      );
      if (requestId !== detailRowsRequestId.current) return;
      setD((current) => {
        if (!current || current.id !== transactionId) return current;
        const previous = current.detail[section] as DetailRowsBySection[typeof section];
        return {
          ...current,
          detail: { ...current.detail, [section]: [...previous, ...data.items] },
        };
      });
    } catch {
      if (requestId === detailRowsRequestId.current) {
        setDetailRowsError(section);
      }
    } finally {
      if (requestId === detailRowsRequestId.current) setDetailRowsLoading(null);
    }
  };

  const loadMoreReturnItems = async (returnId?: string) => {
    if (!d?.returns || returnItemsLoading) return;
    const isCurrentReturn = d.returns.is_return;
    const key = returnId ?? 'current';
    const relatedReturn = returnId ? d.returns.returns?.find((item) => item.id === returnId) : null;
    if (!isCurrentReturn && !relatedReturn) return;
    const loadedCount = isCurrentReturn
      ? (d.returns.items?.length ?? 0)
      : (relatedReturn?.items.length ?? 0) + (additionalReturnItems[key]?.length ?? 0);
    const requestId = ++returnItemsRequestId.current;
    const params = {
      offset: loadedCount,
      limit: 100,
      ...(returnId ? { return_id: returnId } : {}),
    };
    setReturnItemsLoading(key);
    setReturnItemsError((current) => ({ ...current, [key]: '' }));
    try {
      const { data } = await api.get<{
        items: ReturnComparisonItem[] | ReturnLineItem[];
        total: number;
        has_more: boolean;
        over_returned?: boolean;
      }>(`/api/transactions/${encodeURIComponent(id)}/return-items`, { params });
      if (requestId !== returnItemsRequestId.current) return;
      if (isCurrentReturn) {
        const page = data.items as ReturnComparisonItem[];
        setD((current) => {
          if (!current || current.id !== id || !current.returns?.is_return) return current;
          return {
            ...current,
            returns: {
              ...current.returns,
              items: [...(current.returns.items ?? []), ...page],
              items_total: data.total,
              items_offset: loadedCount,
              items_truncated: data.has_more,
              over_returned: data.over_returned ?? current.returns.over_returned,
            },
          };
        });
      } else {
        setAdditionalReturnItems((current) => ({
          ...current,
          [key]: [...(current[key] ?? []), ...(data.items as ReturnLineItem[])],
        }));
      }
    } catch {
      if (requestId === returnItemsRequestId.current) {
        setReturnItemsError((current) => ({
          ...current,
          [key]: 'Could not load more return items. Retry when ready.',
        }));
      }
    } finally {
      if (requestId === returnItemsRequestId.current) setReturnItemsLoading(null);
    }
  };

  const loadMoreReturns = async () => {
    if (!d?.returns || d.returns.is_return || moreReturnsLoading) return;
    const requestId = ++moreReturnsRequestId.current;
    const offset = d.returns.returns?.length ?? 0;
    setMoreReturnsLoading(true);
    setMoreReturnsError('');
    try {
      const { data } = await api.get<{
        items: LinkedReturn[];
        total: number;
        has_more: boolean;
      }>(`/api/transactions/${encodeURIComponent(id)}/returns`, {
        params: { offset, limit: 100 },
      });
      if (requestId !== moreReturnsRequestId.current) return;
      setD((current) => {
        if (!current || current.id !== id || !current.returns || current.returns.is_return)
          return current;
        return {
          ...current,
          returns: {
            ...current.returns,
            returns: [...(current.returns.returns ?? []), ...data.items],
            returns_offset: offset,
            returns_total: data.total,
            returns_truncated: data.has_more,
          },
        };
      });
    } catch {
      if (requestId === moreReturnsRequestId.current) {
        setMoreReturnsError('Could not load more returns. Retry when ready.');
      }
    } finally {
      if (requestId === moreReturnsRequestId.current) setMoreReturnsLoading(false);
    }
  };

  if (error)
    return (
      <div className="empty-state">
        <b>{error}</b>
        {error.startsWith('Could not load') && (
          <Button variant="secondary" onClick={() => setRetryLoad((value) => value + 1)}>
            Retry
          </Button>
        )}
        <Link href="/transactions">Back to transactions</Link>
      </div>
    );
  if (!d) return <SkeletonRows rows={8} label="Loading transaction" />;
  const transactionCases = d.cases.filter((item) => item.link === 'raised from this transaction');
  const sameDayCasesCount = d.cases.filter((item) => item.link === 'same store and day').length;
  const expectedLineCount = expectedItemLineCount(d.source);
  const sourceLineCountMismatch =
    expectedLineCount !== null && expectedLineCount !== d.detail.line_count;
  const storeDayCasesHref = `/store-days/${encodeURIComponent(d.store_id)}/${encodeURIComponent(d.business_date)}?tab=cases`;
  const transactionErrors = [...d.errors, ...additionalErrors];
  const sourceReportedId = (field: 'cashier' | 'register') => {
    const missing = field === 'cashier' ? !d.cashier_id : !d.register_id;
    const errorCode = field === 'cashier' ? 'CASHIER_NOT_FOUND' : 'REGISTER_NOT_FOUND';
    if (
      !missing ||
      !transactionErrors.some((item) => item.code === errorCode) ||
      !d.source?.payload.text ||
      d.source.payload.truncated
    )
      return null;
    const payload = parsedPayload(d.source.payload.text);
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
    const record = payload as Record<string, unknown>;
    const keys =
      field === 'cashier'
        ? ['cashier_id', 'cashierId', 'operator_id', 'operatorId']
        : ['register_id', 'registerId', 'register', 'terminal_id', 'terminalId'];
    const value = keys
      .map((key) => record[key])
      .find((candidate) => typeof candidate === 'string' && candidate.trim());
    return typeof value === 'string' ? value.trim() : null;
  };
  const sourceCashierId = sourceReportedId('cashier');
  const sourceRegisterId = sourceReportedId('register');
  const suppressedProductCode = (() => {
    if (
      d.source?.source_system !== 'POS' ||
      d.source.payload.truncated ||
      d.detail.lines_truncated ||
      d.detail.line_count === 0 ||
      d.detail.lines.length !== d.detail.line_count ||
      d.detail.lines.some((line) => line.item_code.trim())
    ) {
      return false;
    }
    try {
      const payload = JSON.parse(d.source.payload.text || '') as Record<string, unknown>;
      return (
        String(payload.item_status || payload.product_status || payload.status_code || '')
          .trim()
          .toUpperCase() === 'NOT_FOR_SALE' &&
        String(payload.item_status_effect || '')
          .replace(/\s+/g, ' ')
          .trim()
          .toLowerCase() === 'product code omitted from the normalized transaction'
      );
    } catch {
      return false;
    }
  })();
  const productCodeComparison = (() => {
    if (!transactionErrors.some((error) => error.code === 'SKU_NOT_FOUND'))
      return { status: 'not-applicable' as const, mismatches: [] };
    if (suppressedProductCode) return { status: 'suppressed' as const, mismatches: [] };
    if (
      !d.source ||
      d.source.payload.truncated ||
      d.detail.lines_truncated ||
      d.detail.line_count === 0 ||
      d.detail.lines.length !== d.detail.line_count
    ) {
      return { status: 'unverified' as const, mismatches: [] };
    }
    try {
      const payload = JSON.parse(d.source.payload.text || '') as Record<string, unknown>;
      const sourceLines = [payload.lines, payload.line_items, payload.items].find(Array.isArray);
      let sourceCodes: string[];
      if (sourceLines) {
        if (sourceLines.length !== d.detail.line_count)
          return { status: 'unverified' as const, mismatches: [] };
        sourceCodes = sourceLines.map((line) => {
          if (!line || typeof line !== 'object') return '';
          const item = line as Record<string, unknown>;
          return String(
            item.item_code ?? item.product_code ?? item.sku ?? item.product_id ?? ''
          ).trim();
        });
      } else if (d.detail.line_count === 1) {
        const code = payload.item_code ?? payload.product_code ?? payload.sku ?? payload.product_id;
        sourceCodes = [typeof code === 'string' ? code.trim() : ''];
      } else {
        return { status: 'unverified' as const, mismatches: [] };
      }
      if (sourceCodes.some((code) => !code))
        return { status: 'unverified' as const, mismatches: [] };
      const mismatches = sourceCodes.flatMap((sourceCode, index) => {
        const transactionCode = d.detail.lines[index]?.item_code?.trim() ?? '';
        return transactionCode &&
          sourceCode.toLocaleUpperCase() !== transactionCode.toLocaleUpperCase()
          ? [{ sourceCode, transactionCode, line: index + 1 }]
          : [];
      });
      return {
        status: mismatches.length ? ('mismatch' as const) : ('matched' as const),
        mismatches,
      };
    } catch {
      return { status: 'unverified' as const, mismatches: [] };
    }
  })();
  const itemLineCorrectionsBlocked = ['mismatch', 'suppressed', 'unverified'].includes(
    productCodeComparison.status
  );
  const detailRowsRemaining = {
    discounts: Math.max(0, d.detail.discount_count - d.detail.discounts.length),
    taxes: Math.max(0, d.detail.tax_count - d.detail.taxes.length),
    tenders: Math.max(0, d.detail.tender_count - d.detail.tenders.length),
  };
  const detailRowsTotal = {
    discounts: d.detail.discount_count,
    taxes: d.detail.tax_count,
    tenders: d.detail.tender_count,
  };
  const eventCalendarDate = d.event_timestamp.slice(0, 10);
  const assignedToDifferentBusinessDay = eventCalendarDate !== d.business_date;
  const canCorrect = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const correctHref = (kind: string, extra: Record<string, string | number> = {}) =>
    `/corrections/new?${new URLSearchParams({
      kind,
      transaction_id: d.id,
      ...Object.fromEntries(Object.entries(extra).map(([k, v]) => [k, String(v)])),
    }).toString()}`;
  const storeDayHref = `/store-days/${encodeURIComponent(d.store_id)}/${encodeURIComponent(d.business_date)}`;
  const PAID_OUT_LABELS: Record<string, string> = {
    vendor_number: 'Vendor',
    vendor_invoice_number: 'Vendor invoice',
    proof_of_delivery_number: 'Proof of delivery',
    payment_reference_number: 'Payment reference',
  };
  type Field = [string, React.ReactNode];
  // The record grouped the way a reviewer reads it; a group whose fields were all left empty is not shown.
  const fieldGroups: { title: string; fields: Field[] }[] = [
    {
      title: 'When',
      fields: [
        [
          'Business date',
          <span className="cluster" key="business-date">
            <Link href={storeDayHref} className="tx-link">
              {d.business_date}
            </Link>
            {assignedToDifferentBusinessDay && (
              <span title={`Event timestamp date: ${eventCalendarDate}`}>
                <Badge size="sm" variant="info">
                  POS-assigned day
                </Badge>
              </span>
            )}
          </span>,
        ],
        ['Event time', when(d.event_timestamp)],
        ['Processed', when(d.processing_timestamp)],
        ['Settlement date', d.settlement_date],
      ],
    },
    {
      title: 'Where and who',
      fields: [
        ['Store', d.store_id],
        ['Chain', d.chain_id ?? '—'],
        ['Banner', d.banner_id ?? '—'],
        ['Register', d.register_id ?? '—'],
        ['Channel', d.channel_id ? humanizeKey(d.channel_id) : '—'],
        [
          'Cashier',
          d.cashier_id || canCorrect ? (
            <span className="tx-value" key="cashier">
              {d.cashier_id ?? '—'}
              {canCorrect && (
                <EditLink href={correctHref('Employee')} label="Correct employee details" />
              )}
            </span>
          ) : (
            '—'
          ),
        ],
        ['Salesperson', d.salesperson_id ?? '—'],
      ],
    },
    {
      title: 'Transaction',
      fields: [
        [
          'Type',
          d.transaction_subtype
            ? `${d.transaction_type} · ${d.transaction_subtype}`
            : d.transaction_type,
        ],
        ['Transaction tender type', d.tender_type ?? '—'],
        ['Quantity', d.quantity ?? '—'],
        ['Disposition', d.disposition],
      ],
    },
    {
      title: 'References',
      fields: [
        ['Payment reference', d.payment_reference ?? '—'],
        ['Settlement reference', d.settlement_reference ?? '—'],
        [
          'Retailer references',
          Object.entries(d.user_references ?? {})
            .map(([field, value]) => {
              const definition = d.reference_field_definitions?.find(
                (item) => item.level === 'Transaction' && item.code === field
              );
              return `${definition?.name ?? field.replace('reference_', 'Ref ')}: ${value}`;
            })
            .join(' · ') || '—',
        ],
        [
          'Paid-out references',
          Object.keys(d.paid_out_details ?? {}).length ? (
            <span className="stack stack-xs" key="paid-out-references">
              {Object.entries(d.paid_out_details ?? {}).map(([field, value]) => (
                <span key={field} className="tx-value">
                  <span>
                    <span className="tx-sublabel">{PAID_OUT_LABELS[field] ?? field}</span> {value}
                  </span>
                  {canCorrect && (
                    <EditLink
                      href={correctHref('PaidOutDetail')}
                      label={`Correct ${(PAID_OUT_LABELS[field] ?? field).toLowerCase()}`}
                    />
                  )}
                </span>
              ))}
            </span>
          ) : (
            '—'
          ),
        ],
      ],
    },
    {
      title: 'Customer',
      fields: [
        [
          'Customer reference (masked)',
          d.customer_id
            ? `${d.customer_id}${d.customer_identification_type ? ` · ${d.customer_identification_type}` : ''}`
            : '—',
        ],
        [
          'Customer attributes',
          Object.keys(d.customer_attributes ?? {}).length ? (
            <span className="stack stack-xs" key="customer-attributes">
              {Object.entries(d.customer_attributes ?? {}).map(([attributeType, value]) => (
                <span key={attributeType} className="tx-value">
                  <span>
                    <span className="tx-sublabel">
                      {d.reference_field_definitions?.find(
                        (item) => item.level === 'Customer' && item.code === attributeType
                      )?.name ?? attributeType}
                    </span>{' '}
                    {value}
                  </span>
                  {canCorrect && (
                    <EditLink
                      href={correctHref('CustomerAttribute', { attribute_type: attributeType })}
                      label={`Correct ${attributeType}`}
                    />
                  )}
                </span>
              ))}
            </span>
          ) : (
            '—'
          ),
        ],
        [
          'Customer contact and address',
          Object.keys(d.customer_details ?? {}).length ? (
            <span className="stack stack-xs" key="customer-details">
              {Object.entries(d.customer_details ?? {}).map(([key, value]) => (
                <span key={key} className="tx-value">
                  <span>
                    <span className="tx-sublabel">
                      {key.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())}
                    </span>{' '}
                    {value}
                  </span>
                  {canCorrect && (
                    <EditLink
                      href={correctHref('Customer')}
                      label={`Correct customer ${key.replaceAll('_', ' ')}`}
                    />
                  )}
                </span>
              ))}
            </span>
          ) : canCorrect ? (
            <EditLink href={correctHref('Customer')} label="Add customer details" />
          ) : (
            '—'
          ),
        ],
      ],
    },
    {
      title: 'Record',
      fields: [
        ['Source', sourceLabel(d.source_system)],
        ['Lineage', lineageLabel(d.source_lineage)],
        ['Transaction ID', d.id],
      ],
    },
  ];
  const isEmpty = (v: React.ReactNode) => v === '—' || v === '' || v == null;
  const src = d.source;
  const det = d.detail;
  const visibleDetailRows = {
    discounts: det.discounts,
    taxes: det.taxes,
    tenders: det.tenders,
  };
  const isReturn = d.transaction_type === 'Return';
  const tenderDetailMissing =
    ['sale', 'return', 'refund'].includes(d.transaction_type.toLowerCase()) &&
    Math.abs(Number(d.amount)) > 0.01 &&
    det.tender_count === 0;
  const truncatedSections = [
    det.lines_truncated && `${det.line_count} items`,
    det.discounts_truncated && `${det.discount_count} discounts`,
    det.taxes_truncated && `${det.tax_count} tax rows`,
    det.tenders_truncated && `${det.tender_count} tender rows`,
  ].filter(Boolean);
  const dKind: Record<string, string> = {
    Promotion: 'badge-info',
    Coupon: 'badge-primary',
    Voucher: 'badge-warning',
    Manual: 'badge-secondary',
  };
  const num = (v: string | number) => Number(v);
  const canRefreshAudit = ['analyst', 'finance', 'it', 'admin'].includes(me?.role ?? '');
  const loadMoreDetailButton = (section: PagedDetailSection) => {
    const remaining = detailRowsRemaining[section];
    if (remaining <= 0) return null;
    return (
      <div className="tx-detail-more">
        <span className="hint">
          Showing {d.detail[section].length.toLocaleString()} of{' '}
          {detailRowsTotal[section].toLocaleString()}
        </span>
        {detailRowsError === section && (
          <span role="alert">Could not load more {section}. Retry when ready.</span>
        )}
        <Button
          size="sm"
          variant="secondary"
          disabled={detailRowsLoading !== null}
          onClick={() => void loadMoreDetailRows(section)}
        >
          {detailRowsLoading === section
            ? 'Loading…'
            : `Load next ${Math.min(100, remaining)} ${section}`}
        </Button>
      </div>
    );
  };
  const refreshAudit = async () => {
    if (!d || refreshingAudit) return;
    const requestId = ++auditRefreshRequestId.current;
    setRefreshingAudit(true);
    setRefreshAuditMessage('');
    transactionErrorsRequestId.current += 1;
    setTransactionErrorsLoading(false);
    try {
      const { data } = await api.post('/api/reconcile/refresh-errors', null, {
        params: { business_date: d.business_date, store_id: d.store_id },
      });
      if (requestId !== auditRefreshRequestId.current) return;
      const { data: transaction } = await api.get<Detail>(`/api/transactions/${id}`);
      if (requestId !== auditRefreshRequestId.current) return;
      setD(transaction);
      setAdditionalErrors([]);
      setTransactionErrorsHasMore(transaction.errors_truncated);
      setAuditRefreshVersion((version) => version + 1);
      const skipped = Object.entries(data.transactions_not_reaudited_by_status ?? {})
        .map(([status, count]) => `${count} ${status}`)
        .join(', ');
      const linkedReturns = Number(data.returns_linked ?? 0);
      const casesCreated = data.cases_created + (data.new_exception_detail_cases ?? 0);
      setRefreshAuditMessage(
        `Audit refreshed: ${plural(data.transactions_examined, 'unmatched transaction')}; ${plural(data.exception_details_examined ?? 0, 'exception transaction')} checked; ${plural(casesCreated, 'new case')} created.${linkedReturns ? ` ${plural(linkedReturns, 'return reference')} linked.` : ''}${skipped ? ` Existing transactions were not re-reconciled: ${skipped}. Review their open cases separately.` : ''}`
      );
    } catch (e: any) {
      if (requestId === auditRefreshRequestId.current) {
        setRefreshAuditMessage(
          e?.response?.data?.detail ?? 'Could not refresh this store day’s transaction audit.'
        );
      }
    } finally {
      if (requestId === auditRefreshRequestId.current) setRefreshingAudit(false);
    }
  };
  const missingFields = fieldGroups.flatMap((g) => g.fields).filter(([, v]) => isEmpty(v));
  const referenceLabels = (level: string) =>
    Object.fromEntries(
      (d?.reference_field_definitions ?? [])
        .filter((item) => item.level === level)
        .map((item) => [item.code, item.name])
    );
  const hasReturnsAgainst =
    !!d.returns && !d.returns.is_return && !!d.returns.returns && d.returns.returns.length > 0;
  const currentReturnItemsLoaded = d.returns?.is_return ? (d.returns.items?.length ?? 0) : 0;
  const currentReturnItemsTotal = d.returns?.is_return
    ? (d.returns.items_total ?? currentReturnItemsLoaded)
    : 0;
  const relatedCount =
    d.cases.length +
    d.linked_transactions.length +
    (hasReturnsAgainst ? d.returns!.returns!.length : 0) +
    d.adjustments.length;
  const correctionItems = canCorrect
    ? [
        ...(['Sale', 'Return'].includes(d.transaction_type)
          ? [
              ...(!itemLineCorrectionsBlocked
                ? [
                    { label: 'Add item', onSelect: () => router.push(correctHref('ItemAddition')) },
                    {
                      label: 'Correct item quantity',
                      onSelect: () => router.push(correctHref('ItemQuantity')),
                    },
                  ]
                : []),
              { label: 'Add tender', onSelect: () => router.push(correctHref('TenderAddition')) },
            ]
          : []),
        ...(det.line_count > 0 && !itemLineCorrectionsBlocked
          ? [
              {
                label: 'Correct item details',
                onSelect: () => router.push(correctHref('ItemDetails')),
              },
            ]
          : []),
        {
          label: 'Employee details',
          onSelect: () => router.push(correctHref('Employee')),
        },
        {
          label: 'Customer details',
          onSelect: () => router.push(correctHref('Customer')),
        },
        {
          label: 'Add customer attribute',
          onSelect: () => router.push(correctHref('CustomerAttribute')),
        },
        ...(['Item', 'Tender'] as const)
          .filter((level) =>
            (d.reference_field_definitions ?? []).some((field) => field.level === level)
          )
          .map((level) => ({
            label: `${level} reference fields`,
            onSelect: () => router.push(correctHref('DetailReference', { level })),
          })),
        {
          label: 'Add paid-out detail',
          onSelect: () => router.push(correctHref('PaidOutDetail')),
        },
        {
          label: 'Summary tax',
          disabled: det.tax_count === 0,
          onSelect: () => router.push(correctHref('TaxDetail')),
        },
      ]
    : [];
  const varianceOff = (v: string | null) => Math.abs(num(v ?? 0)) > 0.01;

  return (
    <div className="case-workspace tx-page">
      <div className="case-hero">
        <div>
          <a
            href="/transactions"
            className="case-back"
            onClick={(e) => {
              if (window.history.length > 1) {
                e.preventDefault();
                router.back();
              }
            }}
          >
            ← Back
          </a>
          <h1 className="title-with-status">
            <span className="tx-title-id">{d.id}</span>
            <CopyButton value={d.id} label="Copy transaction ID" />
            <span
              className={`badge badge-md ${tone(d.reconciliation_status)}`}
              aria-label={`Transaction status: ${statusLabel(String(d.reconciliation_status))}`}
            >
              Transaction status · {statusLabel(String(d.reconciliation_status))}
            </span>
          </h1>
          <p className="tx-facts">
            <span className="tx-value">
              <span className="tx-sublabel">Amount · {d.currency || 'Currency unknown'}</span>
              <b>{money(d.amount, d.currency)}</b>
            </span>
            <span>
              {d.transaction_subtype
                ? `${d.transaction_type} · ${d.transaction_subtype}`
                : d.transaction_type}
            </span>
            <span>
              <Link href={storeDayHref} className="tx-link" title="Open this store day">
                Store {d.store_id} · {d.business_date}
              </Link>
              {d.register_id ? `, register ${d.register_id}` : ''}
            </span>
            <span className="tx-source-number">
              <span className="tx-sublabel">Source transaction number</span>
              <b>{d.transaction_number?.trim() || 'Not provided'}</b>
            </span>
            {d.cashier_id && <span>Cashier {d.cashier_id}</span>}
            {sourceRegisterId && <span>Source-reported register ID: {sourceRegisterId}</span>}
            {sourceCashierId && <span>Source-reported cashier ID: {sourceCashierId}</span>}
            <span>{when(d.event_timestamp)}</span>
            <span>{sourceLabel(d.source_system)}</span>
          </p>
          {d.reconciliation_status.toLowerCase() === 'unmatched' && (
            <p className="tx-reconciliation-note" role="note">
              Amount checks within this record are separate from source matching. This transaction
              has not been matched to a source counterpart.
            </p>
          )}
        </div>
        <div className="case-hero-side">
          <div className="cluster">
            {correctionItems.length > 0 && (
              <ActionMenu label="Propose correction" items={correctionItems} />
            )}
            {canRefreshAudit && (
              <>
                <Button
                  size="sm"
                  variant="secondary"
                  title="Reconciles unmatched transactions and checks detail rules on existing exception transactions for this store day. It does not trigger exports."
                  disabled={refreshingAudit || d.store_day_status !== 'Closed'}
                  onClick={refreshAudit}
                >
                  {refreshingAudit ? 'Refreshing…' : 'Refresh audit errors'}
                </Button>
                {d.store_day_status !== 'Closed' && (
                  <small className="hint">
                    {d.store_day_status ? (
                      'Available after the Store Day is operationally closed.'
                    ) : (
                      <>
                        No Store Day record was found.{' '}
                        <Link
                          href={`/store-days?tab=days&store_id=${encodeURIComponent(d.store_id)}&date_from=${encodeURIComponent(d.business_date)}&date_to=${encodeURIComponent(d.business_date)}`}
                        >
                          Review this Store Day
                        </Link>{' '}
                        before refreshing audit errors.
                      </>
                    )}
                  </small>
                )}
              </>
            )}
          </div>
          {refreshAuditMessage && <small role="status">{refreshAuditMessage}</small>}
        </div>
      </div>

      {(transactionErrors.length > 0 || transactionErrorsError) && (
        <section className="tx-flagged" aria-labelledby="tx-flagged-h">
          <h2 id="tx-flagged-h">Why this transaction is flagged</h2>
          {productCodeComparison.status === 'unverified' && (
            <Alert tone="warning" className="mb-sm">
              The original source and complete transaction detail could not be compared. Review the
              source record and confirm the Product code and mapping before proposing an item-line
              correction or Product setup.
            </Alert>
          )}
          {productCodeComparison.status === 'suppressed' && (
            <Alert tone="warning" className="mb-sm">
              The POS status confirms that it omitted the Product code. Recover the code from the
              receipt or approved source mapping before proposing an item-line correction or Product
              setup.
            </Alert>
          )}
          {productCodeComparison.mismatches.length > 0 && (
            <Alert tone="warning" className="mb-sm">
              <b>{sourceLabel(d.source?.source_system)} and transaction Product codes differ.</b>{' '}
              {productCodeComparison.mismatches
                .slice(0, 3)
                .map(
                  (mismatch) =>
                    `POS line ${mismatch.line}: ${mismatch.sourceCode}; transaction line ${mismatch.line}: ${mismatch.transactionCode}`
                )
                .join(' · ')}
              {productCodeComparison.mismatches.length > 3 &&
                ` · ${productCodeComparison.mismatches.length - 3} more line mismatch(es)`}
              . Confirm the receipt and approved source mapping before proposing a line correction
              or Product setup.
            </Alert>
          )}
          {transactionErrorsError && <p role="alert">{transactionErrorsError}</p>}
          <ul className="tx-flag-list">
            {transactionErrors.map((error) => (
              <li key={error.id}>
                <div className="tx-flag-main">
                  <Link
                    href={`/audit-errors/${encodeURIComponent(error.code)}`}
                    title={`What ${error.code} means`}
                    className="tx-flag-title"
                  >
                    {error.code === 'SKU_NOT_FOUND' && suppressedProductCode
                      ? 'Product code omitted by POS status'
                      : codeLabel(error.code)}
                  </Link>
                  <small>
                    {[
                      auditImpactLabel(error.close_impact),
                      error.confidence === 'Not assessed'
                        ? 'Confidence not assessed'
                        : `${error.confidence} confidence`,
                      auditOriginLabel(error.detection_origin),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </small>
                </div>
                <span className="tx-flag-amount">
                  <small>Exception amount</small>
                  {money(error.amount, d.currency)}
                </span>
                <Badge
                  size="sm"
                  variant={
                    error.severity === 'Not assessed'
                      ? 'secondary'
                      : error.severity === 'High' || error.severity === 'Critical'
                        ? 'error'
                        : 'warning'
                  }
                >
                  {error.severity === 'Not assessed' ? 'Severity not assessed' : error.severity}
                </Badge>
                <span className="tx-go">
                  <CaseLink id={error.case_id}>
                    {error.case_status === 'Open'
                      ? `Open case ${error.case_number}`
                      : `Case ${error.case_number} (${error.case_status.toLowerCase()})`}
                  </CaseLink>
                </span>
              </li>
            ))}
          </ul>
          {transactionErrorsHasMore && (
            <Button
              size="sm"
              variant="secondary"
              disabled={transactionErrorsLoading}
              onClick={() => void loadMoreTransactionErrors()}
            >
              {transactionErrorsLoading ? 'Loading…' : 'Load more errors'}
            </Button>
          )}
        </section>
      )}

      <div className="tx-layout">
        <div className="tx-main">
          <nav className="tx-section-nav" aria-label="Transaction sections">
            <a href="#overview">Overview</a>
            <a href="#details">Details and source</a>
          </nav>

          {/* Overview: what was sold, and whether it adds up. */}
          <section id="overview" className="tx-content-section" aria-labelledby="tx-overview-title">
            <h2 id="tx-overview-title" className="tx-content-title">
              Overview
            </h2>
            <Card className="case-section">
              {d.exchange_group && (
                <section
                  className="tx-sub tx-sub-first"
                  aria-labelledby="exchange-components-title"
                >
                  <h2 id="exchange-components-title" className="tx-h">
                    Exchange components
                  </h2>
                  <p className="hint">
                    Both records came from source transaction{' '}
                    <code>{d.exchange_group.source_transaction_group_id}</code>.
                  </p>
                  <div className="table-scroll">
                    <table className="data-table" aria-label="Exchange components">
                      <thead>
                        <tr>
                          <th>Component</th>
                          <th>Amount</th>
                          <th>Tenders</th>
                          <th>Source record</th>
                        </tr>
                      </thead>
                      <tbody>
                        {d.exchange_group.components.map((component) => (
                          <tr key={component.id}>
                            <th scope="row">
                              <Link href={`/transactions/${component.id}`} className="tx-link">
                                {component.transaction_type} · transaction {component.id}
                              </Link>
                            </th>
                            <td>{caseMoney(component.amount, component.currency)}</td>
                            <td>
                              {component.tenders.length
                                ? component.tenders
                                    .map(
                                      (tender) =>
                                        `${tender.type} ${caseMoney(tender.amount, component.currency)}`
                                    )
                                    .join(', ')
                                : 'No tenders'}
                            </td>
                            <td>
                              {component.source_record_id ? (
                                <code>{component.source_record_id}</code>
                              ) : (
                                'Unavailable'
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
              {d.returns?.is_return && (
                <section className="tx-sub tx-sub-first">
                  <h2 className="tx-h">
                    Return
                    {d.returns.over_returned && (
                      <Badge size="sm" variant="error">
                        Returns more than was sold
                      </Badge>
                    )}
                  </h2>
                  {d.returns.original ? (
                    <p>
                      Reverses sale{' '}
                      <Link href={`/transactions/${d.returns.original.id}`} className="tx-link">
                        transaction {d.returns.original.id}
                      </Link>{' '}
                      worth {caseMoney(d.returns.original.amount, d.returns.original.currency)} on{' '}
                      {d.returns.original.business_date}
                      {d.returns.original.store_id && ` at Store ${d.returns.original.store_id}`}.
                      {d.returns.original.store_id &&
                        d.returns.original.store_id !== d.store_id && (
                          <Badge size="sm" variant="info">
                            Cross-Store link
                          </Badge>
                        )}
                      {d.returns.reason ? ` Reason: ${d.returns.reason}.` : ''}
                    </p>
                  ) : d.returns.original_restricted ? (
                    <Alert tone="warning">
                      The original sale is linked but is outside your Store access. Its details are
                      hidden; request access to review the sale and full return history.
                    </Alert>
                  ) : d.returns.original_reference ? (
                    <>
                      <Alert tone="warning">
                        No sale with reference <b>{d.returns.original_reference}</b> was found for
                        this Store. Sold quantity cannot be verified. Check the reference or
                        cross-store return policy before resolving.
                      </Alert>
                      {(d.returns.cross_store_candidates ?? []).length > 0 && (
                        <section
                          className="tx-return-candidates"
                          aria-label="Cross-store sale candidates"
                        >
                          <h3>Possible original sales at other Stores</h3>
                          <p>
                            Exact reference matches only. These sales are not linked; confirm the
                            cross-store return policy before resolving.
                          </p>
                          <div className="table-scroll">
                            <table className="data-table tx-cross-store-table">
                              <thead>
                                <tr>
                                  <th>Transaction</th>
                                  <th>Store</th>
                                  <th>Business date</th>
                                  <th className="num">Sale amount</th>
                                </tr>
                              </thead>
                              <tbody>
                                {(d.returns.cross_store_candidates ?? []).map((candidate) => (
                                  <tr key={candidate.id}>
                                    <td>
                                      <Link
                                        href={`/transactions/${encodeURIComponent(candidate.id)}`}
                                        className="tx-link"
                                      >
                                        {candidate.id}
                                      </Link>
                                    </td>
                                    <td>{candidate.store_id}</td>
                                    <td>{candidate.business_date}</td>
                                    <td className="num">
                                      {caseMoney(
                                        candidate.amount,
                                        candidate.currency ?? d.currency
                                      )}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                          {d.returns.cross_store_candidates_truncated && (
                            <p>
                              Showing the first 5 matches. Refine the reference before resolving.
                            </p>
                          )}
                        </section>
                      )}
                    </>
                  ) : (
                    <Alert tone="warning">
                      No original sale was referenced. This is a return without a receipt.
                    </Alert>
                  )}
                  {d.returns.original?.source_record_id && (
                    <small className="act-sub">
                      Source record: {d.returns.original.source_record_id}
                    </small>
                  )}
                  {d.returns.return_history_limited && (
                    <Alert tone="warning">
                      Some earlier returns are outside your Store access. Their quantities are
                      included in the audit check, but their records are hidden.
                    </Alert>
                  )}
                  {d.returns.items && d.returns.items.length > 0 && (
                    <DataTable
                      columns={[
                        {
                          key: 'c0',
                          header: 'Item',
                          primary: true,
                          csvValue: (i) => [i.item_code, i.description].filter(Boolean).join(' · '),
                          render: (i) => (
                            <>
                              {i.item_code}
                              <small className="act-sub" style={{ display: 'block' }}>
                                {i.description}
                              </small>
                            </>
                          ),
                        },
                        {
                          key: 'c1',
                          header: 'Returned now',
                          numeric: true,
                          csvValue: (i) => i.returned_qty,
                          render: (i) => i.returned_qty,
                        },
                        {
                          key: 'c2',
                          header: 'Sold',
                          numeric: true,
                          csvValue: (i) => i.sold_qty ?? '',
                          render: (i) => i.sold_qty ?? '—',
                        },
                        {
                          key: 'c3',
                          header: 'Returned before',
                          numeric: true,
                          csvValue: (i) => i.already_returned_qty,
                          render: (i) => i.already_returned_qty,
                        },
                        {
                          key: 'c4',
                          header: 'Reason',
                          csvValue: (i) =>
                            `${i.reason ?? ''}${i.over_returned ? ` · ${i.sold_qty === null ? 'Not on the original sale' : 'Over-returned'}` : ''}`,
                          render: (i) => (
                            <>
                              {i.reason ?? '—'}
                              {i.over_returned && (
                                <span
                                  className="badge badge-sm badge-error"
                                  style={{ marginLeft: '.4rem' }}
                                >
                                  {statusLabel(
                                    String(
                                      i.sold_qty === null
                                        ? 'Not on the original sale'
                                        : 'Over-returned'
                                    )
                                  )}
                                </span>
                              )}
                            </>
                          ),
                        },
                      ]}
                      rows={d.returns.items}
                      rowKey={(i) => String(i.item_code)}
                    />
                  )}
                  {currentReturnItemsTotal > currentReturnItemsLoaded && (
                    <div className="tx-detail-more">
                      <span className="hint">
                        Showing {currentReturnItemsLoaded.toLocaleString()} of{' '}
                        {currentReturnItemsTotal.toLocaleString()} item codes. The over-return check
                        includes all items.
                      </span>
                      {returnItemsError.current && (
                        <span role="alert">{returnItemsError.current}</span>
                      )}
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={returnItemsLoading !== null}
                        onClick={() => void loadMoreReturnItems()}
                      >
                        {returnItemsLoading === 'current'
                          ? 'Loading…'
                          : `Load next ${Math.min(100, currentReturnItemsTotal - currentReturnItemsLoaded)} return items`}
                      </Button>
                    </div>
                  )}
                </section>
              )}

              {det.status !== 'No detail' && (
                <section
                  className={`tx-sub tx-split tx-financial-overview${d.returns?.is_return ? '' : ' tx-sub-first'}`}
                >
                  <div>
                    <h2 className="tx-h">
                      Amount check
                      <span
                        className={`badge badge-sm ${det.status === 'Balanced' && !tenderDetailMissing && !sourceLineCountMismatch ? 'badge-success' : 'badge-warning'}`}
                      >
                        {tenderDetailMissing
                          ? 'Tender detail missing'
                          : sourceLineCountMismatch
                            ? 'Incomplete item detail'
                            : statusLabel(String(det.status))}
                      </span>
                    </h2>
                    {det.totals && det.lines.length > 0 ? (
                      <dl className="kv tx-totals">
                        <dt>{sourceLineCountMismatch ? 'Loaded items' : 'Items'}</dt>
                        <dd>{money(det.totals.gross, d.currency)}</dd>
                        <dt>Discounts</dt>
                        <dd>
                          {num(det.totals.discounts)
                            ? `− ${money(Math.abs(num(det.totals.discounts)), d.currency)}`
                            : '—'}
                        </dd>
                        <dt>Item tax</dt>
                        <dd>+ {money(det.totals.tax, d.currency)}</dd>
                        <dt className="tx-total-row">
                          {sourceLineCountMismatch ? 'Loaded calculated total' : 'Calculated total'}
                        </dt>
                        <dd className="tx-total-row">
                          <b>{money(det.totals.expected_total, d.currency)}</b>
                        </dd>
                        <dt>Transaction amount</dt>
                        <dd>
                          <b>{money(d.amount, d.currency)}</b>
                        </dd>
                        <dt>Items vs amount</dt>
                        <dd
                          className={
                            sourceLineCountMismatch
                              ? 'badge-warning'
                              : varianceOff(det.total_variance)
                                ? 'sd-neg'
                                : 'tx-ok'
                          }
                        >
                          {sourceLineCountMismatch
                            ? `Unverified · ${det.line_count}/${expectedLineCount}`
                            : varianceOff(det.total_variance)
                              ? money(det.total_variance ?? 0, d.currency)
                              : 'Matches'}
                        </dd>
                        {det.tender_count > 0 && (
                          <>
                            <dt>Paid</dt>
                            <dd>{money(det.totals.tendered, d.currency)}</dd>
                            <dt>Paid vs amount</dt>
                            <dd className={varianceOff(det.tender_variance) ? 'sd-neg' : 'tx-ok'}>
                              {varianceOff(det.tender_variance)
                                ? `${money(Math.abs(num(det.tender_variance ?? 0)), d.currency)} ${num(det.tender_variance ?? 0) < 0 ? 'short' : 'over'}`
                                : 'Matches'}
                            </dd>
                          </>
                        )}
                      </dl>
                    ) : (
                      <p className="cc-empty">
                        {det.line_count === 0 && det.tender_count > 0 ? (
                          <>
                            {det.tender_variance === null
                              ? 'Tender total could not be checked.'
                              : varianceOff(det.tender_variance)
                                ? `Tenders are ${money(Math.abs(num(det.tender_variance)), d.currency)} ${num(det.tender_variance) < 0 ? 'short' : 'over'} the transaction amount.`
                                : 'Tender total matches the transaction amount.'}{' '}
                            Item total is unverified because no item lines were sent.
                          </>
                        ) : (
                          'No item lines to add up.'
                        )}
                      </p>
                    )}
                  </div>
                  <div>
                    <h2 className="tx-h">Paid with</h2>
                    {det.tender_count === 0 ? (
                      <p className="cc-empty">No tenders were sent.</p>
                    ) : (
                      <>
                        <div className="table-scroll">
                          <table className="data-table" aria-label="Paid with">
                            <thead>
                              <tr>
                                <th>Tender</th>
                                <th>Reference</th>
                                <th>Authorization</th>
                                <th className="num">Amount</th>
                              </tr>
                            </thead>
                            <tbody>
                              {visibleDetailRows.tenders.map((t, i) => (
                                <tr key={i}>
                                  <td className="font-medium">
                                    {tenderLabel(t.tender_type)}
                                    {posAttributeLine(
                                      t.source_attributes,
                                      undefined,
                                      referenceLabels('Tender')
                                    ) && (
                                      <small className="tx-pos">
                                        {posAttributeLine(
                                          t.source_attributes,
                                          undefined,
                                          referenceLabels('Tender')
                                        )}
                                      </small>
                                    )}
                                  </td>
                                  <td>{t.reference ?? '—'}</td>
                                  <td>{t.authorization ?? '—'}</td>
                                  <td className="num">{money(t.amount, d.currency)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                        {loadMoreDetailButton('tenders')}
                        {varianceOff(det.tender_variance) && (
                          <p className="next-err">
                            The tenders add up to {money(det.totals?.tendered ?? 0, d.currency)},{' '}
                            {money(Math.abs(num(det.tender_variance ?? 0)), d.currency)}{' '}
                            {num(det.tender_variance ?? 0) < 0 ? 'less' : 'more'} than the
                            transaction amount.
                          </p>
                        )}
                        {visibleDetailRows.tenders.some((t) => t.tender_type === 'Card') &&
                          visibleDetailRows.tenders.some((t) => t.tender_type !== 'Card') && (
                            <p className="hint" style={{ marginTop: '.4rem' }}>
                              Processor settlement is compared with card tenders only.
                            </p>
                          )}
                      </>
                    )}
                  </div>
                </section>
              )}

              <section
                className={`tx-sub${!d.returns?.is_return && det.status === 'No detail' ? ' tx-sub-first' : ''}`}
              >
                <h2 className="tx-h">
                  {isReturn ? 'Items returned' : 'Items'}
                  {det.line_count > 0 && (
                    <span className="tx-count">{det.line_count.toLocaleString()}</span>
                  )}
                </h2>
                {truncatedSections.length > 0 && (
                  <p className="hint">
                    Calculated checks include all rows. Item lines are paged; discounts, tax, and
                    tender tables load additional rows below.
                  </p>
                )}
                {sourceLineCountMismatch && (
                  <Alert tone="warning" className="mb-sm">
                    {sourceLabel(d.source?.source_system)} declares {expectedLineCount} item lines;{' '}
                    {det.line_count} loaded. Keep line totals unverified until complete source
                    detail is synchronized, then re-audit.
                  </Alert>
                )}
                {det.status === 'No detail' ? (
                  <p className="cc-empty">No item, tax, discount, or tender rows were received.</p>
                ) : (
                  <ItemLines
                    transactionId={d.id}
                    lineCount={det.line_count}
                    currency={d.currency}
                    referenceLabels={referenceLabels('Item')}
                    editLine={
                      canCorrect && !itemLineCorrectionsBlocked
                        ? (l) => (
                            <EditLink
                              href={correctHref('TaxLine', { line_no: l.line_no })}
                              label={`Correct tax on line ${l.line_no}`}
                            />
                          )
                        : undefined
                    }
                  />
                )}
              </section>

              {det.status !== 'No detail' && (
                <section className="tx-sub tx-split tx-detail-financial-breakdown">
                  <div>
                    <h2 className="tx-h">Discounts, coupons and vouchers</h2>
                    {det.discount_count === 0 ? (
                      <p className="cc-empty">No discounts were applied.</p>
                    ) : (
                      <div className="table-scroll">
                        <table className="data-table" aria-label="Discounts, coupons and vouchers">
                          <thead>
                            <tr>
                              <th>Type</th>
                              <th>Code</th>
                              <th>Applies to</th>
                              <th className="num">Amount</th>
                              {canCorrect && (
                                <th>
                                  <span className="sr-only">Correct</span>
                                </th>
                              )}
                            </tr>
                          </thead>
                          <tbody>
                            {visibleDetailRows.discounts.map((x) => (
                              <tr key={x.id}>
                                <td>
                                  <span
                                    className={`badge badge-sm ${dKind[x.kind] ?? 'badge-secondary'}`}
                                  >
                                    {statusLabel(String(x.kind))}
                                  </span>
                                </td>
                                <td>
                                  {x.code ?? '—'}
                                  <small className="act-sub" style={{ display: 'block' }}>
                                    {x.description}
                                  </small>
                                </td>
                                <td>{x.line_no ? `Line ${x.line_no}` : 'Whole sale'}</td>
                                <td className="num">{money(x.amount, d.currency)}</td>
                                {canCorrect && (
                                  <td className="tx-edit-cell">
                                    <EditLink
                                      href={correctHref('Discount', { discount_id: x.id })}
                                      label={`Correct discount ${x.code ?? ''}`.trim()}
                                    />
                                  </td>
                                )}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {loadMoreDetailButton('discounts')}
                    {voucherEvidence && voucherEvidence.items.length > 0 && (
                      <div className="tx-voucher">
                        <h3 className="tx-h3">Voucher ledger trace</h3>
                        {voucherEvidence.truncated && (
                          <p className="hint">Showing the first 200 voucher references.</p>
                        )}
                        <ul className="summary-list">
                          {voucherEvidence.items.map((item) => (
                            <li key={item.voucher_number}>
                              <span className="cluster">
                                <b>{item.voucher_number}</b>
                                <Badge
                                  variant={
                                    item.ledger_transaction_mismatch || item.status === 'Escheated'
                                      ? 'error'
                                      : item.status === 'Not in ledger' || item.status === 'Issued'
                                        ? 'warning'
                                        : 'success'
                                  }
                                  size="sm"
                                >
                                  {item.status}
                                </Badge>
                                <span className="tx-go">
                                  <Link
                                    href={`/cash-office?voucher=${encodeURIComponent(item.voucher_number)}#vouchers`}
                                  >
                                    Voucher ledger
                                  </Link>
                                </span>
                              </span>
                              <small className="act-sub" style={{ display: 'block' }}>
                                {item.contexts.length
                                  ? item.contexts
                                      .map(
                                        (context) =>
                                          `${context.source}${context.detail ? ` · ${context.detail}` : ''}${context.amount ? ` · ${money(context.amount, item.currency ?? d.currency)}` : ''}`
                                      )
                                      .join(' | ')
                                  : 'Voucher ledger links this transaction without a matching POS detail reference.'}
                                {item.transaction_linked
                                  ? ' · Ledger redemption linked to this transaction'
                                  : item.ledger_transaction_mismatch
                                    ? ' · Ledger redemption points to another transaction'
                                    : item.status === 'Issued'
                                      ? ' · POS reference exists but the ledger remains open'
                                      : ''}
                              </small>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                  <div>
                    <h2 className="tx-h">Transaction tax detail</h2>
                    {det.tax_count === 0 ? (
                      <p className="cc-empty">No tax was charged.</p>
                    ) : (
                      <DataTable
                        columns={[
                          {
                            key: 'c0',
                            header: 'Tax',
                            primary: true,
                            csvValue: (x) => `${x.tax_name} (${x.tax_code})`,
                            render: (x) => x.tax_name || x.tax_code || 'Unidentified tax',
                          },
                          {
                            key: 'c1',
                            header: 'Rate',
                            numeric: true,
                            csvValue: (x) => x.rate,
                            render: (x) => <>{(num(x.rate) * 100).toFixed(2)}%</>,
                          },
                          {
                            key: 'c2',
                            header: 'Taxable amount',
                            numeric: true,
                            csvValue: (x) => x.taxable_amount,
                            render: (x) => money(x.taxable_amount, d.currency),
                          },
                          {
                            key: 'c3',
                            header: 'Tax',
                            numeric: true,
                            csvValue: (x) => x.tax_amount,
                            render: (x) => money(x.tax_amount, d.currency),
                          },
                        ]}
                        rows={visibleDetailRows.taxes}
                        rowKey={(x) => x.id}
                      />
                    )}
                    {loadMoreDetailButton('taxes')}
                  </div>
                </section>
              )}
            </Card>
          </section>

          {/* Details: every field the feed sent, grouped, and the archived source record. */}
          <section id="details" className="tx-content-section" aria-labelledby="tx-details-title">
            <h2 id="tx-details-title" className="tx-content-title">
              Details and source
            </h2>
            <Card className="case-section">
              <div className="tx-groups">
                {fieldGroups.map((group) => {
                  const present = group.fields.filter(([, v]) => !isEmpty(v));
                  if (present.length === 0) return null;
                  return (
                    <section key={group.title} className="tx-group">
                      <h3 className="tx-group-h">{group.title}</h3>
                      <dl className="tx-dl">
                        {present.map(([k, v]) => (
                          <div key={k}>
                            <dt>{k}</dt>
                            <dd>{v}</dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                  );
                })}
              </div>
              {missingFields.length > 0 && (
                <section
                  className="tx-missing"
                  aria-label="Fields unavailable in transaction detail"
                >
                  <h3>
                    Fields unavailable in transaction detail{' '}
                    <Badge variant="secondary" size="sm">
                      {missingFields.length}
                    </Badge>
                  </h3>
                  <ul className="tx-missing-fields">
                    {missingFields.map(([key]) => (
                      <li key={key}>{key}</li>
                    ))}
                  </ul>
                </section>
              )}
              <section id="transaction-source-record" className="tx-sub">
                <h2 className="tx-h">
                  Source record
                  {src?.payload.text && (
                    <Button
                      size="sm"
                      variant="secondary"
                      className="tx-h-action"
                      onClick={() => setPayloadOpen(true)}
                    >
                      View original payload
                    </Button>
                  )}
                </h2>
                {!src ? (
                  <p className="cc-empty">This transaction has no archived source record.</p>
                ) : (
                  <>
                    <dl className="tx-dl tx-dl-grid">
                      {(
                        [
                          ['System', sourceLabel(src.source_system)],
                          ['Source record id', src.source_record_id],
                          ['Version', src.source_version],
                          ['Status', src.status],
                          ['Received', when(src.received_at)],
                          ['Source event time', when(src.source_event_time)],
                          ['Delivery', <code key="delivery">{src.delivery_id}</code>],
                          [
                            'Payload hash',
                            <span className="tx-value" key="hash">
                              <code title={src.payload_hash}>{src.payload_hash.slice(0, 16)}…</code>
                              <CopyButton value={src.payload_hash} />
                            </span>,
                          ],
                        ] as [string, React.ReactNode][]
                      ).map(([k, v]) => (
                        <div key={k}>
                          <dt>{k}</dt>
                          <dd>{v}</dd>
                        </div>
                      ))}
                    </dl>
                    {src.quarantine_reason && (
                      <Alert tone="warning" className="mt-sm">
                        Quarantined: {src.quarantine_reason}
                      </Alert>
                    )}
                    {!src.payload.text && <p className="cc-empty">The payload is empty.</p>}
                  </>
                )}
              </section>
            </Card>
          </section>
        </div>

        {/* Related: cases, other transactions, returns and adjustments tied to this one. */}
        <aside className="tx-aside" id="transaction-related" aria-label="Related">
          <Card className="case-section">
            <h2 className="tx-h">
              Related
              {relatedCount > 0 && (
                <span className="tx-count">
                  {relatedCount}
                  {d.linked_transactions_truncated ? '+' : ''}
                </span>
              )}
            </h2>
            <section className="tx-rel">
              <h3 className="tx-group-h">Cases</h3>
              {transactionCases.length === 0 ? (
                <p className="cc-empty">No case was raised from this transaction.</p>
              ) : (
                <ul className="tx-rel-list">
                  {transactionCases.map((c) => (
                    <li key={c.id}>
                      <div className="tx-rel-row">
                        <span className="tx-link-strong">
                          <CaseLink id={c.id}>{c.case_number}</CaseLink>
                        </span>
                        <StatusBadge s={c.status} />
                      </div>
                      <small>{codeLabel(c.case_type)} · raised from this transaction</small>
                    </li>
                  ))}
                </ul>
              )}
              {(sameDayCasesCount > 0 || d.cases_truncated) && (
                <div className="tx-related-day-cases">
                  <p>
                    {d.cases_truncated
                      ? `At least ${sameDayCasesCount + transactionCases.length} related cases are recorded for this Store Day.`
                      : `${sameDayCasesCount} other ${sameDayCasesCount === 1 ? 'case is' : 'cases are'} on this Store Day.`}
                  </p>
                  <Link href={storeDayCasesHref}>Review Store Day cases</Link>
                </div>
              )}
            </section>
            <section className="tx-rel">
              <h3 className="tx-group-h">Linked transactions</h3>
              {d.linked_transactions.length === 0 ? (
                <p className="cc-empty">None share this payment or settlement reference.</p>
              ) : (
                <ul className="tx-rel-list">
                  {d.linked_transactions.map((t) => (
                    <li key={t.id}>
                      <div className="tx-rel-row">
                        <Link href={`/transactions/${t.id}`} className="tx-link">
                          {sourceLabel(t.source_system)} {t.transaction_type.toLowerCase()}
                        </Link>
                        <span className="tx-rel-amount">{caseMoney(t.amount, t.currency)}</span>
                      </div>
                      <small>
                        {linkTypeLabel(t.link_type)} ·{' '}
                        <span className={`badge badge-sm ${tone(t.reconciliation_status)}`}>
                          {statusLabel(String(t.reconciliation_status))}
                        </span>{' '}
                        {t.business_date}
                      </small>
                    </li>
                  ))}
                </ul>
              )}
              {d.linked_transactions_truncated && (
                <div className="tx-detail-more">
                  <span className="hint">
                    Loaded {d.linked_transactions.length} linked transaction
                    {d.linked_transactions.length === 1 ? '' : 's'}
                  </span>
                  {linkedTransactionsError && <span role="alert">{linkedTransactionsError}</span>}
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={linkedTransactionsLoading}
                    onClick={() => void loadMoreLinkedTransactions()}
                  >
                    {linkedTransactionsLoading ? 'Loading…' : 'Load more linked transactions'}
                  </Button>
                </div>
              )}
            </section>
            {hasReturnsAgainst && (
              <section className="tx-rel">
                <h3 className="tx-group-h">Returns against this sale</h3>
                <ul className="tx-rel-list">
                  {d.returns!.returns!.map((x) => {
                    const items = [...x.items, ...(additionalReturnItems[x.id] ?? [])];
                    const total = x.item_count ?? x.items.length;
                    return (
                      <li key={x.id}>
                        <div className="tx-rel-row">
                          <Link href={`/transactions/${x.id}`} className="tx-link">
                            Return on {x.business_date}
                          </Link>
                          <span className="tx-rel-amount">{caseMoney(x.amount, x.currency)}</span>
                        </div>
                        <small>
                          {items.map((i) => `${i.quantity} × ${i.item_code}`).join(', ')}
                          {x.reason ? ` · ${x.reason}` : ''}
                        </small>
                        {items.length < total && (
                          <div className="tx-detail-more">
                            <span className="hint">
                              Showing {items.length.toLocaleString()} of {total.toLocaleString()}{' '}
                              item lines
                            </span>
                            {returnItemsError[x.id] && (
                              <span role="alert">{returnItemsError[x.id]}</span>
                            )}
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={returnItemsLoading !== null}
                              onClick={() => void loadMoreReturnItems(x.id)}
                            >
                              {returnItemsLoading === x.id
                                ? 'Loading…'
                                : `Load next ${Math.min(100, total - items.length)} return items`}
                            </Button>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
                {d.returns!.returns_truncated && (
                  <div className="tx-detail-more">
                    <span className="hint">
                      Showing {d.returns!.returns!.length.toLocaleString()} of{' '}
                      {(d.returns!.returns_total ?? d.returns!.returns!.length).toLocaleString()}{' '}
                      returns
                    </span>
                    {moreReturnsError && <span role="alert">{moreReturnsError}</span>}
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={moreReturnsLoading}
                      onClick={() => void loadMoreReturns()}
                    >
                      {moreReturnsLoading ? 'Loading…' : 'Load more returns'}
                    </Button>
                  </div>
                )}
                {d.returns!.returns_access_limited && (
                  <Alert tone="warning">
                    Some linked returns are outside your Store access and are not shown here.
                  </Alert>
                )}
              </section>
            )}
            {d.adjustments.length > 0 && (
              <section className="tx-rel">
                <h3 className="tx-group-h">
                  Adjustments
                  <span className="tx-go tx-h-action">
                    <Link href="/corrections">All corrections</Link>
                  </span>
                </h3>
                {d.adjustments_truncated && (
                  <p className="hint">Showing the latest 200 adjustments.</p>
                )}
                <ul className="tx-rel-list">
                  {d.adjustments.map((a) => (
                    <li key={a.id}>
                      <div className="tx-rel-row">
                        <b>{humanizeKey(a.adjustment_type)}</b>
                        <Badge variant="secondary" size="sm">
                          {a.status}
                        </Badge>
                      </div>
                      <small>
                        {a.rationale} · {a.proposed_by} · {when(a.created_at)}
                      </small>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </Card>
          <div id="transaction-audit-trail">
            <TransactionAuditTrail transactionId={id} />
          </div>
        </aside>
      </div>

      {/* History, at the bottom: every correction proposed against this transaction. */}
      {history && history.changes.length > 0 && (
        <section className="case-panel" id="transaction-history" aria-label="History">
          <Card className="case-section">
            <h2>Change history</h2>
            <p className="hint">
              The source record is never edited. Each correction is shown with the value before and
              after it; only approved corrections change the value in use.
            </p>
            {history.truncated && (
              <p className="hint">
                Showing the first 200 corrections.{' '}
                <a href="#transaction-audit-trail">Review all changes in the audit trail</a>.
              </p>
            )}
            <DataTable
              rows={history.changes}
              rowKey={(c) => c.id}
              columns={[
                {
                  key: 'f',
                  header: 'Field',
                  primary: true,
                  csvValue: (c) => fieldLabel(c.field),
                  render: (c) => fieldLabel(c.field),
                },
                {
                  key: 'b',
                  header: 'Before',
                  csvValue: (c) => String(shown(c, c.before, history.currency)),
                  render: (c) => shown(c, c.before, history.currency),
                },
                {
                  key: 'a',
                  header: 'After',
                  csvValue: (c) =>
                    c.invalid ? 'Invalid value' : String(shown(c, c.after, history.currency)),
                  render: (c) =>
                    c.invalid ? (
                      <Badge variant="error" size="sm">
                        Invalid value
                      </Badge>
                    ) : (
                      shown(c, c.after, history.currency)
                    ),
                },
                {
                  key: 's',
                  header: 'Status',
                  csvValue: (c) => `${c.status}${c.applied ? '' : ' · not applied'}`,
                  render: (c) => (
                    <Badge
                      size="sm"
                      variant={
                        c.status === 'Approved'
                          ? 'success'
                          : c.status === 'Rejected'
                            ? 'error'
                            : 'warning'
                      }
                    >
                      {c.status}
                      {c.applied ? '' : ' · not applied'}
                    </Badge>
                  ),
                },
                {
                  key: 'w',
                  header: 'Who and why',
                  csvValue: (c) =>
                    `${c.rationale} · Proposed by ${c.proposed_by} · ${when(c.proposed_at)}${c.reviewed_by && c.reviewed_at ? ` · ${c.status.toLowerCase()} by ${c.reviewed_by} · ${when(c.reviewed_at)}` : ''}`,
                  render: (c) => (
                    <>
                      {c.rationale}
                      <small className="act-sub" style={{ display: 'block' }}>
                        Proposed by {c.proposed_by} · {when(c.proposed_at)}
                        {c.reviewed_by && c.reviewed_at
                          ? ` · ${c.status.toLowerCase()} by ${c.reviewed_by} · ${when(c.reviewed_at)}`
                          : ''}
                      </small>
                    </>
                  ),
                },
              ]}
              csvFileName={`transaction-${id}-correction-history-visible.csv`}
            />
          </Card>
        </section>
      )}

      {/* Comments, at the very bottom, after the history. */}
      <div className="case-panel" id="transaction-comments">
        <TransactionComments transactionId={id} refreshToken={auditRefreshVersion} />
      </div>

      {payloadOpen && src?.payload.text && (
        <Drawer
          title="Original payload as received"
          onClose={() => setPayloadOpen(false)}
          footer={<CopyButton value={src.payload.text} label="Copy payload" />}
        >
          {!src.payload.truncated && parsedPayload(src.payload.text) ? (
            <StructuredValue
              value={parsedPayload(src.payload.text)}
              raw={false}
              className="sd-payload"
            />
          ) : (
            <pre className="ex-pre">
              {src.payload.text}
              {src.payload.truncated ? '\n… truncated' : ''}
            </pre>
          )}
        </Drawer>
      )}
    </div>
  );
}

/** A small pencil button that opens the correction form for one value. */
function EditLink({ href, label }: { href: string; label: string }) {
  return (
    <Link href={href} className="tx-edit" aria-label={label} title={label}>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="M4 20h4L18.5 9.5a2.12 2.12 0 0 0-3-3L5 17v3Z"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
        <path d="m14 8 2.5 2.5" stroke="currentColor" strokeWidth="1.8" />
      </svg>
    </Link>
  );
}
