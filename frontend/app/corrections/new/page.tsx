'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api, caseMoney, money } from '@/lib/api';
import { useToast } from '@/components/Feedback';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Field,
  PageHeader,
  StructuredValue,
} from '@/components/ui';
import { SearchSelect } from '@/components/SearchSelect';
import { StoreSelect } from '@/components/StoreSelect';
import { useMe } from '@/components/MeProvider';
import { KINDS, describe, pretty } from '@/lib/corrections';
import type { Kind } from '@/lib/corrections';

type Tx = {
  id: string;
  business_date: string;
  transaction_type: string;
  signed_amount: string;
  currency: string;
  store_id: string;
  tender_type: string | null;
  payment_reference: string | null;
  customer_id: string | null;
  customer_identification_type: string | null;
  customer_details?: Record<string, string> | null;
  cashier_id: string | null;
  salesperson_id: string | null;
  customer_attributes: Record<string, string> | null;
  user_references: Record<string, string> | null;
  reference_field_definitions?: { code: string; name: string; level: string }[];
  paid_out_details?: Record<string, string> | null;
  reconciliation_status: string;
};
type Facets = {
  stores: string[];
  tenders: string[];
  transaction_types: string[];
  reference_fields?: { code: string; name: string; level: string }[];
};
type TenderCatalogItem = {
  code: string;
  name: string;
  active: boolean;
  tender_group: string;
  requires_reference: boolean;
};
type DraftLine = {
  item_code: string;
  description: string;
  quantity: string;
  unit_price: string;
  original_unit_price: string;
  price_override_reason: string;
  return_reason: string;
  item_type: string;
  item_status: string;
  selling_uom: string;
  uom_quantity: string;
  line_salesperson_id: string;
  swiped_or_scanned_at_pos: string;
  taxable: string;
  drop_ship: string;
  pump: string;
  recipient_state: string;
  recipient_country: string;
  reference_8: string;
  customer_order_no: string;
  customer_order_line_no: string;
  customer_order_date: string;
  media_id: string;
  selling_item: string;
  sales_type: string;
  fulfillment_order_no: string;
  return_warehouse: string;
  return_without_inventory: string;
  return_disposition: string;
  tax_rate: string;
  tax_code: string;
};
type CorrectionItemLine = {
  line_no: number;
  item_code: string;
  quantity: string;
  unit_price: string;
  original_unit_price?: string | null;
  price_override_reason?: string | null;
  return_reason?: string | null;
  gross_amount?: string;
  description: string | null;
  source_attributes: Record<string, string | number | boolean | null> | null;
  tax_code: string | null;
  tax_rate: string;
  tax_amount: string;
};
const editableItemAttributes = [
  ['customer_order_no', 'Customer order number'],
  ['customer_order_line_no', 'Customer order line'],
  ['customer_order_date', 'Customer order date', 'date'],
  ['sales_type', 'Sales type'],
  ['fulfillment_order_no', 'Fulfillment order number'],
  ['return_warehouse', 'Return warehouse'],
  ['return_disposition', 'Return disposition'],
  ['selling_uom', 'Selling UOM'],
  ['uom_quantity', 'UOM quantity', 'number'],
  ['department', 'Department'],
  ['line_salesperson_id', 'Line salesperson ID'],
  ['swiped_or_scanned_at_pos', 'Scanned at POS'],
] as const;
const customerDetailFields = [
  ['name', 'Customer name', 'text', 255],
  ['work_phone', 'Work phone', 'tel', 50],
  ['home_phone', 'Home phone', 'tel', 50],
  ['email', 'Email', 'email', 255],
  ['birthdate', 'Birthdate', 'date', 10],
  ['address_line_1', 'Address line 1', 'text', 255],
  ['address_line_2', 'Address line 2', 'text', 255],
  ['city', 'City', 'text', 100],
  ['state', 'State', 'text', 100],
  ['postal_code', 'Postal code', 'text', 30],
  ['country', 'Country', 'text', 100],
] as const;
type DraftTender = {
  tender_type: string;
  amount: string;
  reference: string;
  authorization: string;
};
type DraftDiscount = { kind: string; code: string; amount: string; line_no: string };
type TaxRow = {
  id: string;
  tax_code: string;
  tax_name: string;
  rate: string;
  taxable_amount: string;
  tax_amount: string;
};
type DiscountRow = {
  id: string;
  kind: string;
  code: string | null;
  description: string | null;
  line_no: number | null;
  amount: string;
};

const UTC_OFFSETS = Array.from({ length: 105 }, (_, index) => -720 + index * 15);

function formatUtcOffset(minutes: number) {
  const sign = minutes < 0 ? '−' : '+';
  const absolute = Math.abs(minutes);
  return `UTC${sign}${String(Math.floor(absolute / 60)).padStart(2, '0')}:${String(absolute % 60).padStart(2, '0')}`;
}

function eventTimestamp(localDateTime: string, offset: string) {
  if (!localDateTime || offset === '') return undefined;
  const minutes = Number(offset);
  const sign = minutes < 0 ? '-' : '+';
  const absolute = Math.abs(minutes);
  return `${localDateTime}:00${sign}${String(Math.floor(absolute / 60)).padStart(2, '0')}:${String(absolute % 60).padStart(2, '0')}`;
}

export default function NewCorrectionPage() {
  const { me } = useMe();
  if (me === undefined) {
    return (
      <div className="page-container">
        <p role="status">Checking correction access…</p>
      </div>
    );
  }
  const canProposeCorrection = [
    'admin',
    'finance',
    'it',
    'analyst',
  ].includes(me?.role ?? '');
  if (!canProposeCorrection) {
    return (
      <div className="page-container">
        <Link href="/corrections" className="back-link">
          ← All corrections
        </Link>
        <Alert tone="warning">
          This account has read-only access. A Sales Auditor can propose transaction changes.
        </Alert>
      </div>
    );
  }
  return <NewCorrectionForm />;
}

function NewCorrectionForm() {
  const router = useRouter();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [facets, setFacets] = useState<Facets>({
    stores: [],
    tenders: [],
    transaction_types: [],
  });
  const [tenderCatalog, setTenderCatalog] = useState<TenderCatalogItem[]>([]);
  const [addedTenderGroup, setAddedTenderGroup] = useState('');
  const [itemQuery, setItemQuery] = useState('');
  const [itemOptions, setItemOptions] = useState<{ value: string; label: string }[]>([]);
  const [selectedItemLines, setSelectedItemLines] = useState<CorrectionItemLine[]>([]);
  const [itemLookupReady, setItemLookupReady] = useState(false);
  const [itemLookupFailed, setItemLookupFailed] = useState(false);
  const [itemLookupAttempt, setItemLookupAttempt] = useState(0);
  const [selectedItemLineNo, setSelectedItemLineNo] = useState('');
  const [correctedItemQuantity, setCorrectedItemQuantity] = useState('');
  const [itemDetails, setItemDetails] = useState<Record<string, string>>({});
  const [selectedTenderLines, setSelectedTenderLines] = useState<
    {
      id: string;
      tender_type: string;
      amount: string;
      reference: string | null;
      source_attributes?: Record<string, string | number | boolean | null> | null;
    }[]
  >([]);
  const [selectedTenderId, setSelectedTenderId] = useState('');
  const [correctedTenderAmount, setCorrectedTenderAmount] = useState('');
  const [tenderLookupReady, setTenderLookupReady] = useState(false);
  const [tenderLookupFailed, setTenderLookupFailed] = useState(false);
  const [tenderLookupAttempt, setTenderLookupAttempt] = useState(0);
  const [selectedTaxRows, setSelectedTaxRows] = useState<TaxRow[]>([]);
  const [selectedTaxId, setSelectedTaxId] = useState('');
  const [selectedDiscountRows, setSelectedDiscountRows] = useState<DiscountRow[]>([]);
  const [selectedDiscountId, setSelectedDiscountId] = useState('');
  const [discountOperation, setDiscountOperation] = useState<'add' | 'update' | 'delete'>('update');
  const [discountKind, setDiscountKind] = useState('Promotion');
  const [discountCode, setDiscountCode] = useState('');
  const [discountDescription, setDiscountDescription] = useState('');
  const [discountLineNo, setDiscountLineNo] = useState('');
  const [discountAmount, setDiscountAmount] = useState('');
  const [taxCode, setTaxCode] = useState('');
  const [taxName, setTaxName] = useState('');
  const [taxRate, setTaxRate] = useState('');
  const [taxableAmount, setTaxableAmount] = useState('');
  const [taxAmount, setTaxAmount] = useState('');
  const [userReferenceField, setUserReferenceField] = useState('reference_1');
  const [paidOutField, setPaidOutField] = useState('vendor_number');
  const [clearUserReference, setClearUserReference] = useState(false);
  const [detailReferenceLevel, setDetailReferenceLevel] = useState<'Item' | 'Tender'>('Item');
  const [detailReferenceField, setDetailReferenceField] = useState('');
  const [clearDetailReference, setClearDetailReference] = useState(false);
  const [kind, setKind] = useState<Kind>('Amount');
  const [search, setSearch] = useState('');
  const [results, setResults] = useState<Tx[]>([]);
  const [searching, setSearching] = useState(false);
  const [picked, setPicked] = useState<Tx | null>(null);
  const [transactionId, setTransactionId] = useState('');
  const [sourceRecordId, setSourceRecordId] = useState('');
  const [returnCaseId, setReturnCaseId] = useState('');
  const [rationale, setRationale] = useState('');
  const [amount, setAmount] = useState('0');
  const [value, setValue] = useState('');
  const [store, setStore] = useState('');
  const [chainId, setChainId] = useState('');
  const [bannerId, setBannerId] = useState('');
  const chainManuallySet = useRef(false);
  const bannerManuallySet = useRef(false);
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [registerId, setRegisterId] = useState('');
  const [transactionNumber, setTransactionNumber] = useState('');
  const [transactionLocalDateTime, setTransactionLocalDateTime] = useState('');
  const [transactionUtcOffset, setTransactionUtcOffset] = useState('');
  const [customerId, setCustomerId] = useState('');
  const [customerIdentificationType, setCustomerIdentificationType] = useState('');
  const [customerDetails, setCustomerDetails] = useState<Record<string, string>>({});
  const [clearCustomerDetails, setClearCustomerDetails] = useState(false);
  const [customerFormTouched, setCustomerFormTouched] = useState(false);
  const [customerAttributeType, setCustomerAttributeType] = useState('');
  const [clearCustomerAttribute, setClearCustomerAttribute] = useState(false);
  const [cashierId, setCashierId] = useState('');
  const [salespersonId, setSalespersonId] = useState('');
  const [clearCashier, setClearCashier] = useState(false);
  const [clearSalesperson, setClearSalesperson] = useState(false);
  const [userReferences, setUserReferences] = useState(['', '', '', '']);
  const [customUserReferences, setCustomUserReferences] = useState<Record<string, string>>({});
  const [tender, setTender] = useState('Cash');
  const [addedTenderCode, setAddedTenderCode] = useState('');
  const [addedTenderReference, setAddedTenderReference] = useState('');
  const [addedTenderAuthorization, setAddedTenderAuthorization] = useState('');
  const [addedTenderCardDetails, setAddedTenderCardDetails] = useState({
    authorization_source: '',
    verification_type: '',
    mode_of_entry: '',
    special_condition: '',
  });
  const [addedItemQuantity, setAddedItemQuantity] = useState('1');
  const [addedItemPrice, setAddedItemPrice] = useState('');
  const [addedItemTaxCode, setAddedItemTaxCode] = useState('');
  const [addedItemTaxRate, setAddedItemTaxRate] = useState('0');
  const [addedItemTaxTreatment, setAddedItemTaxTreatment] = useState('');
  const [includedTaxRows, setIncludedTaxRows] = useState<TaxRow[]>([]);
  const [includedTaxLookupReady, setIncludedTaxLookupReady] = useState(false);
  const [includedTaxLookupFailed, setIncludedTaxLookupFailed] = useState(false);
  const [includedTaxLookupAttempt, setIncludedTaxLookupAttempt] = useState(0);
  const [addedItemDescription, setAddedItemDescription] = useState('');
  const [addedItemType, setAddedItemType] = useState('');
  const [addedItemDepartment, setAddedItemDepartment] = useState('');
  const [addedItemStatus, setAddedItemStatus] = useState('');
  const [addedItemUom, setAddedItemUom] = useState('');
  const [addedItemUomQuantity, setAddedItemUomQuantity] = useState('');
  const [manualLines, setManualLines] = useState<DraftLine[]>([]);
  const [manualTenders, setManualTenders] = useState<DraftTender[]>([]);
  const [manualDiscounts, setManualDiscounts] = useState<DraftDiscount[]>([]);
  const [transactionType, setTransactionType] = useState('Sale');
  const [missingSourceSystem, setMissingSourceSystem] = useState('POS');
  const [refundSource, setRefundSource] = useState('Processor');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const requestedKind = params.get('kind');
    if (requestedKind && KINDS.some((entry) => entry.key === requestedKind))
      setKind(requestedKind as Kind);
    if (params.has('transaction_id')) setTransactionId(params.get('transaction_id') ?? '');
    const caseId = params.get('case_id') ?? '';
    if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(caseId))
      setReturnCaseId(caseId);
    const sourceRecordId = params.get('source_record_id');
    if (sourceRecordId) {
      setSourceRecordId(sourceRecordId);
      setRationale(
        `Shopify financial revision review; quarantined source record: ${sourceRecordId}. `
      );
    }
    if (params.get('level') === 'Tender') setDetailReferenceLevel('Tender');
    if (params.get('level') === 'Item') setDetailReferenceLevel('Item');
    if (params.has('discount_id')) setSelectedDiscountId(params.get('discount_id') ?? '');
    if (params.has('line_no')) setSelectedItemLineNo(params.get('line_no') ?? '');
    if (params.has('attribute_type')) setCustomerAttributeType(params.get('attribute_type') ?? '');
    if (params.has('store')) setStore(params.get('store') ?? '');
    if (params.has('date')) setDate(params.get('date') ?? '');
    if (params.has('register')) setRegisterId(params.get('register') ?? '');
    if (params.has('transaction_number'))
      setTransactionNumber(params.get('transaction_number') ?? '');
    if (params.has('reference_field')) setDetailReferenceField(params.get('reference_field') ?? '');
  }, []);

  useEffect(() => {
    if (!store || !date) return;
    let active = true;
    api
      .get(`/api/transaction-adjustments/stores/${encodeURIComponent(store)}/context`, {
        params: { business_date: date },
      })
      .then(({ data }) => {
        if (!active) return;
        if (!chainManuallySet.current) setChainId(data.chain_id ?? '');
        if (!bannerManuallySet.current) setBannerId(data.banner_id ?? '');
      })
      .catch(() => {
        if (active) setError('Store chain and banner mapping could not be loaded.');
      });
    return () => {
      active = false;
    };
  }, [store, date]);

  useEffect(() => {
    api
      .get('/api/transaction-adjustments/transactions/facets')
      .then((r) => setFacets(r.data))
      .catch(() => {});
    api
      .get('/api/system-options/default-chain')
      .then(({ data }) => {
        if (!chainManuallySet.current) setChainId(data.chain_id ?? '');
      })
      .catch(() => {});
    api
      .get('/api/tender-types', { params: { active: true } })
      .then(({ data }) => {
        const items = Array.isArray(data.items) ? data.items : [];
        setTenderCatalog(items);
        if (items.length) setAddedTenderGroup(items[0].tender_group);
      })
      .catch(() => setTenderCatalog([]));
  }, []);

  useEffect(() => {
    const id = transactionId.trim();
    if (
      ![
        'Customer',
        'CustomerAttribute',
        'Employee',
        'Item',
        'Discount',
        'Tender',
        'TenderAmount',
        'Reference',
        'DeleteTransaction',
        'ItemAddition',
        'TenderAddition',
        'UserReference',
        'DetailReference',
      ].includes(kind)
    )
      return;
    if (id.length !== 36) {
      setPicked(null);
      return;
    }
    setPicked(null);
    let active = true;
    api
      .get<Tx>(`/api/transaction-adjustments/transactions/${id}`)
      .then(({ data }) => {
        if (active) setPicked(data);
      })
      .catch((e: any) => {
        if (active)
          setError(e?.response?.data?.detail ?? 'Transaction details could not be loaded.');
      });
    return () => {
      active = false;
    };
  }, [kind, transactionId]);

  useEffect(() => {
    if (kind === 'Customer' && picked?.id === transactionId.trim() && !customerFormTouched) {
      setCustomerDetails(picked.customer_details ?? {});
      setClearCustomerDetails(false);
    }
  }, [kind, picked, transactionId, customerFormTouched]);

  useEffect(() => {
    const query = itemQuery.trim();
    if (query.length < 2) {
      setItemOptions([]);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      api
        .get('/api/transaction-adjustments/items/search', { params: { q: query, limit: 50 } })
        .then((response) => {
          if (!cancelled) {
            setItemOptions(
              response.data.items.map((item: { code: string; name: string }) => ({
                value: item.code,
                label: `${item.code} · ${item.name}`,
              }))
            );
          }
        })
        .catch((e: any) => {
          if (!cancelled)
            setError(e?.response?.data?.detail ?? 'Unable to search item references.');
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [itemQuery]);

  useEffect(() => {
    const id = transactionId.trim();
    setItemLookupReady(false);
    setItemLookupFailed(false);
    setSelectedItemLines([]);
    const needsItems =
      ['Item', 'ItemAddition', 'ItemDetails', 'ItemQuantity', 'TaxLine', 'Discount'].includes(
        kind
      ) ||
      (kind === 'DetailReference' && detailReferenceLevel === 'Item');
    if (!needsItems || id.length !== 36) {
      setSelectedItemLines([]);
      return;
    }
    let active = true;
    api
      .get<{
        items: CorrectionItemLine[];
      }>(`/api/transactions/${id}/item-lines`)
      .then(({ data }) => {
        if (!active) return;
        if (
          !Array.isArray(data?.items) ||
          (kind === 'ItemAddition' &&
            data.items.some(
              (line) =>
                !line ||
                !Number.isInteger(Number(line.line_no)) ||
                !Number.isFinite(Number(line.quantity)) ||
                !Number.isFinite(Number(line.unit_price)) ||
                !Number.isFinite(Number(line.tax_amount))
            ))
        )
          throw new Error('Transaction item details are incomplete. Retry the lookup.');
        setSelectedItemLines(data.items);
        setItemLookupReady(true);
        setSelectedItemLineNo((current) =>
          data.items.some((line) => String(line.line_no) === current)
            ? current
            : String(data.items[0]?.line_no ?? '')
        );
      })
      .catch((e: any) => {
        if (active) {
          setSelectedItemLines([]);
          setSelectedItemLineNo('');
          setItemLookupFailed(true);
          setError(
            e?.response?.data?.detail ??
              (e instanceof Error ? e.message : 'Transaction item lines could not be loaded.')
          );
        }
      });
    return () => {
      active = false;
    };
  }, [detailReferenceLevel, itemLookupAttempt, kind, transactionId]);

  useEffect(() => {
    if (kind !== 'ItemDetails') return;
    const line = selectedItemLines.find((item) => String(item.line_no) === selectedItemLineNo);
    if (!line) return;
    const attributes = line.source_attributes ?? {};
    setItemDetails({
      unit_price: line.unit_price ?? '',
      original_unit_price: line.original_unit_price ?? '',
      price_override_reason: line.price_override_reason ?? '',
      return_reason: line.return_reason ?? '',
      ...Object.fromEntries(
        editableItemAttributes.map(([key]) => [
          key,
          attributes[key] == null ? '' : String(attributes[key]),
        ])
      ),
      return_without_inventory:
        attributes.return_without_inventory == null
          ? ''
          : String(attributes.return_without_inventory),
    });
  }, [kind, selectedItemLineNo, selectedItemLines]);

  useEffect(() => {
    if (kind !== 'TaxLine') return;
    const line = selectedItemLines.find((item) => String(item.line_no) === selectedItemLineNo);
    if (!line) return;
    setTaxCode(line.tax_code ?? '');
    setTaxRate(String(Number(line.tax_rate) * 100));
    setTaxAmount(line.tax_amount);
  }, [kind, selectedItemLines, selectedItemLineNo]);

  useEffect(() => {
    const id = transactionId.trim();
    setIncludedTaxRows([]);
    setIncludedTaxLookupReady(false);
    setIncludedTaxLookupFailed(false);
    if (kind !== 'ItemAddition' || addedItemTaxTreatment !== 'included' || id.length !== 36) return;
    let active = true;
    api
      .get<{ items: TaxRow[] }>(`/api/transactions/${id}/tax-lines`)
      .then(({ data }) => {
        if (!active) return;
        if (
          !Array.isArray(data?.items) ||
          data.items.some(
            (row) => !row || typeof row.tax_code !== 'string' || !Number.isFinite(Number(row.rate))
          )
        )
          throw new Error('Transaction tax summary is incomplete. Retry the lookup.');
        setIncludedTaxRows(data.items);
        setIncludedTaxLookupReady(true);
      })
      .catch(() => {
        if (active) {
          setIncludedTaxRows([]);
          setIncludedTaxLookupFailed(true);
        }
      });
    return () => {
      active = false;
    };
  }, [addedItemTaxTreatment, includedTaxLookupAttempt, kind, transactionId]);

  useEffect(() => {
    if (kind !== 'ItemQuantity') return;
    const line = selectedItemLines.find((item) => String(item.line_no) === selectedItemLineNo);
    if (line) setCorrectedItemQuantity(String(Math.abs(Number(line.quantity))));
  }, [kind, selectedItemLines, selectedItemLineNo]);

  useEffect(() => {
    const id = transactionId.trim();
    setSelectedDiscountRows([]);
    if (kind !== 'Discount' || id.length !== 36) {
      setSelectedDiscountRows([]);
      return;
    }
    let active = true;
    api
      .get<{ items: DiscountRow[] }>(`/api/transactions/${id}/discount-lines`)
      .then(({ data }) => {
        if (!active) return;
        setSelectedDiscountRows(data.items);
        setSelectedDiscountId((current) =>
          data.items.some((row) => row.id === current) ? current : (data.items[0]?.id ?? '')
        );
      })
      .catch((e: any) => {
        if (active) {
          setSelectedDiscountRows([]);
          setSelectedDiscountId('');
          setError(e?.response?.data?.detail ?? 'Transaction discounts could not be loaded.');
        }
      });
    return () => {
      active = false;
    };
  }, [kind, transactionId]);

  useEffect(() => {
    if (discountOperation === 'add') return;
    const row = selectedDiscountRows.find((item) => item.id === selectedDiscountId);
    if (!row) return;
    setDiscountKind(row.kind);
    setDiscountCode(row.code ?? '');
    setDiscountDescription(row.description ?? '');
    setDiscountLineNo(row.line_no ? String(row.line_no) : '');
    setDiscountAmount(row.amount);
  }, [kind, discountOperation, selectedDiscountRows, selectedDiscountId]);

  useEffect(() => {
    const id = transactionId.trim();
    setSelectedTaxRows([]);
    setSelectedTaxId('');
    if (kind !== 'TaxDetail' || id.length !== 36) {
      setSelectedTaxRows([]);
      setSelectedTaxId('');
      return;
    }
    let active = true;
    api
      .get<{ items: TaxRow[] }>(`/api/transactions/${id}/tax-lines`)
      .then(({ data }) => {
        if (!active) return;
        setSelectedTaxRows(data.items);
        const next = data.items[0];
        setSelectedTaxId(next?.id ?? '');
        setTaxCode(next?.tax_code ?? '');
        setTaxName(next?.tax_name ?? '');
        setTaxRate(next ? String(Number(next.rate) * 100) : '');
        setTaxableAmount(next?.taxable_amount ?? '');
        setTaxAmount(next?.tax_amount ?? '');
      })
      .catch((e: any) => {
        if (active) {
          setSelectedTaxRows([]);
          setSelectedTaxId('');
          setError(e?.response?.data?.detail ?? 'Transaction tax rows could not be loaded.');
        }
      });
    return () => {
      active = false;
    };
  }, [kind, transactionId]);

  useEffect(() => {
    const id = transactionId.trim();
    setTenderLookupReady(false);
    setTenderLookupFailed(false);
    setSelectedTenderLines([]);
    setSelectedTenderId('');
    setCorrectedTenderAmount('');
    const needsTenders =
      ['Tender', 'TenderAmount', 'Reference', 'TenderAddition'].includes(kind) ||
      (kind === 'DetailReference' && detailReferenceLevel === 'Tender');
    if (!needsTenders || id.length !== 36) {
      setSelectedTenderLines([]);
      setSelectedTenderId('');
      return;
    }
    let active = true;
    api
      .get<{
        items: {
          id: string;
          tender_type: string;
          amount: string;
          reference: string | null;
          source_attributes?: Record<string, string | number | boolean | null> | null;
        }[];
      }>(`/api/transactions/${id}/tender-lines`)
      .then(({ data }) => {
        if (!active) return;
        if (
          !Array.isArray(data?.items) ||
          data.items.some(
            (line) =>
              !line ||
              typeof line.id !== 'string' ||
              typeof line.tender_type !== 'string' ||
              !Number.isFinite(Number(line.amount)) ||
              Math.abs(Number(line.amount) * 100 - Math.round(Number(line.amount) * 100)) >= 1e-8
          )
        ) {
          throw new Error('Transaction tender details are incomplete. Retry the lookup.');
        }
        setSelectedTenderLines(data.items);
        setTenderLookupReady(true);
        if (kind === 'TenderAmount' && data.items.length === 1)
          setCorrectedTenderAmount(data.items[0].amount);
        setSelectedTenderId((current) => {
          if (data.items.length === 1) return data.items[0].id;
          return data.items.some((line) => line.id === current) ? current : '';
        });
      })
      .catch((e: any) => {
        if (active) {
          setSelectedTenderLines([]);
          setSelectedTenderId('');
          setTenderLookupFailed(true);
          setError(
            e?.response?.data?.detail ??
              (e instanceof Error ? e.message : 'Transaction tenders could not be loaded.')
          );
        }
      });
    return () => {
      active = false;
    };
  }, [detailReferenceLevel, kind, transactionId, tenderLookupAttempt]);

  const missing = kind === 'MissingTransaction';
  const active = KINDS.find((x) => x.key === kind)!;
  const hasPrecision = (value: string, places: number) => {
    const parsed = Number(value);
    const scaled = parsed * 10 ** places;
    return Number.isFinite(parsed) && Math.abs(scaled - Math.round(scaled)) < 1e-8;
  };
  const itemDetailsChanges = useMemo(() => {
    const line = selectedItemLines.find((item) => String(item.line_no) === selectedItemLineNo);
    if (!line) return {};
    const changes: Record<string, unknown> = {};
    const unitPrice = itemDetails.unit_price?.trim() ?? '';
    if (
      unitPrice &&
      Number.isFinite(Number(unitPrice)) &&
      Number(unitPrice) !== Number(line.unit_price)
    )
      changes.unit_price = unitPrice;
    const originalPrice = itemDetails.original_unit_price?.trim() ?? '';
    const normalizedOriginalPrice = originalPrice ? originalPrice : null;
    if (
      (normalizedOriginalPrice == null && line.original_unit_price != null) ||
      (normalizedOriginalPrice != null &&
        Number(normalizedOriginalPrice) !== Number(line.original_unit_price))
    )
      changes.original_unit_price = normalizedOriginalPrice;
    for (const field of ['price_override_reason', 'return_reason'] as const) {
      const next = itemDetails[field]?.trim() || null;
      const current = line[field] || null;
      if (next !== current) changes[field] = next;
    }
    const sourceAttributes: Record<string, unknown> = {};
    for (const [field] of editableItemAttributes) {
      const raw = itemDetails[field]?.trim() ?? '';
      const next = field === 'uom_quantity' ? (raw ? Number(raw) : null) : raw || null;
      const current = line.source_attributes?.[field] ?? null;
      if (next !== current && String(next ?? '') !== String(current ?? ''))
        sourceAttributes[field] = next;
    }
    const inventory = itemDetails.return_without_inventory ?? '';
    const nextInventory = inventory === '' ? null : inventory === 'true';
    const currentInventory = line.source_attributes?.return_without_inventory ?? null;
    if (nextInventory !== currentInventory)
      sourceAttributes.return_without_inventory = nextInventory;
    if (Object.keys(sourceAttributes).length) changes.source_attributes = sourceAttributes;
    return changes;
  }, [itemDetails, selectedItemLineNo, selectedItemLines]);
  const receiptPreview = useMemo(() => {
    const cents = (value: number) => Math.round((value + Number.EPSILON) * 100) / 100;
    const gross = manualLines.reduce(
      (sum, line) => sum + cents(Number(line.quantity || 0) * Number(line.unit_price || 0)),
      0
    );
    const tax = manualLines.reduce((sum, line) => {
      const lineGross = cents(Number(line.quantity || 0) * Number(line.unit_price || 0));
      return sum + cents((lineGross * Number(line.tax_rate || 0)) / 100);
    }, 0);
    const discounts = manualDiscounts.reduce((sum, row) => sum + Number(row.amount || 0), 0);
    const tendered = manualTenders.reduce((sum, row) => sum + Number(row.amount || 0), 0);
    const expected = cents(gross - discounts + tax);
    const totalVariance = cents(expected - Number(amount || 0));
    const tenderVariance = cents(tendered - Number(amount || 0));
    return { gross, tax, discounts, tendered, expected, totalVariance, tenderVariance };
  }, [manualLines, manualDiscounts, manualTenders, amount]);
  const payload = useMemo(() => {
    if (kind === 'DeleteTransaction') return { confirmation: 'DELETE' };
    if (kind === 'MissingTransaction') {
      const lines = manualLines
        .filter((line) => line.item_code.trim() && line.quantity && line.unit_price)
        .map((line) => {
          const quantity = Number(line.quantity);
          const unitPrice = Number(line.unit_price);
          const taxRate = Number(line.tax_rate || 0) / 100;
          const gross = Math.round((quantity * unitPrice + Number.EPSILON) * 100) / 100;
          const tax = Math.round((gross * taxRate + Number.EPSILON) * 100) / 100;
          const customerOrderAttributes = {
            ...(line.item_type.trim() ? { item_type: line.item_type.trim() } : {}),
            ...(line.item_status.trim() ? { item_status: line.item_status.trim() } : {}),
            ...(line.selling_uom.trim() ? { selling_uom: line.selling_uom.trim() } : {}),
            ...(line.uom_quantity.trim() ? { uom_quantity: Number(line.uom_quantity) } : {}),
            ...(line.line_salesperson_id.trim()
              ? { salesperson_id: line.line_salesperson_id.trim() }
              : {}),
            ...(line.swiped_or_scanned_at_pos
              ? { swiped_or_scanned_at_pos: line.swiped_or_scanned_at_pos === 'true' }
              : {}),
            ...(line.taxable ? { taxable: line.taxable === 'true' } : {}),
            ...(line.drop_ship ? { drop_ship: line.drop_ship === 'true' } : {}),
            ...(line.pump.trim() ? { pump: line.pump.trim() } : {}),
            ...(line.recipient_state.trim()
              ? { recipient_state: line.recipient_state.trim() }
              : {}),
            ...(line.recipient_country.trim()
              ? { recipient_country: line.recipient_country.trim() }
              : {}),
            ...(line.reference_8.trim() ? { reference_8: line.reference_8.trim() } : {}),
            ...(line.customer_order_no.trim()
              ? { customer_order_no: line.customer_order_no.trim() }
              : {}),
            ...(line.customer_order_line_no.trim()
              ? { customer_order_line_no: line.customer_order_line_no.trim() }
              : {}),
            ...(line.customer_order_date ? { customer_order_date: line.customer_order_date } : {}),
            ...(line.media_id.trim() ? { media_id: line.media_id.trim() } : {}),
            ...(line.selling_item.trim() ? { selling_item: line.selling_item.trim() } : {}),
            ...(line.sales_type.trim() ? { sales_type: line.sales_type.trim() } : {}),
            ...(line.fulfillment_order_no.trim()
              ? { fulfillment_order_no: line.fulfillment_order_no.trim() }
              : {}),
            ...(line.return_warehouse.trim()
              ? { return_warehouse: line.return_warehouse.trim() }
              : {}),
            ...(line.return_without_inventory
              ? { return_without_inventory: line.return_without_inventory === 'true' }
              : {}),
            ...(line.return_disposition.trim()
              ? { return_disposition: line.return_disposition.trim() }
              : {}),
          };
          return {
            item_code: line.item_code.trim(),
            description: line.description.trim() || undefined,
            quantity,
            unit_price: unitPrice,
            ...(line.original_unit_price.trim()
              ? { original_unit_price: Number(line.original_unit_price) }
              : {}),
            ...(line.price_override_reason.trim()
              ? { price_override_reason: line.price_override_reason.trim() }
              : {}),
            ...(line.return_reason.trim() && ['Return', 'Refund'].includes(transactionType)
              ? { return_reason: line.return_reason.trim() }
              : {}),
            ...(Object.keys(customerOrderAttributes).length
              ? { source_attributes: customerOrderAttributes }
              : {}),
            gross_amount: gross,
            tax_rate: taxRate,
            tax_amount: tax,
            tax_code: line.tax_code.trim() || undefined,
          };
        });
      const tenders = manualTenders
        .filter((row) => row.amount && Number(row.amount) > 0)
        .map((row) => ({
          tender_type: row.tender_type,
          amount: Number(row.amount),
          reference: row.reference.trim() || undefined,
          authorization: row.authorization.trim() || undefined,
        }));
      const discounts = manualDiscounts
        .filter((row) => row.amount && Number(row.amount) > 0)
        .map((row) => ({
          kind: row.kind,
          code: row.code.trim() || undefined,
          ...(row.line_no ? { line_no: Number(row.line_no) } : {}),
          amount: Number(row.amount),
        }));
      const references = [
        ...userReferences.map((value, index) => ({ field: index + 1, value: value.trim() })),
        ...(facets?.reference_fields ?? [])
          .filter((field) => field.level === 'Transaction')
          .map((field) => ({
            field: field.code,
            value: customUserReferences[field.code]?.trim() ?? '',
          })),
      ].filter((reference) => reference.value);
      return {
        business_date: date,
        ...(eventTimestamp(transactionLocalDateTime, transactionUtcOffset)
          ? { event_timestamp: eventTimestamp(transactionLocalDateTime, transactionUtcOffset) }
          : {}),
        store_id: store,
        ...(chainId.trim() ? { chain_id: chainId.trim() } : {}),
        ...(bannerId.trim() ? { banner_id: bannerId.trim() } : {}),
        register_id: registerId || undefined,
        transaction_number: transactionNumber || undefined,
        customer_id: customerId.trim() || undefined,
        customer_identification_type: customerIdentificationType.trim() || undefined,
        ...(Object.values(customerDetails).some((entry) => entry.trim())
          ? {
              customer_details: Object.fromEntries(
                Object.entries(customerDetails)
                  .filter(([, entry]) => entry.trim())
                  .map(([key, entry]) => [key, entry.trim()])
              ),
            }
          : {}),
        cashier_id: cashierId.trim() || undefined,
        salesperson_id: salespersonId.trim() || undefined,
        ...(references.length ? { user_references: references } : {}),
        amount: Number(amount),
        transaction_type: transactionType,
        ...(['Sale', 'Return'].includes(transactionType)
          ? { source_system: missingSourceSystem }
          : {}),
        ...(transactionType === 'Refund' ? { source_system: refundSource } : {}),
        tender_type: tenders[0]?.tender_type ?? tender,
        ...(lines.length ? { lines } : {}),
        ...(tenders.length ? { tenders } : {}),
        ...(discounts.length ? { discounts } : {}),
      };
    }
    if (kind === 'Amount') return { amount_delta: Number(amount) };
    if (kind === 'Tender')
      return { tender_type: value, ...(selectedTenderId ? { tender_id: selectedTenderId } : {}) };
    if (kind === 'TenderAmount') {
      const line = selectedTenderLines.find((item) => item.id === selectedTenderId);
      return line
        ? {
            tender_id: line.id,
            amount: Number(correctedTenderAmount),
            before_amount: line.amount,
          }
        : {};
    }
    if (kind === 'TenderAddition')
      return {
        tender_type: value,
        amount,
        ...(addedTenderCode ? { client_tender_code: addedTenderCode } : {}),
        ...(addedTenderReference.trim() ? { reference: addedTenderReference.trim() } : {}),
        ...(addedTenderAuthorization.trim()
          ? { authorization: addedTenderAuthorization.trim() }
          : {}),
        ...(addedTenderGroup === 'Card' &&
        Object.values(addedTenderCardDetails).some((detail) => detail.trim())
          ? {
              source_attributes: Object.fromEntries(
                Object.entries(addedTenderCardDetails)
                  .map(([key, detail]) => [key, detail.trim()])
                  .filter(([, detail]) => detail)
              ),
            }
          : {}),
      };
    if (kind === 'ItemAddition')
      return {
        item_code: value.trim(),
        quantity: addedItemQuantity,
        unit_price: addedItemPrice,
        ...(addedItemDescription.trim() ? { description: addedItemDescription.trim() } : {}),
        ...(addedItemType.trim() ||
        addedItemDepartment.trim() ||
        addedItemStatus ||
        addedItemUom.trim() ||
        addedItemUomQuantity
          ? {
              source_attributes: {
                ...(addedItemType.trim() ? { item_type: addedItemType.trim() } : {}),
                ...(addedItemDepartment.trim() ? { department: addedItemDepartment.trim() } : {}),
                ...(addedItemStatus ? { item_status: addedItemStatus } : {}),
                ...(addedItemUom.trim() ? { selling_uom: addedItemUom.trim() } : {}),
                ...(addedItemUomQuantity ? { uom_quantity: Number(addedItemUomQuantity) } : {}),
              },
            }
          : {}),
        ...(addedItemTaxCode.trim() ? { tax_code: addedItemTaxCode.trim() } : {}),
        tax_rate: String(Number(addedItemTaxRate) / 100),
        ...(Number(addedItemTaxRate) > 0 ? { tax_summary_treatment: addedItemTaxTreatment } : {}),
      };
    if (kind === 'ItemQuantity')
      return { line_no: Number(selectedItemLineNo), quantity: correctedItemQuantity };
    if (kind === 'ItemDetails')
      return {
        line_no: Number(selectedItemLineNo),
        fields: itemDetailsChanges,
      };
    if (kind === 'Tax') return { tax_delta: Number(amount) };
    if (kind === 'TaxDetail')
      return {
        tax_id: selectedTaxId,
        tax_code: taxCode.trim(),
        tax_name: taxName.trim(),
        rate: String(Number(taxRate) / 100),
        taxable_amount: taxableAmount,
        tax_amount: taxAmount,
      };
    if (kind === 'TaxLine')
      return {
        line_no: Number(selectedItemLineNo),
        tax_code: taxCode.trim() || null,
        rate: String(Number(taxRate) / 100),
        tax_amount: taxAmount,
      };
    if (kind === 'Discount')
      return discountOperation === 'delete'
        ? { operation: 'delete', discount_id: selectedDiscountId }
        : {
            operation: discountOperation,
            ...(discountOperation === 'update' ? { discount_id: selectedDiscountId } : {}),
            kind: discountKind,
            code: discountCode.trim() || null,
            description: discountDescription.trim() || null,
            line_no: discountLineNo ? Number(discountLineNo) : null,
            amount: discountAmount,
          };
    if (kind === 'Reference')
      return { reference: value, ...(selectedTenderId ? { tender_id: selectedTenderId } : {}) };
    if (kind === 'Customer')
      return {
        ...(customerId.trim() ? { customer_id: customerId.trim() } : {}),
        ...(customerIdentificationType.trim()
          ? { customer_identification_type: customerIdentificationType.trim() }
          : {}),
        ...(clearCustomerDetails
          ? { customer_details: {}, clear_customer_details: true }
          : Object.values(customerDetails).some((entry) => entry.trim())
            ? {
                customer_details: Object.fromEntries(
                  Object.entries(customerDetails)
                    .filter(([, entry]) => entry.trim())
                    .map(([key, entry]) => [key, entry.trim()])
                ),
              }
            : {}),
      };
    if (kind === 'Employee')
      return {
        ...(clearCashier
          ? { cashier_id: null }
          : cashierId.trim()
            ? { cashier_id: cashierId.trim() }
            : {}),
        ...(clearSalesperson
          ? { salesperson_id: null }
          : salespersonId.trim()
            ? { salesperson_id: salespersonId.trim() }
            : {}),
      };
    if (kind === 'CustomerAttribute')
      return {
        attribute_type: customerAttributeType.trim(),
        value: clearCustomerAttribute ? '' : value.trim(),
      };
    if (kind === 'UserReference')
      return {
        reference_field: userReferenceField,
        value: clearUserReference ? '' : value.trim(),
      };
    if (kind === 'DetailReference')
      return {
        level: detailReferenceLevel,
        reference_field: detailReferenceField,
        ...(detailReferenceLevel === 'Item'
          ? { line_no: Number(selectedItemLineNo) }
          : { tender_id: selectedTenderId }),
        value: clearDetailReference ? '' : value.trim(),
      };
    if (kind === 'PaidOutDetail') return { field: paidOutField, value: value.trim() };
    return { item: value, line_no: Number(selectedItemLineNo) };
  }, [
    kind,
    date,
    store,
    registerId,
    transactionNumber,
    transactionLocalDateTime,
    transactionUtcOffset,
    customerId,
    customerIdentificationType,
    customerDetails,
    clearCustomerDetails,
    customerAttributeType,
    clearCustomerAttribute,
    cashierId,
    salespersonId,
    clearCashier,
    clearSalesperson,
    userReferences,
    customUserReferences,
    facets,
    amount,
    transactionType,
    missingSourceSystem,
    refundSource,
    tender,
    manualLines,
    manualTenders,
    manualDiscounts,
    value,
    selectedItemLineNo,
    itemDetailsChanges,
    correctedItemQuantity,
    selectedTenderId,
    selectedTenderLines,
    correctedTenderAmount,
    addedTenderCode,
    addedTenderReference,
    addedTenderAuthorization,
    addedTenderGroup,
    addedTenderCardDetails,
    addedItemQuantity,
    addedItemPrice,
    addedItemTaxCode,
    addedItemTaxRate,
    addedItemTaxTreatment,
    addedItemDescription,
    addedItemType,
    addedItemDepartment,
    addedItemStatus,
    addedItemUom,
    addedItemUomQuantity,
    selectedTaxId,
    selectedDiscountId,
    discountOperation,
    discountKind,
    discountCode,
    discountDescription,
    discountLineNo,
    discountAmount,
    taxCode,
    taxName,
    taxRate,
    taxableAmount,
    taxAmount,
    userReferenceField,
    clearUserReference,
    detailReferenceLevel,
    detailReferenceField,
    clearDetailReference,
    paidOutField,
  ]);
  const itemCorrectionContextReady = Boolean(
    picked &&
    picked.id === transactionId.trim() &&
    picked.store_id?.trim() &&
    /^\d{4}-\d{2}-\d{2}$/.test(picked.business_date) &&
    typeof picked.signed_amount === 'string' &&
    picked.signed_amount.trim() !== '' &&
    Number.isFinite(Number(picked.signed_amount)) &&
    /^[A-Z]{3}$/.test(picked.currency)
  );
  const itemAdditionImpact = (() => {
    if (!picked || !itemLookupReady) return null;
    const quantity = Number(addedItemQuantity);
    const unitPrice = Number(addedItemPrice);
    const taxPercent = Number(addedItemTaxRate);
    const direction = picked.transaction_type === 'Return' ? -1 : 1;
    const newGross = quantity * unitPrice;
    const newTax = (newGross * taxPercent) / 100;
    const currentGross = selectedItemLines.reduce(
      (sum, line) =>
        sum +
        (line.gross_amount != null
          ? Number(line.gross_amount)
          : Number(line.quantity) * Number(line.unit_price)),
      0
    );
    const centExact = (value: number) =>
      Number.isFinite(value) && Math.abs(value * 100 - Math.round(value * 100)) < 1e-8;
    const amountsAreCentExact =
      centExact(currentGross) &&
      centExact(newGross) &&
      centExact(newTax) &&
      hasPrecision(addedItemTaxRate, 2);
    return {
      valid: amountsAreCentExact,
      currentGrossCents: Math.round(currentGross * 100),
      addedGrossCents: Math.round(newGross * 100) * direction,
      addedTaxCents: Math.round(newTax * 100) * direction,
      resultingGrossCents: Math.round(currentGross * 100) + Math.round(newGross * 100) * direction,
      currentLineCount: selectedItemLines.length,
      resultingLineCount: selectedItemLines.length + 1,
    };
  })();
  const includedTaxSummaryExists = includedTaxRows.some(
    (row) =>
      row.tax_code === addedItemTaxCode.trim() &&
      Number(row.rate).toFixed(4) === (Number(addedItemTaxRate) / 100).toFixed(4)
  );
  const tenderAdditionImpact = (() => {
    if (
      !picked ||
      !Number.isFinite(Number(picked.signed_amount)) ||
      !hasPrecision(picked.signed_amount, 2) ||
      selectedTenderLines.some(
        (line) => !Number.isFinite(Number(line.amount)) || !hasPrecision(line.amount, 2)
      ) ||
      !hasPrecision(amount, 2) ||
      !Number.isFinite(Number(amount))
    )
      return null;
    const transactionCents = Math.round(Number(picked.signed_amount) * 100);
    const existingTenderCents = selectedTenderLines.reduce(
      (sum, line) => sum + Math.round(Number(line.amount) * 100),
      0
    );
    const direction = picked.transaction_type === 'Return' ? -1 : 1;
    const proposedTenderCents = Math.round(Number(amount) * 100) * direction;
    const resultingTenderCents = existingTenderCents + proposedTenderCents;
    return {
      transactionCents,
      existingTenderCents,
      proposedTenderCents,
      resultingTenderCents,
      varianceCents: transactionCents - resultingTenderCents,
    };
  })();
  const tenderAmountImpact = (() => {
    const line = selectedTenderLines.find((entry) => entry.id === selectedTenderId);
    if (
      !picked ||
      !line ||
      !correctedTenderAmount.trim() ||
      !Number.isFinite(Number(picked.signed_amount)) ||
      !hasPrecision(picked.signed_amount, 2) ||
      !hasPrecision(line.amount, 2) ||
      !hasPrecision(correctedTenderAmount, 2) ||
      !Number.isFinite(Number(correctedTenderAmount))
    )
      return null;
    const transactionCents = Math.round(Number(picked.signed_amount) * 100);
    const currentTenderCents = selectedTenderLines.reduce(
      (sum, tenderLine) => sum + Math.round(Number(tenderLine.amount) * 100),
      0
    );
    const resultingTenderCents =
      currentTenderCents -
      Math.round(Number(line.amount) * 100) +
      Math.round(Number(correctedTenderAmount) * 100);
    return {
      transactionCents,
      currentTenderCents,
      resultingTenderCents,
      varianceCents: transactionCents - resultingTenderCents,
    };
  })();
  const valid =
    !!rationale.trim() &&
    (!['ItemAddition', 'TenderAddition'].includes(kind) ||
      (picked?.id === transactionId.trim() &&
        ['Sale', 'Return'].includes(picked.transaction_type))) &&
    (missing
      ? !!store.trim() &&
        Number.isFinite(Number(amount)) &&
        Number(amount) > 0 &&
        hasPrecision(amount, 2) &&
        (!transactionLocalDateTime ||
          /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(transactionLocalDateTime)) &&
        (!transactionLocalDateTime || transactionUtcOffset !== '') &&
        (!transactionUtcOffset || !!transactionLocalDateTime)
      : !!transactionId.trim()) &&
    (!missing ||
      (manualLines.every(
        (line) =>
          line.item_code.trim() &&
          line.quantity.trim() &&
          line.unit_price.trim() &&
          Number(line.quantity) > 0 &&
          hasPrecision(line.quantity, 3) &&
          Number.isFinite(Number(line.unit_price)) &&
          hasPrecision(line.unit_price, 2) &&
          Number(line.unit_price) >= 0 &&
          (!line.original_unit_price.trim() ||
            (Number.isFinite(Number(line.original_unit_price)) &&
              hasPrecision(line.original_unit_price, 2) &&
              Number(line.original_unit_price) >= 0)) &&
          line.price_override_reason.length <= 255 &&
          line.return_reason.length <= 255 &&
          [
            line.item_type,
            line.item_status,
            line.selling_uom,
            line.line_salesperson_id,
            line.pump,
            line.recipient_state,
            line.recipient_country,
            line.reference_8,
          ].every((field) => field.length <= 255) &&
          (!line.uom_quantity.trim() ||
            (Number.isFinite(Number(line.uom_quantity)) &&
              Number(line.uom_quantity) > 0 &&
              hasPrecision(line.uom_quantity, 3))) &&
          [
            line.customer_order_no,
            line.customer_order_line_no,
            line.media_id,
            line.selling_item,
            line.sales_type,
            line.fulfillment_order_no,
            line.return_warehouse,
            line.return_disposition,
          ].every((field) => field.length <= 255) &&
          (!line.customer_order_date || /^\d{4}-\d{2}-\d{2}$/.test(line.customer_order_date)) &&
          hasPrecision(line.tax_rate || '0', 2) &&
          Number(line.tax_rate || 0) >= 0 &&
          Number(line.tax_rate || 0) <= 100
      ) &&
        manualTenders.every(
          (row) =>
            row.amount &&
            Number.isFinite(Number(row.amount)) &&
            hasPrecision(row.amount, 2) &&
            Number(row.amount) > 0
        ) &&
        (!manualDiscounts.length || manualLines.length > 0) &&
        manualDiscounts.every(
          (row) =>
            row.amount &&
            Number.isFinite(Number(row.amount)) &&
            hasPrecision(row.amount, 2) &&
            Number(row.amount) > 0 &&
            (!row.line_no ||
              (Number.isInteger(Number(row.line_no)) &&
                Number(row.line_no) >= 1 &&
                Number(row.line_no) <= manualLines.length))
        ))) &&
    (kind === 'ItemAddition'
      ? !!value.trim() &&
        hasPrecision(addedItemQuantity, 3) &&
        Number(addedItemQuantity) > 0 &&
        addedItemPrice.trim() !== '' &&
        hasPrecision(addedItemPrice, 2) &&
        Number(addedItemPrice) >= 0 &&
        (!addedItemUomQuantity ||
          (hasPrecision(addedItemUomQuantity, 3) && Number(addedItemUomQuantity) > 0)) &&
        Number(addedItemTaxRate) >= 0 &&
        Number(addedItemTaxRate) <= 100 &&
        addedItemTaxRate.trim() !== '' &&
        (Number(addedItemTaxRate) === 0 ||
          (!!addedItemTaxCode.trim() && !!addedItemTaxTreatment)) &&
        (Number(addedItemTaxRate) === 0 ||
          addedItemTaxTreatment !== 'included' ||
          (includedTaxLookupReady && includedTaxSummaryExists)) &&
        itemCorrectionContextReady &&
        itemLookupReady &&
        itemAdditionImpact?.valid === true
      : kind === 'TenderAddition'
        ? !!value &&
          hasPrecision(amount, 2) &&
          Number(amount) > 0 &&
          itemCorrectionContextReady &&
          tenderLookupReady &&
          tenderAdditionImpact !== null
        : kind === 'TenderAmount'
          ? !!selectedTenderId &&
            tenderLookupReady &&
            Number.isFinite(Number(correctedTenderAmount)) &&
            hasPrecision(correctedTenderAmount, 2) &&
            (Number(correctedTenderAmount) === 0 ||
              Math.sign(Number(correctedTenderAmount)) ===
                (['Return', 'Refund', 'Withdrawal'].includes(picked?.transaction_type ?? '')
                  ? -1
                  : 1)) &&
            Number(correctedTenderAmount) !==
              Number(selectedTenderLines.find((line) => line.id === selectedTenderId)?.amount)
          : kind === 'Amount' || kind === 'Tax'
            ? Number.isFinite(Number(amount))
            : kind === 'TaxDetail'
              ? !!selectedTaxId &&
                !!taxCode.trim() &&
                !!taxName.trim() &&
                Number.isFinite(Number(taxRate)) &&
                Number(taxRate) >= 0 &&
                Number(taxRate) <= 100 &&
                hasPrecision(taxRate, 2) &&
                Number.isFinite(Number(taxableAmount)) &&
                hasPrecision(taxableAmount, 2) &&
                Number.isFinite(Number(taxAmount)) &&
                hasPrecision(taxAmount, 2)
              : kind === 'TaxLine'
                ? !!selectedItemLineNo &&
                  selectedItemLines.length > 0 &&
                  Number.isFinite(Number(taxRate)) &&
                  Number(taxRate) >= 0 &&
                  Number(taxRate) <= 100 &&
                  hasPrecision(taxRate, 2) &&
                  Number.isFinite(Number(taxAmount)) &&
                  hasPrecision(taxAmount, 2)
                : kind === 'Discount'
                  ? (() => {
                      const row = selectedDiscountRows.find(
                        (item) => item.id === selectedDiscountId
                      );
                      const amountValue = Number(discountAmount);
                      if (discountOperation === 'delete') return !!row;
                      if (discountOperation === 'update' && !row) return false;
                      const signReference =
                        discountOperation === 'update' ? row?.amount : picked?.signed_amount;
                      const amountSignMatches =
                        !signReference ||
                        amountValue === 0 ||
                        Number(signReference) === 0 ||
                        amountValue * Number(signReference) > 0;
                      return (
                        ['Promotion', 'Coupon', 'Voucher', 'Manual'].includes(discountKind) &&
                        !!discountAmount.trim() &&
                        Number.isFinite(amountValue) &&
                        hasPrecision(discountAmount, 2) &&
                        Math.abs(amountValue) <= 9999999999999.99 &&
                        (discountOperation !== 'add' || amountValue !== 0) &&
                        (discountOperation !== 'add' || !!picked) &&
                        amountSignMatches &&
                        discountCode.length <= 100 &&
                        discountDescription.length <= 255 &&
                        (!discountLineNo ||
                          selectedItemLines.some((line) => String(line.line_no) === discountLineNo))
                      );
                    })()
                  : kind === 'ItemQuantity'
                    ? !!selectedItemLineNo &&
                      selectedItemLines.length > 0 &&
                      Number(correctedItemQuantity) > 0 &&
                      Number.isFinite(Number(correctedItemQuantity)) &&
                      Number(correctedItemQuantity) <= 999999999.999 &&
                      hasPrecision(correctedItemQuantity, 3)
                    : kind === 'ItemDetails'
                      ? !!selectedItemLines.find(
                          (line) => String(line.line_no) === selectedItemLineNo
                        ) &&
                        !!itemDetails.unit_price.trim() &&
                        Number.isFinite(Number(itemDetails.unit_price)) &&
                        Number(itemDetails.unit_price) >= 0 &&
                        Number(itemDetails.unit_price) <= 9999999999999.99 &&
                        hasPrecision(itemDetails.unit_price, 2) &&
                        (!itemDetails.original_unit_price.trim() ||
                          (Number.isFinite(Number(itemDetails.original_unit_price)) &&
                            Number(itemDetails.original_unit_price) >= 0 &&
                            Number(itemDetails.original_unit_price) <= 9999999999999.99 &&
                            hasPrecision(itemDetails.original_unit_price, 2))) &&
                        itemDetails.price_override_reason.length <= 255 &&
                        itemDetails.return_reason.length <= 255 &&
                        (!itemDetails.customer_order_date ||
                          /^\d{4}-\d{2}-\d{2}$/.test(itemDetails.customer_order_date)) &&
                        (!itemDetails.uom_quantity ||
                          (Number(itemDetails.uom_quantity) > 0 &&
                            Number(itemDetails.uom_quantity) <= 999999999.999 &&
                            hasPrecision(itemDetails.uom_quantity, 3))) &&
                        Object.keys(itemDetailsChanges).length > 0
                      : kind === 'Item'
                        ? !!picked &&
                          itemCorrectionContextReady &&
                          !!value.trim() &&
                          !!selectedItemLineNo &&
                          selectedItemLines.length > 0
                        : ['Tender', 'Reference'].includes(kind)
                          ? !!value.trim() &&
                            tenderLookupReady &&
                            (selectedTenderLines.length <= 1 || !!selectedTenderId)
                          : kind === 'Customer'
                            ? !!customerId.trim() ||
                              !!customerIdentificationType.trim() ||
                              clearCustomerDetails ||
                              Object.values(customerDetails).some((entry) => entry.trim())
                            : kind === 'Employee'
                              ? clearCashier ||
                                clearSalesperson ||
                                !!cashierId.trim() ||
                                !!salespersonId.trim()
                              : kind === 'CustomerAttribute'
                                ? !!customerAttributeType.trim() &&
                                  (clearCustomerAttribute || !!value.trim())
                                : kind === 'UserReference'
                                  ? !!userReferenceField && (clearUserReference || !!value.trim())
                                  : kind === 'DetailReference'
                                    ? !!detailReferenceField &&
                                      (clearDetailReference || !!value.trim()) &&
                                      (detailReferenceLevel === 'Item'
                                        ? selectedItemLines.some(
                                            (line) => String(line.line_no) === selectedItemLineNo
                                          )
                                        : tenderLookupReady &&
                                          selectedTenderLines.some(
                                            (line) => line.id === selectedTenderId
                                          ))
                                    : kind === 'DeleteTransaction'
                                      ? picked?.id === transactionId.trim()
                                      : kind === 'PaidOutDetail'
                                        ? !!paidOutField && !!value.trim()
                                        : missing || !!value.trim());

  const pickKind = (k: Kind) => {
    setKind(k);
    setValue('');
    setAmount('0');
    setClearUserReference(false);
    if (k === 'Customer') {
      setCustomerId('');
      setCustomerIdentificationType('');
      setCustomerDetails({});
      setClearCustomerDetails(false);
      setCustomerFormTouched(false);
    }
    if (k === 'Employee') {
      setCashierId('');
      setSalespersonId('');
      setClearCashier(false);
      setClearSalesperson(false);
    }
    if (k === 'Discount') {
      setDiscountOperation('update');
      setSelectedDiscountId('');
      setDiscountKind('Promotion');
      setDiscountCode('');
      setDiscountDescription('');
      setDiscountLineNo('');
      setDiscountAmount('');
    }
    if (k === 'CustomerAttribute') {
      setCustomerAttributeType('');
      setClearCustomerAttribute(false);
    }
    if (k === 'UserReference') setUserReferenceField('reference_1');
  };
  const lookup = async () => {
    if (search.trim().length < 2) return;
    try {
      setSearching(true);
      setResults(
        (
          await api.get('/api/transaction-adjustments/transactions/search', {
            params: { q: search.trim() },
          })
        ).data
      );
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Transaction search failed.');
    } finally {
      setSearching(false);
    }
  };
  const selectTransaction = (tx: Tx) => {
    setPicked(tx);
    setTransactionId(tx.id);
    setSearch('');
    setResults([]);
    if (kind === 'Tender' && tx.tender_type) setValue(tx.tender_type);
    if (kind === 'Customer') {
      setCustomerId('');
      setCustomerIdentificationType('');
      setCustomerDetails({});
      setClearCustomerDetails(false);
      setCustomerFormTouched(false);
    }
    setError(null);
  };
  const clearTransaction = () => {
    setPicked(null);
    setTransactionId('');
    setSelectedItemLines([]);
    setSelectedItemLineNo('');
    setSelectedTenderLines([]);
    setSelectedTenderId('');
    setCorrectedTenderAmount('');
  };
  const submit = async () => {
    setBusy(true);
    try {
      await api.post('/api/transaction-adjustments', {
        transaction_id: missing ? null : transactionId.trim(),
        ...(sourceRecordId ? { source_record_id: sourceRecordId } : {}),
        adjustment_type: kind,
        proposed_values: payload,
        rationale: rationale.trim(),
      });
      toast('Correction submitted for Finance review.', 'success');
      router.push(returnCaseId ? `/cases/${encodeURIComponent(returnCaseId)}` : '/corrections');
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Unable to submit correction.');
      setBusy(false);
    }
  };

  const tenders = facets.tenders.length ? facets.tenders : ['Cash', 'Card', 'GiftCard'];
  const types = facets.transaction_types.length ? facets.transaction_types : ['Sale', 'Return'];
  const backHref = returnCaseId ? `/cases/${encodeURIComponent(returnCaseId)}` : '/corrections';

  return (
    <div className="page-container">
      <Link href={backHref} className="back-link">
        {returnCaseId ? '← Back to case' : '← All corrections'}
      </Link>
      <PageHeader
        title="New correction"
        subtitle="Propose an evidence-backed correction. The source record stays unchanged."
      />
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      <div className="corr-layout">
        <div className="corr-steps">
          <Card title="1. What needs correcting?">
            <div className="corr-kind-grid" role="group" aria-label="Correction type">
              {KINDS.map((k) => (
                <div className="corr-kind-option" key={k.key}>
                  <button
                    className="ac-tile"
                    aria-pressed={kind === k.key}
                    aria-describedby={`correction-kind-help-${k.key}`}
                    title={k.help}
                    onClick={() => pickKind(k.key)}
                  >
                    <b>{k.title}</b>
                  </button>
                  <span id={`correction-kind-help-${k.key}`} className="sr-only">
                    {k.help}
                  </span>
                </div>
              ))}
            </div>
          </Card>

          <Card title={missing ? '2. The missing transaction' : '2. Which transaction?'}>
            {missing ? (
              <div className="cfg-form">
                <Field label="Store">
                  <StoreSelect value={store} onChange={setStore} />
                </Field>
                <Field label="Chain" hint="Defaults to the retailer's configured primary chain.">
                  <input
                    value={chainId}
                    maxLength={100}
                    onChange={(event) => {
                      chainManuallySet.current = true;
                      setChainId(event.target.value);
                    }}
                  />
                </Field>
                <Field label="Banner" hint="Uses the selected store's configured banner mapping.">
                  <input
                    value={bannerId}
                    maxLength={100}
                    onChange={(event) => {
                      bannerManuallySet.current = true;
                      setBannerId(event.target.value);
                    }}
                  />
                </Field>
                <Field label="Business date">
                  <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
                </Field>
                <Field
                  label="Transaction date and time"
                  hint="Enter the store’s local time, then select its UTC offset on that date. This preserves the exact event time across time zones."
                >
                  <input
                    type="datetime-local"
                    value={transactionLocalDateTime}
                    onChange={(e) => setTransactionLocalDateTime(e.target.value)}
                  />
                </Field>
                <Field label="UTC offset at transaction time">
                  <select
                    value={transactionUtcOffset}
                    onChange={(e) => setTransactionUtcOffset(e.target.value)}
                    disabled={!transactionLocalDateTime}
                  >
                    <option value="">Select offset</option>
                    {UTC_OFFSETS.map((offset) => (
                      <option key={offset} value={offset}>
                        {formatUtcOffset(offset)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Register">
                  <input value={registerId} onChange={(e) => setRegisterId(e.target.value)} />
                </Field>
                <Field label="Missing transaction number">
                  <input
                    value={transactionNumber}
                    onChange={(e) => setTransactionNumber(e.target.value)}
                  />
                </Field>
                <Field label="Customer reference" hint="Optional ID from the receipt or order.">
                  <input
                    value={customerId}
                    onChange={(e) => setCustomerId(e.target.value)}
                    maxLength={100}
                  />
                </Field>
                <Field
                  label="Customer identification type"
                  hint="Optional source of the customer reference, such as loyalty account or external ID."
                >
                  <input
                    value={customerIdentificationType}
                    onChange={(e) => setCustomerIdentificationType(e.target.value)}
                    maxLength={50}
                  />
                </Field>
                <fieldset className="stack stack-sm">
                  <legend>Customer contact and address</legend>
                  <div className="cfg-form">
                    {customerDetailFields.map(([key, label, inputType, maxLength]) => (
                      <Field key={key} label={label}>
                        <input
                          type={inputType}
                          maxLength={inputType === 'date' ? undefined : maxLength}
                          value={customerDetails[key] ?? ''}
                          onChange={(event) =>
                            setCustomerDetails((current) => ({
                              ...current,
                              [key]: event.target.value,
                            }))
                          }
                        />
                      </Field>
                    ))}
                  </div>
                </fieldset>
                <Field
                  label="Salesperson ID"
                  hint="Optional employee identifier recorded on the receipt."
                >
                  <input
                    value={salespersonId}
                    onChange={(e) => setSalespersonId(e.target.value)}
                    maxLength={100}
                  />
                </Field>
                <Field
                  label="Cashier ID"
                  hint="Optional employee identifier for the cashier who recorded the transaction."
                >
                  <input
                    value={cashierId}
                    onChange={(e) => setCashierId(e.target.value)}
                    maxLength={100}
                  />
                </Field>
                <div className="section-heading">
                  <h3>Retailer reference fields</h3>
                </div>
                <div className="cfg-form">
                  {userReferences.map((reference, index) => (
                    <Field key={`reference-${index}`} label={`Reference ${index + 1}`}>
                      <input
                        value={reference}
                        onChange={(e) =>
                          setUserReferences((values) =>
                            values.map((value, i) => (i === index ? e.target.value : value))
                          )
                        }
                        maxLength={255}
                      />
                    </Field>
                  ))}
                  {(facets?.reference_fields ?? [])
                    .filter((field) => field.level === 'Transaction')
                    .map((field) => (
                      <Field key={field.code} label={field.name}>
                        <input
                          value={customUserReferences[field.code] ?? ''}
                          onChange={(event) =>
                            setCustomUserReferences((values) => ({
                              ...values,
                              [field.code]: event.target.value,
                            }))
                          }
                          maxLength={255}
                        />
                      </Field>
                    ))}
                </div>
              </div>
            ) : picked ||
              (transactionId.trim().length === 36 &&
                !['ItemAddition', 'TenderAddition'].includes(kind)) ? (
              <Alert
                tone="success"
                action={
                  <Button size="sm" onClick={clearTransaction}>
                    Change
                  </Button>
                }
              >
                {picked ? (
                  <>
                    <b>{picked.id}</b> · {picked.store_id} · {picked.business_date} ·{' '}
                    {picked.transaction_type} {money(picked.signed_amount, picked.currency)}
                    {picked.tender_type ? ` · ${picked.tender_type}` : ''}
                  </>
                ) : (
                  <>
                    Transaction <b>{transactionId}</b>
                  </>
                )}
              </Alert>
            ) : (
              <>
                <p className="hint">
                  Search by canonical ID, payment reference, settlement reference or store.
                </p>
                <div className="form-row">
                  <div className="grow">
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') lookup();
                      }}
                      placeholder="Search transactions"
                      aria-label="Search transactions"
                    />
                  </div>
                  <Button disabled={searching || search.trim().length < 2} onClick={lookup}>
                    {searching ? 'Searching…' : 'Search'}
                  </Button>
                </div>
                {results.length > 0 && (
                  <DataTable
                    columns={[
                      {
                        key: 'tx',
                        header: 'Transaction',
                        primary: true,
                        render: (tx) => (
                          <>
                            <code style={{ fontSize: 11 }} title={tx.id}>
                              {tx.id.slice(0, 8)}
                            </code>
                            <small className="act-sub" style={{ display: 'block' }}>
                              {tx.payment_reference || 'No payment reference'}
                            </small>
                          </>
                        ),
                        csvValue: (tx) =>
                          `${tx.id} · ${tx.payment_reference || 'No payment reference'}`,
                      },
                      {
                        key: 'where',
                        header: 'Store / date',
                        render: (tx) => `${tx.store_id} · ${tx.business_date}`,
                        csvValue: (tx) => `${tx.store_id} · ${tx.business_date}`,
                      },
                      {
                        key: 'type',
                        header: 'Type',
                        render: (tx) => tx.transaction_type,
                        csvValue: (tx) => tx.transaction_type,
                      },
                      {
                        key: 'amt',
                        header: 'Amount',
                        numeric: true,
                        render: (tx) => money(tx.signed_amount, tx.currency),
                        csvValue: (tx) => `${tx.signed_amount} ${tx.currency}`,
                      },
                      {
                        key: 'tender',
                        header: 'Tender',
                        render: (tx) => tx.tender_type || '—',
                        csvValue: (tx) => tx.tender_type || '—',
                      },
                    ]}
                    rows={results}
                    rowKey={(tx) => tx.id}
                    onRowClick={selectTransaction}
                    csvFileName="correction-transaction-search-visible.csv"
                  />
                )}
                <details className="cfg-details">
                  <summary>Already have the ID? Paste it</summary>
                  <Field label="Canonical transaction ID">
                    <input
                      value={transactionId}
                      onChange={(e) => {
                        setTransactionId(e.target.value);
                        setCustomerFormTouched(false);
                        setCustomerDetails({});
                        setClearCustomerDetails(false);
                      }}
                      placeholder="Paste an ID"
                    />
                  </Field>
                </details>
              </>
            )}
          </Card>

          <Card title="3. The correction">
            {kind === 'DeleteTransaction' && (
              <Alert tone="warning">
                Finance approval removes this transaction from current audit calculations while
                preserving its source and correction history. If it has already been delivered
                downstream, the reversal must be completed before deletion can be approved.
              </Alert>
            )}
            {(kind === 'Amount' || kind === 'Tax' || missing) && (
              <div className="cfg-form">
                <Field
                  label={missing ? 'Amount' : 'Adjustment amount'}
                  hint={
                    missing
                      ? 'Positive amount of the missing transaction.'
                      : 'Use a negative number to reduce.'
                  }
                >
                  <input
                    type="number"
                    step="0.01"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                  />
                </Field>
                {missing && (
                  <>
                    <Field label="Transaction type">
                      <select
                        value={transactionType}
                        onChange={(e) => setTransactionType(e.target.value)}
                      >
                        {types.map((x) => (
                          <option key={x}>{x}</option>
                        ))}
                      </select>
                    </Field>
                    {['Sale', 'Return'].includes(transactionType) && (
                      <Field label="Source system">
                        <select
                          value={missingSourceSystem}
                          onChange={(e) => setMissingSourceSystem(e.target.value)}
                        >
                          <option>POS</option>
                          <option>OMS</option>
                        </select>
                      </Field>
                    )}
                    {transactionType === 'Refund' && (
                      <Field label="Refund source">
                        <select
                          value={refundSource}
                          onChange={(e) => setRefundSource(e.target.value)}
                        >
                          <option>Processor</option>
                          <option>Shopify</option>
                        </select>
                      </Field>
                    )}
                    <Field label="Tender">
                      <select value={tender} onChange={(e) => setTender(e.target.value)}>
                        {tenders.map((x) => (
                          <option key={x}>{x}</option>
                        ))}
                      </select>
                    </Field>
                  </>
                )}
              </div>
            )}
            {kind === 'TaxDetail' && (
              <div className="cfg-form">
                <Field label="Tax row">
                  <select
                    value={selectedTaxId}
                    onChange={(event) => {
                      const row = selectedTaxRows.find((item) => item.id === event.target.value);
                      setSelectedTaxId(event.target.value);
                      if (!row) return;
                      setTaxCode(row.tax_code);
                      setTaxName(row.tax_name);
                      setTaxRate(String(Number(row.rate) * 100));
                      setTaxableAmount(row.taxable_amount);
                      setTaxAmount(row.tax_amount);
                    }}
                  >
                    <option value="">Select a tax row</option>
                    {selectedTaxRows.map((row) => (
                      <option key={row.id} value={row.id}>
                        {row.tax_code} · {row.tax_name}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Tax code">
                  <input
                    maxLength={30}
                    value={taxCode}
                    onChange={(e) => setTaxCode(e.target.value)}
                  />
                </Field>
                <Field label="Tax name">
                  <input
                    maxLength={100}
                    value={taxName}
                    onChange={(e) => setTaxName(e.target.value)}
                  />
                </Field>
                <Field label="Rate %">
                  <input
                    type="number"
                    min="0"
                    max="100"
                    step="0.01"
                    value={taxRate}
                    onChange={(e) => setTaxRate(e.target.value)}
                  />
                </Field>
                <Field label="Taxable amount">
                  <input
                    type="number"
                    step="0.01"
                    value={taxableAmount}
                    onChange={(e) => setTaxableAmount(e.target.value)}
                  />
                </Field>
                <Field label="Tax amount">
                  <input
                    type="number"
                    step="0.01"
                    value={taxAmount}
                    onChange={(e) => setTaxAmount(e.target.value)}
                  />
                </Field>
              </div>
            )}
            {kind === 'TaxLine' && (
              <div className="cfg-form">
                <Field label="Item line">
                  <select
                    value={selectedItemLineNo}
                    onChange={(event) => setSelectedItemLineNo(event.target.value)}
                    disabled={selectedItemLines.length === 0}
                  >
                    {selectedItemLines.length === 0 && (
                      <option value="">No item lines found</option>
                    )}
                    {selectedItemLines.map((line) => (
                      <option key={line.line_no} value={line.line_no}>
                        Line {line.line_no} · {line.item_code}
                        {line.description ? ` · ${line.description}` : ''}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Tax code">
                  <input
                    maxLength={30}
                    value={taxCode}
                    onChange={(event) => setTaxCode(event.target.value)}
                    placeholder="Optional"
                  />
                </Field>
                <Field label="Rate %">
                  <input
                    type="number"
                    min="0"
                    max="100"
                    step="0.01"
                    value={taxRate}
                    onChange={(event) => setTaxRate(event.target.value)}
                  />
                </Field>
                <Field label="Tax amount">
                  <input
                    type="number"
                    step="0.01"
                    value={taxAmount}
                    onChange={(event) => setTaxAmount(event.target.value)}
                  />
                </Field>
              </div>
            )}
            {kind === 'Discount' && (
              <div className="stack stack-sm">
                <p className="hint">
                  Add a missing discount, correct one recorded discount, or remove an erroneous
                  entry. The amount must follow the transaction’s financial sign. Approved changes
                  refresh detail balance and invalidate store-day totals.
                </p>
                <Field label="Correction action">
                  <select
                    value={discountOperation}
                    onChange={(event) => {
                      const next = event.target.value as 'add' | 'update' | 'delete';
                      setDiscountOperation(next);
                      if (next === 'add') {
                        setSelectedDiscountId('');
                        setDiscountKind('Promotion');
                        setDiscountCode('');
                        setDiscountDescription('');
                        setDiscountLineNo('');
                        setDiscountAmount('');
                      } else if (!selectedDiscountId && selectedDiscountRows[0]) {
                        setSelectedDiscountId(selectedDiscountRows[0].id);
                      }
                    }}
                  >
                    <option value="update">Correct existing discount</option>
                    <option value="add">Add missing discount</option>
                    <option value="delete">Remove incorrect discount</option>
                  </select>
                </Field>
                {discountOperation !== 'add' && (
                  <Field label="Discount entry">
                    <select
                      value={selectedDiscountId}
                      onChange={(event) => setSelectedDiscountId(event.target.value)}
                      disabled={selectedDiscountRows.length === 0}
                    >
                      {selectedDiscountRows.length === 0 && (
                        <option value="">No discount rows found</option>
                      )}
                      {selectedDiscountRows.map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.kind} · {row.code || 'No code'} ·{' '}
                          {caseMoney(row.amount, picked?.currency)}
                          {row.line_no ? ` · line ${row.line_no}` : ' · whole sale'}
                        </option>
                      ))}
                    </select>
                  </Field>
                )}
                {discountOperation === 'delete' ? (
                  <p className="hint">
                    This proposes removing{' '}
                    {selectedDiscountRows.find((row) => row.id === selectedDiscountId)?.kind ??
                      'the selected'}{' '}
                    discount. Finance approval is required.
                  </p>
                ) : (
                  <div className="cfg-form">
                    <Field label="Discount type">
                      <select
                        value={discountKind}
                        onChange={(event) => setDiscountKind(event.target.value)}
                      >
                        {['Promotion', 'Coupon', 'Voucher', 'Manual'].map((type) => (
                          <option key={type}>{type}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Discount code">
                      <input
                        maxLength={100}
                        value={discountCode}
                        onChange={(event) => setDiscountCode(event.target.value)}
                      />
                    </Field>
                    <Field label="Description">
                      <input
                        maxLength={255}
                        value={discountDescription}
                        onChange={(event) => setDiscountDescription(event.target.value)}
                      />
                    </Field>
                    <Field label="Applies to">
                      <select
                        value={discountLineNo}
                        onChange={(event) => setDiscountLineNo(event.target.value)}
                      >
                        <option value="">Whole sale</option>
                        {selectedItemLines.map((line) => (
                          <option key={line.line_no} value={line.line_no}>
                            Line {line.line_no} · {line.item_code}
                            {line.description ? ` · ${line.description}` : ''}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Corrected amount">
                      <input
                        type="number"
                        step="0.01"
                        value={discountAmount}
                        onChange={(event) => setDiscountAmount(event.target.value)}
                      />
                    </Field>
                  </div>
                )}
              </div>
            )}
            {['Tender', 'TenderAmount', 'Reference'].includes(kind) &&
              selectedTenderLines.length > 1 && (
                <Field label="Tender entry to correct">
                  <select
                    value={selectedTenderId}
                    onChange={(e) => {
                      const tenderId = e.target.value;
                      setSelectedTenderId(tenderId);
                      if (kind === 'TenderAmount')
                        setCorrectedTenderAmount(
                          selectedTenderLines.find((line) => line.id === tenderId)?.amount ?? ''
                        );
                    }}
                  >
                    <option value="">Select a tender entry</option>
                    {selectedTenderLines.map((line) => (
                      <option key={line.id} value={line.id}>
                        {line.tender_type} · {caseMoney(line.amount, picked?.currency)}
                        {line.reference ? ` · ${line.reference}` : ''}
                      </option>
                    ))}
                  </select>
                </Field>
              )}
            {kind === 'TenderAmount' && selectedTenderLines.length === 1 && (
              <Field label="Tender entry to correct">
                <input
                  readOnly
                  value={`${selectedTenderLines[0].tender_type} · ${caseMoney(selectedTenderLines[0].amount, picked?.currency)}`}
                />
              </Field>
            )}
            {['Tender', 'TenderAmount', 'Reference', 'TenderAddition'].includes(kind) &&
              tenderLookupFailed && (
                <Button
                  onClick={() => {
                    setError(null);
                    setTenderLookupAttempt((attempt) => attempt + 1);
                  }}
                >
                  Retry tender lookup
                </Button>
              )}
            {kind === 'TenderAddition' &&
              tenderLookupReady &&
              picked &&
              !itemCorrectionContextReady && (
                <Alert tone="warning">
                  Transaction amount, Store, date, or currency is incomplete. Reload transaction
                  details before proposing a tender.
                </Alert>
              )}
            {kind === 'TenderAddition' && !tenderLookupReady && !tenderLookupFailed && (
              <p role="status">Loading current tender totals…</p>
            )}
            {kind === 'Tender' && (
              <Field label="Correct tender">
                <SearchSelect
                  label="Correct tender"
                  value={value}
                  onChange={setValue}
                  options={tenders.map((t) => ({ value: t }))}
                  placeholder="Search tenders"
                />
              </Field>
            )}
            {kind === 'TenderAmount' && (
              <div className="cfg-form">
                <Field label="Current tender amount">
                  <input
                    readOnly
                    value={
                      selectedTenderLines.find((line) => line.id === selectedTenderId)?.amount ?? ''
                    }
                  />
                </Field>
                <Field label="Corrected tender amount">
                  <input
                    inputMode="decimal"
                    value={correctedTenderAmount}
                    onChange={(event) => setCorrectedTenderAmount(event.target.value)}
                  />
                </Field>
                <p className="field-hint">
                  Use receipt or settlement evidence. The transaction total is unchanged; refresh
                  the audit after approval.
                </p>
                {!tenderLookupReady ? null : selectedTenderLines.length === 0 ? (
                  <Alert tone="warning">
                    No existing tender row is available to correct. Use Add tender when receipt
                    evidence confirms a missing payment.
                  </Alert>
                ) : tenderAmountImpact ? (
                  <section
                    className="corr-impact-preview"
                    aria-label="Tender amount impact preview"
                  >
                    <h3>Balance after correction</h3>
                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Amount</th>
                            <th scope="col">Current / corrected</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <th scope="row">Transaction total</th>
                            <td>
                              {caseMoney(
                                (tenderAmountImpact.transactionCents / 100).toFixed(2),
                                picked?.currency
                              )}
                            </td>
                          </tr>
                          <tr>
                            <th scope="row">Current tender total</th>
                            <td>
                              {caseMoney(
                                (tenderAmountImpact.currentTenderCents / 100).toFixed(2),
                                picked?.currency
                              )}
                            </td>
                          </tr>
                          <tr>
                            <th scope="row">Selected tender</th>
                            <td>
                              {caseMoney(
                                selectedTenderLines.find((line) => line.id === selectedTenderId)
                                  ?.amount ?? '0',
                                picked?.currency
                              )}{' '}
                              → {caseMoney(correctedTenderAmount, picked?.currency)}
                            </td>
                          </tr>
                          <tr>
                            <th scope="row">Tender total after correction</th>
                            <td>
                              {caseMoney(
                                (tenderAmountImpact.resultingTenderCents / 100).toFixed(2),
                                picked?.currency
                              )}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                    <p>
                      {tenderAmountImpact.varianceCents === 0
                        ? 'Balanced after correction.'
                        : tenderAmountImpact.varianceCents > 0
                          ? `Tender short by ${caseMoney((tenderAmountImpact.varianceCents / 100).toFixed(2), picked?.currency)}.`
                          : `Tender exceeds transaction by ${caseMoney((Math.abs(tenderAmountImpact.varianceCents) / 100).toFixed(2), picked?.currency)}.`}
                    </p>
                    <small>
                      Preview only. After Finance approval, re-audit the transaction and re-total
                      its Store Day before case closure.
                    </small>
                  </section>
                ) : null}
              </div>
            )}
            {kind === 'TenderAddition' && (
              <div className="cfg-form">
                <Field label="Tender type group">
                  <select
                    value={addedTenderGroup}
                    onChange={(e) => {
                      const nextGroup = e.target.value;
                      setAddedTenderGroup(nextGroup);
                      setValue('');
                      if (nextGroup !== 'Card') {
                        setAddedTenderAuthorization('');
                        setAddedTenderCardDetails({
                          authorization_source: '',
                          verification_type: '',
                          mode_of_entry: '',
                          special_condition: '',
                        });
                      }
                    }}
                  >
                    <option value="">Select tender group</option>
                    {[...new Set(tenderCatalog.map((item) => item.tender_group))]
                      .sort()
                      .map((group) => (
                        <option key={group} value={group}>
                          {group}
                        </option>
                      ))}
                  </select>
                </Field>
                <Field label="Tender type">
                  <select value={value} onChange={(e) => setValue(e.target.value)}>
                    <option value="">Select tender type</option>
                    {tenderCatalog
                      .filter((item) => item.tender_group === addedTenderGroup)
                      .map((item) => (
                        <option key={item.code} value={item.code}>
                          {item.name} · {item.code}
                        </option>
                      ))}
                  </select>
                </Field>
                <Field label="Tender amount">
                  <input
                    inputMode="decimal"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                  />
                </Field>
                <Field label="Client tender code">
                  <select
                    value={addedTenderCode}
                    onChange={(e) => setAddedTenderCode(e.target.value)}
                  >
                    <option value="">None</option>
                    {[
                      'AGNCYVOU',
                      'AMAZON',
                      'AMEX',
                      'BEALLSCC',
                      'CASH',
                      'CHECK',
                      'DISCOVER',
                      'EBAY',
                      'GIFTCRDU',
                      'MALLCERT',
                      'MASTERCD',
                      'MCRISSUE',
                      'MCVISADBT',
                      'OUTLTCC',
                      'PAYPAL',
                      'VIRTGC',
                      'VISA',
                      'WALMART',
                    ].map((code) => (
                      <option key={code} value={code}>
                        {code}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Tender reference">
                  <input
                    maxLength={255}
                    value={addedTenderReference}
                    onChange={(e) => setAddedTenderReference(e.target.value)}
                  />
                </Field>
                {addedTenderGroup === 'Card' && (
                  <>
                    <Field label="Authorization No.">
                      <input
                        maxLength={100}
                        value={addedTenderAuthorization}
                        onChange={(e) => setAddedTenderAuthorization(e.target.value)}
                      />
                    </Field>
                    <Field label="Authorization Source">
                      <input
                        maxLength={255}
                        value={addedTenderCardDetails.authorization_source}
                        onChange={(e) =>
                          setAddedTenderCardDetails((current) => ({
                            ...current,
                            authorization_source: e.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Verification Type">
                      <input
                        maxLength={255}
                        value={addedTenderCardDetails.verification_type}
                        onChange={(e) =>
                          setAddedTenderCardDetails((current) => ({
                            ...current,
                            verification_type: e.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Mode of Entry">
                      <input
                        maxLength={255}
                        value={addedTenderCardDetails.mode_of_entry}
                        onChange={(e) =>
                          setAddedTenderCardDetails((current) => ({
                            ...current,
                            mode_of_entry: e.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Special Condition">
                      <input
                        maxLength={255}
                        value={addedTenderCardDetails.special_condition}
                        onChange={(e) =>
                          setAddedTenderCardDetails((current) => ({
                            ...current,
                            special_condition: e.target.value,
                          }))
                        }
                      />
                    </Field>
                  </>
                )}
              </div>
            )}
            {kind === 'ItemQuantity' && (
              <div className="cfg-form">
                <Field label="Item line to correct">
                  <select
                    value={selectedItemLineNo}
                    onChange={(e) => setSelectedItemLineNo(e.target.value)}
                    disabled={!selectedItemLines.length}
                  >
                    {selectedItemLines.map((line) => (
                      <option key={line.line_no} value={line.line_no}>
                        Line {line.line_no} · {line.item_code} · quantity {line.quantity}
                      </option>
                    ))}
                    {!selectedItemLines.length && <option value="">No item lines found</option>}
                  </select>
                </Field>
                <Field label="Corrected quantity">
                  <input
                    inputMode="decimal"
                    value={correctedItemQuantity}
                    onChange={(e) => setCorrectedItemQuantity(e.target.value)}
                    aria-label="Corrected quantity"
                  />
                  <small>Unit price and line tax will be recalculated from the item record.</small>
                </Field>
              </div>
            )}
            {kind === 'ItemAddition' && (
              <div className="cfg-form">
                {!itemLookupReady && !itemLookupFailed && (
                  <p role="status">Loading existing item details…</p>
                )}
                {itemLookupFailed && (
                  <Button
                    onClick={() => {
                      setError(null);
                      setItemLookupAttempt((attempt) => attempt + 1);
                    }}
                  >
                    Retry item detail lookup
                  </Button>
                )}
                {itemLookupReady && itemAdditionImpact?.valid === false && (
                  <Alert tone="warning">
                    Quantity, price, or tax produces a fraction of a cent. Match the receipt values
                    to cent-accurate amounts before submitting.
                  </Alert>
                )}
                <Field label="Item code">
                  <input maxLength={100} value={value} onChange={(e) => setValue(e.target.value)} />
                </Field>
                <Field label="Description">
                  <input
                    maxLength={255}
                    value={addedItemDescription}
                    onChange={(e) => setAddedItemDescription(e.target.value)}
                  />
                </Field>
                <Field label="Item type">
                  <input
                    maxLength={255}
                    value={addedItemType}
                    onChange={(e) => setAddedItemType(e.target.value)}
                  />
                </Field>
                <Field label="Department">
                  <input
                    maxLength={255}
                    value={addedItemDepartment}
                    onChange={(e) => setAddedItemDepartment(e.target.value)}
                  />
                </Field>
                <Field label="Item status">
                  <select
                    value={addedItemStatus}
                    onChange={(e) => setAddedItemStatus(e.target.value)}
                  >
                    <option value="">Not specified</option>
                    <option value="Sale">Sale</option>
                    <option value="Return">Return</option>
                  </select>
                </Field>
                <Field label="Selling UOM">
                  <input
                    maxLength={255}
                    value={addedItemUom}
                    onChange={(e) => setAddedItemUom(e.target.value)}
                  />
                </Field>
                <Field label="UOM quantity">
                  <input
                    type="number"
                    min="0.001"
                    step="0.001"
                    value={addedItemUomQuantity}
                    onChange={(e) => setAddedItemUomQuantity(e.target.value)}
                  />
                </Field>
                <Field label="Quantity">
                  <input
                    inputMode="decimal"
                    value={addedItemQuantity}
                    onChange={(e) => setAddedItemQuantity(e.target.value)}
                  />
                </Field>
                <Field label="Unit price">
                  <input
                    inputMode="decimal"
                    value={addedItemPrice}
                    onChange={(e) => setAddedItemPrice(e.target.value)}
                  />
                </Field>
                <Field label="Tax code">
                  <input
                    maxLength={30}
                    value={addedItemTaxCode}
                    onChange={(e) => setAddedItemTaxCode(e.target.value)}
                  />
                </Field>
                <Field label="Tax rate (%)">
                  <input
                    inputMode="decimal"
                    value={addedItemTaxRate}
                    onChange={(e) => setAddedItemTaxRate(e.target.value)}
                  />
                </Field>
                {Number(addedItemTaxRate) > 0 && (
                  <Field label="Tax summary treatment">
                    <select
                      value={addedItemTaxTreatment}
                      onChange={(e) => setAddedItemTaxTreatment(e.target.value)}
                    >
                      <option value="">Select treatment</option>
                      <option value="add">Add this item’s tax to the summary</option>
                      <option value="included">Tax is already included in the summary</option>
                    </select>
                  </Field>
                )}
                {addedItemTaxTreatment === 'included' &&
                  !includedTaxLookupReady &&
                  !includedTaxLookupFailed && (
                    <p role="status">Checking the existing tax summary…</p>
                  )}
                {addedItemTaxTreatment === 'included' && includedTaxLookupFailed && (
                  <div>
                    <Alert tone="warning">Could not verify a matching tax summary row.</Alert>
                    <Button onClick={() => setIncludedTaxLookupAttempt((attempt) => attempt + 1)}>
                      Retry tax summary lookup
                    </Button>
                  </div>
                )}
                {addedItemTaxTreatment === 'included' &&
                  includedTaxLookupReady &&
                  (includedTaxSummaryExists ? (
                    <p role="status">
                      Matching tax summary row verified for {addedItemTaxCode.trim()} at{' '}
                      {addedItemTaxRate}%.
                    </p>
                  ) : (
                    <Alert tone="warning">
                      No tax summary row matches this code and rate. Choose “Add this item’s tax to
                      the summary” or correct the code and rate.
                    </Alert>
                  ))}
              </div>
            )}
            {kind === 'Item' && (
              <div className="cfg-form">
                <Field label="Product line to correct">
                  <select
                    value={selectedItemLineNo}
                    onChange={(e) => setSelectedItemLineNo(e.target.value)}
                    disabled={selectedItemLines.length === 0}
                  >
                    {selectedItemLines.length === 0 && (
                      <option value="">No item lines found</option>
                    )}
                    {selectedItemLines.map((line) => (
                      <option key={line.line_no} value={line.line_no}>
                        Line {line.line_no} · {line.item_code}
                        {line.description ? ` · ${line.description}` : ''}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Replacement Product">
                  <SearchSelect
                    label="Replacement Product"
                    value={value}
                    onChange={setValue}
                    options={itemOptions}
                    onSearch={setItemQuery}
                    placeholder="Search Products"
                  />
                  <p className="hint">
                    Choose an active Product. If it is missing, have the Product steward create it
                    in ERP and sync it before retrying.
                  </p>
                </Field>
                {transactionId && !itemCorrectionContextReady && (
                  <p className="hint" role="status">
                    {picked
                      ? 'Transaction amount, currency, Store, or business date is incomplete. Load complete transaction details before submitting this proposal.'
                      : 'Transaction details are required to confirm the amount and affected Store Day before this proposal can be submitted.'}
                  </p>
                )}
              </div>
            )}
            {kind === 'ItemDetails' && (
              <div className="stack stack-md">
                <Field label="Item line to correct">
                  <select
                    value={selectedItemLineNo}
                    onChange={(event) => setSelectedItemLineNo(event.target.value)}
                    disabled={selectedItemLines.length === 0}
                  >
                    {selectedItemLines.length === 0 && (
                      <option value="">No item lines found</option>
                    )}
                    {selectedItemLines.map((line) => (
                      <option key={line.line_no} value={line.line_no}>
                        Line {line.line_no} · {line.item_code}
                        {line.description ? ` · ${line.description}` : ''}
                      </option>
                    ))}
                  </select>
                </Field>
                <fieldset className="stack stack-sm">
                  <legend>Price override and return</legend>
                  <div className="cfg-form">
                    <Field label="New unit price">
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        value={itemDetails.unit_price ?? ''}
                        onChange={(event) =>
                          setItemDetails((current) => ({
                            ...current,
                            unit_price: event.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Original unit price">
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        value={itemDetails.original_unit_price ?? ''}
                        onChange={(event) =>
                          setItemDetails((current) => ({
                            ...current,
                            original_unit_price: event.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Price override reason">
                      <input
                        maxLength={255}
                        value={itemDetails.price_override_reason ?? ''}
                        onChange={(event) =>
                          setItemDetails((current) => ({
                            ...current,
                            price_override_reason: event.target.value,
                          }))
                        }
                      />
                    </Field>
                    <Field label="Return reason code">
                      <input
                        maxLength={255}
                        value={itemDetails.return_reason ?? ''}
                        onChange={(event) =>
                          setItemDetails((current) => ({
                            ...current,
                            return_reason: event.target.value,
                          }))
                        }
                      />
                    </Field>
                  </div>
                </fieldset>
                <fieldset className="stack stack-sm">
                  <legend>Customer order and item details</legend>
                  <div className="cfg-form">
                    {editableItemAttributes.map(([key, label, inputType]) => (
                      <Field key={key} label={label}>
                        <input
                          type={inputType ?? 'text'}
                          min={inputType === 'number' ? '0.001' : undefined}
                          step={inputType === 'number' ? '0.001' : undefined}
                          maxLength={
                            inputType === 'number' || inputType === 'date' ? undefined : 255
                          }
                          value={itemDetails[key] ?? ''}
                          onChange={(event) =>
                            setItemDetails((current) => ({ ...current, [key]: event.target.value }))
                          }
                        />
                      </Field>
                    ))}
                    <Field label="Return without inventory">
                      <select
                        value={itemDetails.return_without_inventory ?? ''}
                        onChange={(event) =>
                          setItemDetails((current) => ({
                            ...current,
                            return_without_inventory: event.target.value,
                          }))
                        }
                      >
                        <option value="">Not specified</option>
                        <option value="true">Yes</option>
                        <option value="false">No</option>
                      </select>
                    </Field>
                  </div>
                </fieldset>
              </div>
            )}
            {kind === 'Customer' && (
              <div className="stack stack-sm">
                <p className="hint">
                  {picked
                    ? `Current customer: ${picked.customer_id || 'not recorded'}${picked.customer_identification_type ? ` · ${picked.customer_identification_type}` : ''}`
                    : 'Select the transaction from search to review the customer reference.'}
                </p>
                <Field label="Customer identifier">
                  <input
                    value={customerId}
                    onChange={(e) => setCustomerId(e.target.value)}
                    maxLength={100}
                    autoComplete="off"
                    placeholder="Enter the corrected identifier"
                  />
                </Field>
                <Field label="Identification type">
                  <input
                    value={customerIdentificationType}
                    onChange={(e) => setCustomerIdentificationType(e.target.value)}
                    maxLength={50}
                    placeholder="For example, Loyalty ID"
                  />
                </Field>
                {picked?.customer_details && Object.keys(picked.customer_details).length > 0 && (
                  <div className="hint">
                    Current customer details:{' '}
                    {customerDetailFields
                      .filter(([key]) => picked.customer_details?.[key])
                      .map(([, label, ,]) => label)
                      .join(', ')}
                  </div>
                )}
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearCustomerDetails}
                    onChange={(event) => {
                      setCustomerFormTouched(true);
                      setClearCustomerDetails(event.target.checked);
                      if (event.target.checked) setCustomerDetails({});
                    }}
                  />
                  Clear all customer contact and address details
                </label>
                <fieldset className="stack stack-sm">
                  <legend>Customer contact and address</legend>
                  <div className="cfg-form">
                    {customerDetailFields.map(([key, label, inputType, maxLength]) => (
                      <Field key={key} label={label}>
                        <input
                          type={inputType}
                          maxLength={inputType === 'date' ? undefined : maxLength}
                          value={customerDetails[key] ?? ''}
                          disabled={clearCustomerDetails}
                          onChange={(event) => {
                            setCustomerFormTouched(true);
                            setCustomerDetails((current) => ({
                              ...current,
                              [key]: event.target.value,
                            }));
                          }}
                        />
                      </Field>
                    ))}
                  </div>
                </fieldset>
              </div>
            )}
            {kind === 'Employee' && (
              <div className="stack stack-sm">
                <p className="hint">
                  {picked
                    ? `Current cashier: ${picked.cashier_id || 'not recorded'} · salesperson: ${picked.salesperson_id || 'not recorded'}`
                    : 'Select the transaction from search to view its current employee details.'}{' '}
                  Enter any employee value to replace it, or choose clear. Leave other fields blank.
                </p>
                <Field label="Corrected cashier ID">
                  <input
                    value={clearCashier ? '' : cashierId}
                    onChange={(event) => {
                      setCashierId(event.target.value);
                      setClearCashier(false);
                    }}
                    maxLength={100}
                    autoComplete="off"
                    placeholder="Leave blank to keep current cashier"
                    disabled={clearCashier}
                  />
                </Field>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearCashier}
                    onChange={(event) => {
                      setClearCashier(event.target.checked);
                      if (event.target.checked) setCashierId('');
                    }}
                  />
                  <span>Clear cashier ID</span>
                </label>
                <Field label="Corrected salesperson ID">
                  <input
                    value={clearSalesperson ? '' : salespersonId}
                    onChange={(event) => {
                      setSalespersonId(event.target.value);
                      setClearSalesperson(false);
                    }}
                    maxLength={100}
                    autoComplete="off"
                    placeholder="Leave blank to keep current salesperson"
                    disabled={clearSalesperson}
                  />
                </Field>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearSalesperson}
                    onChange={(event) => {
                      setClearSalesperson(event.target.checked);
                      if (event.target.checked) setSalespersonId('');
                    }}
                  />
                  <span>Clear salesperson ID</span>
                </label>
              </div>
            )}
            {kind === 'CustomerAttribute' && (
              <div className="stack stack-sm">
                <p className="hint">
                  Customer attributes are retailer-defined. Use the exact attribute name from the
                  source system; approved values remain attached to this transaction.
                </p>
                <Field label="Attribute name">
                  <input
                    value={customerAttributeType}
                    onChange={(event) => setCustomerAttributeType(event.target.value)}
                    maxLength={64}
                    placeholder="For example, loyalty_tier"
                  />
                </Field>
                {picked && (
                  <p className="hint">
                    Current value:{' '}
                    {picked.customer_attributes?.[customerAttributeType] ?? 'not recorded'}
                    {Object.keys(picked.customer_attributes ?? {}).length > 0 && (
                      <span className="cluster" style={{ marginTop: '.4rem' }}>
                        {Object.entries(picked.customer_attributes ?? {}).map(([name, current]) => (
                          <Button
                            key={name}
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setCustomerAttributeType(name);
                              setValue(current);
                              setClearCustomerAttribute(false);
                            }}
                          >
                            {name}
                          </Button>
                        ))}
                      </span>
                    )}
                  </p>
                )}
                <Field label="Attribute value">
                  <input
                    value={clearCustomerAttribute ? '' : value}
                    onChange={(event) => {
                      setValue(event.target.value);
                      setClearCustomerAttribute(false);
                    }}
                    maxLength={255}
                    placeholder="Enter the corrected value"
                    disabled={clearCustomerAttribute}
                  />
                </Field>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearCustomerAttribute}
                    onChange={(event) => {
                      setClearCustomerAttribute(event.target.checked);
                      if (event.target.checked) setValue('');
                    }}
                  />
                  <span>Clear this attribute</span>
                </label>
              </div>
            )}
            {kind === 'UserReference' && (
              <div className="stack stack-sm">
                <Field label="Reference field">
                  <select
                    value={userReferenceField}
                    onChange={(event) => {
                      setUserReferenceField(event.target.value);
                      setValue('');
                      setClearUserReference(false);
                    }}
                  >
                    {[
                      ...[1, 2, 3, 4].map((number) => ({
                        code: `reference_${number}`,
                        name: `Reference ${number}`,
                      })),
                      ...(picked?.reference_field_definitions ?? [])
                        .filter((field) => field.level === 'Transaction')
                        .map((field) => ({ code: field.code, name: field.name })),
                    ]
                      .filter(
                        (field, index, fields) =>
                          fields.findIndex((item) => item.code === field.code) === index
                      )
                      .map((field) => (
                        <option key={field.code} value={field.code}>
                          {field.name}
                        </option>
                      ))}
                  </select>
                </Field>
                <p className="hint">
                  {picked
                    ? `Current value: ${picked.user_references?.[userReferenceField] || 'not recorded'}`
                    : 'Select the transaction from search to view the current masked reference.'}
                </p>
                <Field label="Corrected reference value">
                  <input
                    value={clearUserReference ? '' : value}
                    onChange={(event) => {
                      setValue(event.target.value);
                      setClearUserReference(false);
                    }}
                    maxLength={255}
                    placeholder="Enter the corrected value"
                    disabled={clearUserReference}
                  />
                </Field>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearUserReference}
                    onChange={(event) => {
                      setClearUserReference(event.target.checked);
                      if (event.target.checked) setValue('');
                    }}
                  />
                  <span>Clear this reference field</span>
                </label>
              </div>
            )}
            {kind === 'DetailReference' && (
              <div className="stack stack-sm">
                <Field label="Reference level">
                  <select
                    value={detailReferenceLevel}
                    onChange={(event) => {
                      setDetailReferenceLevel(event.target.value as 'Item' | 'Tender');
                      setDetailReferenceField('');
                      setClearDetailReference(false);
                      setValue('');
                    }}
                  >
                    <option value="Item">Item</option>
                    <option value="Tender">Tender</option>
                  </select>
                </Field>
                <Field label="Reference field">
                  <select
                    value={detailReferenceField}
                    onChange={(event) => {
                      setDetailReferenceField(event.target.value);
                      setClearDetailReference(false);
                      setValue('');
                    }}
                  >
                    <option value="">Select a configured reference field</option>
                    {(picked?.reference_field_definitions ?? [])
                      .filter((field) => field.level === detailReferenceLevel)
                      .map((field) => (
                        <option key={field.code} value={field.code}>
                          {field.name}
                        </option>
                      ))}
                  </select>
                </Field>
                {detailReferenceLevel === 'Item' ? (
                  <Field label="Item line">
                    <select
                      aria-label="Item line for reference correction"
                      value={selectedItemLineNo}
                      onChange={(event) => setSelectedItemLineNo(event.target.value)}
                      disabled={!selectedItemLines.length}
                    >
                      {selectedItemLines.map((line) => (
                        <option key={line.line_no} value={line.line_no}>
                          Line {line.line_no} · {line.item_code}
                          {line.description ? ` · ${line.description}` : ''}
                        </option>
                      ))}
                      {!selectedItemLines.length && <option value="">No item lines found</option>}
                    </select>
                  </Field>
                ) : (
                  <Field label="Tender entry">
                    <select
                      aria-label="Tender entry for reference correction"
                      value={selectedTenderId}
                      onChange={(event) => setSelectedTenderId(event.target.value)}
                      disabled={!tenderLookupReady}
                    >
                      {selectedTenderLines.map((line) => (
                        <option key={line.id} value={line.id}>
                          {line.tender_type} · {caseMoney(line.amount, picked?.currency)}
                        </option>
                      ))}
                      {!selectedTenderLines.length && (
                        <option value="">No tender entries found</option>
                      )}
                    </select>
                  </Field>
                )}
                <p className="hint">
                  Current value:{' '}
                  {String(
                    (detailReferenceLevel === 'Item'
                      ? selectedItemLines.find(
                          (line) => String(line.line_no) === selectedItemLineNo
                        )?.source_attributes
                      : selectedTenderLines.find((line) => line.id === selectedTenderId)
                          ?.source_attributes)?.[detailReferenceField] ?? 'not recorded'
                  )}
                </p>
                <Field label="Corrected reference value">
                  <input
                    value={clearDetailReference ? '' : value}
                    onChange={(event) => {
                      setValue(event.target.value);
                      setClearDetailReference(false);
                    }}
                    maxLength={255}
                    placeholder="Enter the corrected value"
                    disabled={clearDetailReference}
                  />
                </Field>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={clearDetailReference}
                    onChange={(event) => {
                      setClearDetailReference(event.target.checked);
                      if (event.target.checked) setValue('');
                    }}
                  />
                  <span>Clear this reference field</span>
                </label>
              </div>
            )}
            {kind === 'PaidOutDetail' && (
              <div className="stack stack-sm">
                <Field label="Paid-out field">
                  <select
                    value={paidOutField}
                    onChange={(event) => setPaidOutField(event.target.value)}
                  >
                    <option value="vendor_number">Vendor number</option>
                    <option value="vendor_invoice_number">Vendor invoice number</option>
                    <option value="proof_of_delivery_number">Proof of delivery number</option>
                    <option value="payment_reference_number">Payment reference number</option>
                  </select>
                </Field>
                <p className="hint">
                  Current value: {picked?.paid_out_details?.[paidOutField] || 'not recorded'}
                </p>
                <Field label="Corrected value">
                  <input
                    value={value}
                    onChange={(event) => setValue(event.target.value)}
                    maxLength={paidOutField === 'vendor_number' ? 10 : 30}
                  />
                </Field>
              </div>
            )}
            {kind === 'Reference' && (
              <div className="stack stack-sm">
                <Field label="Correct reference">
                  <input
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                    placeholder="Payment or settlement reference"
                  />
                </Field>
                {selectedTenderLines.length === 1 && (
                  <p className="hint">
                    This reference will update the transaction’s only tender entry.
                  </p>
                )}
                {tenderLookupReady && selectedTenderLines.length === 0 && transactionId && (
                  <p className="hint">
                    No tender entry is recorded; this will update the transaction-level reference.
                  </p>
                )}
              </div>
            )}
            {missing && (
              <Card title="Optional receipt detail">
                <p className="hint">
                  Add the receipt lines and split tenders available from your evidence. Incomplete
                  detail is blocked; totals that disagree with the transaction are retained and
                  flagged for audit review. Without split tender rows, the tender selected above is
                  recorded for the full transaction amount.
                </p>
                {(manualLines.length > 0 ||
                  manualDiscounts.length > 0 ||
                  manualTenders.length > 0) && (
                  <div aria-live="polite">
                    <h3>Receipt preview</h3>
                    <dl className="kv">
                      {manualLines.length > 0 && (
                        <>
                          <dt>Items</dt>
                          <dd>{money(receiptPreview.gross)}</dd>
                          <dt>Tax</dt>
                          <dd>{money(receiptPreview.tax)}</dd>
                        </>
                      )}
                      {manualDiscounts.length > 0 && (
                        <>
                          <dt>Discounts</dt>
                          <dd>− {money(receiptPreview.discounts)}</dd>
                        </>
                      )}
                      {manualLines.length > 0 && (
                        <>
                          <dt>Expected total</dt>
                          <dd>{money(receiptPreview.expected)}</dd>
                          <dt>Difference from transaction</dt>
                          <dd>{money(receiptPreview.totalVariance)}</dd>
                        </>
                      )}
                      {manualTenders.length > 0 && (
                        <>
                          <dt>Tenders</dt>
                          <dd>{money(receiptPreview.tendered)}</dd>
                          <dt>Tender difference</dt>
                          <dd>{money(receiptPreview.tenderVariance)}</dd>
                        </>
                      )}
                    </dl>
                    {(manualLines.length > 0 && Math.abs(receiptPreview.totalVariance) > 0.01) ||
                    (manualTenders.length > 0 && Math.abs(receiptPreview.tenderVariance) > 0.01) ? (
                      <Alert tone="warning">
                        The receipt detail differs from the transaction amount. Finance approval
                        retains the evidence and marks the new transaction Unbalanced.
                      </Alert>
                    ) : null}
                  </div>
                )}
                <div className="section-heading">
                  <h3>Items</h3>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      setManualLines((rows) => [
                        ...rows,
                        {
                          item_code: '',
                          description: '',
                          quantity: '1',
                          unit_price: '',
                          original_unit_price: '',
                          price_override_reason: '',
                          return_reason: '',
                          item_type: '',
                          item_status: '',
                          selling_uom: '',
                          uom_quantity: '',
                          line_salesperson_id: '',
                          swiped_or_scanned_at_pos: '',
                          taxable: '',
                          drop_ship: '',
                          pump: '',
                          recipient_state: '',
                          recipient_country: '',
                          reference_8: '',
                          customer_order_no: '',
                          customer_order_line_no: '',
                          customer_order_date: '',
                          media_id: '',
                          selling_item: '',
                          sales_type: '',
                          fulfillment_order_no: '',
                          return_warehouse: '',
                          return_without_inventory: '',
                          return_disposition: '',
                          tax_rate: '0',
                          tax_code: '',
                        },
                      ])
                    }
                  >
                    Add item
                  </Button>
                </div>
                {manualLines.map((line, index) => (
                  <div className="cfg-form" key={`line-${index}`}>
                    <Field label={`Item ${index + 1}`}>
                      <SearchSelect
                        label={`Item ${index + 1}`}
                        value={line.item_code}
                        placeholder="Search item or enter SKU"
                        options={itemOptions}
                        onSearch={setItemQuery}
                        allowCustom
                        onChange={(item_code) =>
                          setManualLines((rows) =>
                            rows.map((row, i) => (i === index ? { ...row, item_code } : row))
                          )
                        }
                      />
                    </Field>
                    <Field label="Description">
                      <input
                        value={line.description}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, description: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <details className="cfg-details">
                      <summary>Item status and POS attributes</summary>
                      <div className="cfg-form">
                        <Field label="Item type">
                          <input
                            maxLength={255}
                            value={line.item_type}
                            onChange={(e) =>
                              setManualLines((rows) =>
                                rows.map((row, i) =>
                                  i === index ? { ...row, item_type: e.target.value } : row
                                )
                              )
                            }
                          />
                        </Field>
                        <Field label="Item status">
                          <select
                            value={line.item_status}
                            onChange={(e) =>
                              setManualLines((rows) =>
                                rows.map((row, i) =>
                                  i === index ? { ...row, item_status: e.target.value } : row
                                )
                              )
                            }
                          >
                            <option value="">Not specified</option>
                            <option value="Sale">Sale</option>
                            <option value="Return">Return</option>
                          </select>
                        </Field>
                        {(
                          [
                            ['selling_uom', 'Selling UOM'],
                            ['line_salesperson_id', 'Salesperson ID'],
                            ['pump', 'Pump'],
                            ['recipient_state', 'Recipient state'],
                            ['recipient_country', 'Recipient country'],
                            ['reference_8', 'Reference 8'],
                          ] as const
                        ).map(([field, label]) => (
                          <Field label={label} key={field}>
                            <input
                              maxLength={255}
                              value={line[field]}
                              onChange={(e) =>
                                setManualLines((rows) =>
                                  rows.map((row, i) =>
                                    i === index ? { ...row, [field]: e.target.value } : row
                                  )
                                )
                              }
                            />
                          </Field>
                        ))}
                        <Field label="UOM quantity">
                          <input
                            type="number"
                            min="0.001"
                            step="0.001"
                            value={line.uom_quantity}
                            onChange={(e) =>
                              setManualLines((rows) =>
                                rows.map((row, i) =>
                                  i === index ? { ...row, uom_quantity: e.target.value } : row
                                )
                              )
                            }
                          />
                        </Field>
                        {(
                          [
                            ['swiped_or_scanned_at_pos', 'Swiped or scanned at POS'],
                            ['taxable', 'Taxable'],
                            ['drop_ship', 'Drop ship'],
                          ] as const
                        ).map(([field, label]) => (
                          <Field label={label} key={field}>
                            <select
                              value={line[field]}
                              onChange={(e) =>
                                setManualLines((rows) =>
                                  rows.map((row, i) =>
                                    i === index ? { ...row, [field]: e.target.value } : row
                                  )
                                )
                              }
                            >
                              <option value="">Not specified</option>
                              <option value="true">Yes</option>
                              <option value="false">No</option>
                            </select>
                          </Field>
                        ))}
                      </div>
                    </details>
                    <details className="cfg-details">
                      <summary>Customer order attributes</summary>
                      <div className="cfg-form">
                        {(
                          [
                            ['customer_order_no', 'Customer order number'],
                            ['customer_order_line_no', 'Customer order line number'],
                            ['media_id', 'Media ID'],
                            ['selling_item', 'Selling item'],
                            ['sales_type', 'Sales type'],
                            ['fulfillment_order_no', 'Fulfillment order number'],
                            ['return_warehouse', 'Return warehouse'],
                            ['return_disposition', 'Return disposition'],
                          ] as const
                        ).map(([field, label]) => (
                          <Field label={label} key={field}>
                            <input
                              maxLength={255}
                              value={line[field]}
                              onChange={(e) =>
                                setManualLines((rows) =>
                                  rows.map((row, i) =>
                                    i === index ? { ...row, [field]: e.target.value } : row
                                  )
                                )
                              }
                            />
                          </Field>
                        ))}
                        <Field label="Customer order date">
                          <input
                            type="date"
                            value={line.customer_order_date}
                            onChange={(e) =>
                              setManualLines((rows) =>
                                rows.map((row, i) =>
                                  i === index
                                    ? { ...row, customer_order_date: e.target.value }
                                    : row
                                )
                              )
                            }
                          />
                        </Field>
                        <Field label="Return without inventory">
                          <select
                            value={line.return_without_inventory}
                            onChange={(e) =>
                              setManualLines((rows) =>
                                rows.map((row, i) =>
                                  i === index
                                    ? { ...row, return_without_inventory: e.target.value }
                                    : row
                                )
                              )
                            }
                          >
                            <option value="">Not specified</option>
                            <option value="true">Yes</option>
                            <option value="false">No</option>
                          </select>
                        </Field>
                      </div>
                    </details>
                    <Field label="Qty">
                      <input
                        type="number"
                        min="0.001"
                        step="0.001"
                        value={line.quantity}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, quantity: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Unit price">
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        value={line.unit_price}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, unit_price: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Field
                      label="Original unit price"
                      hint="Optional; used when this item has a price override."
                    >
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        value={line.original_unit_price}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, original_unit_price: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Price override reason">
                      <input
                        maxLength={255}
                        value={line.price_override_reason}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, price_override_reason: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    {(['Return', 'Refund'].includes(transactionType) ||
                      line.item_status === 'Return') && (
                      <Field label="Return reason code">
                        <input
                          maxLength={255}
                          value={line.return_reason}
                          onChange={(e) =>
                            setManualLines((rows) =>
                              rows.map((row, i) =>
                                i === index ? { ...row, return_reason: e.target.value } : row
                              )
                            )
                          }
                        />
                      </Field>
                    )}
                    <Field label="Tax %">
                      <input
                        type="number"
                        min="0"
                        max="100"
                        step="0.01"
                        value={line.tax_rate}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, tax_rate: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Tax code">
                      <input
                        value={line.tax_code}
                        onChange={(e) =>
                          setManualLines((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, tax_code: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setManualLines((rows) => rows.filter((_, i) => i !== index));
                        setManualDiscounts((rows) =>
                          rows.map((discount) => {
                            const lineNo = Number(discount.line_no);
                            if (!lineNo || !Number.isInteger(lineNo)) return discount;
                            if (lineNo === index + 1) return { ...discount, line_no: '' };
                            return lineNo > index + 1
                              ? { ...discount, line_no: String(lineNo - 1) }
                              : discount;
                          })
                        );
                      }}
                    >
                      Remove item
                    </Button>
                  </div>
                ))}
                <div className="section-heading">
                  <h3>Discounts</h3>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      setManualDiscounts((rows) => [
                        ...rows,
                        { kind: 'Promotion', code: '', amount: '', line_no: '' },
                      ])
                    }
                  >
                    Add discount
                  </Button>
                </div>
                {manualDiscounts.map((discount, index) => (
                  <div className="cfg-form" key={`discount-${index}`}>
                    <Field label="Kind">
                      <select
                        value={discount.kind}
                        onChange={(e) =>
                          setManualDiscounts((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, kind: e.target.value } : row
                            )
                          )
                        }
                      >
                        {['Promotion', 'Coupon', 'Voucher', 'Manual'].map((kind) => (
                          <option key={kind}>{kind}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Code">
                      <input
                        value={discount.code}
                        onChange={(e) =>
                          setManualDiscounts((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, code: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Applies to">
                      <select
                        value={discount.line_no}
                        onChange={(e) =>
                          setManualDiscounts((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, line_no: e.target.value } : row
                            )
                          )
                        }
                      >
                        <option value="">Whole sale</option>
                        {manualLines.map((line, lineIndex) => (
                          <option key={lineIndex} value={lineIndex + 1}>
                            Item {lineIndex + 1}
                            {line.item_code.trim() ? ` · ${line.item_code.trim()}` : ''}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Amount">
                      <input
                        type="number"
                        min="0.01"
                        step="0.01"
                        value={discount.amount}
                        onChange={(e) =>
                          setManualDiscounts((rows) =>
                            rows.map((row, i) =>
                              i === index ? { ...row, amount: e.target.value } : row
                            )
                          )
                        }
                      />
                    </Field>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        setManualDiscounts((rows) => rows.filter((_, i) => i !== index))
                      }
                    >
                      Remove discount
                    </Button>
                  </div>
                ))}
                <div className="section-heading">
                  <h3>Tenders</h3>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      setManualTenders((rows) => [
                        ...rows,
                        { tender_type: tender, amount: '', reference: '', authorization: '' },
                      ])
                    }
                  >
                    Add tender
                  </Button>
                </div>
                {manualTenders.map((row, index) => (
                  <div className="cfg-form" key={`tender-${index}`}>
                    <Field label="Tender type">
                      <select
                        value={row.tender_type}
                        onChange={(e) =>
                          setManualTenders((rows) =>
                            rows.map((item, i) =>
                              i === index ? { ...item, tender_type: e.target.value } : item
                            )
                          )
                        }
                      >
                        {tenders.map((name) => (
                          <option key={name}>{name}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Amount">
                      <input
                        type="number"
                        min="0.01"
                        step="0.01"
                        value={row.amount}
                        onChange={(e) =>
                          setManualTenders((rows) =>
                            rows.map((item, i) =>
                              i === index ? { ...item, amount: e.target.value } : item
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Reference">
                      <input
                        value={row.reference}
                        onChange={(e) =>
                          setManualTenders((rows) =>
                            rows.map((item, i) =>
                              i === index ? { ...item, reference: e.target.value } : item
                            )
                          )
                        }
                      />
                    </Field>
                    <Field label="Authorization">
                      <input
                        value={row.authorization}
                        onChange={(e) =>
                          setManualTenders((rows) =>
                            rows.map((item, i) =>
                              i === index ? { ...item, authorization: e.target.value } : item
                            )
                          )
                        }
                      />
                    </Field>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setManualTenders((rows) => rows.filter((_, i) => i !== index))}
                    >
                      Remove tender
                    </Button>
                  </div>
                ))}
              </Card>
            )}
          </Card>

          <Card title="4. Why is this correction supported?">
            <Field
              label="Evidence and rationale"
              hint="Describe the receipt, source record, settlement report or other evidence you reviewed."
            >
              <textarea rows={4} value={rationale} onChange={(e) => setRationale(e.target.value)} />
            </Field>
            <div className="action-buttons">
              <Button variant="primary" disabled={!valid || busy} onClick={submit}>
                {busy ? 'Submitting…' : 'Submit for Finance review'}
              </Button>
              <Button onClick={() => router.push(backHref)}>Cancel</Button>
            </div>
          </Card>
        </div>

        <aside className="corr-summary">
          <Card title="Your proposal">
            <Badge variant="secondary" size="sm">
              Source remains immutable
            </Badge>
            <dl className="kv">
              <dt>Type</dt>
              <dd>{pretty(kind)}</dd>
              <dt>Target</dt>
              <dd>
                {missing
                  ? 'New manual record'
                  : transactionId
                    ? picked?.store_id && picked.business_date
                      ? `${picked.store_id} · ${picked.business_date}`
                      : transactionId
                    : '—'}
              </dd>
              <dt>Effect</dt>
              <dd>{valid || missing || value || Number(amount) ? describe(kind, payload) : '—'}</dd>
              <dt>Why</dt>
              <dd>{rationale.trim() || '—'}</dd>
            </dl>
            {kind === 'ItemAddition' &&
              value.trim() &&
              addedItemPrice.trim() &&
              itemLookupReady &&
              itemAdditionImpact &&
              picked && (
                <section className="corr-impact-preview" aria-label="Item addition impact preview">
                  <h3>Impact after Finance approval</h3>
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Affected value</th>
                          <th scope="col">Change</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <th scope="row">Transaction amount</th>
                          <td>
                            {caseMoney(picked.signed_amount, picked.currency)} →{' '}
                            {caseMoney(picked.signed_amount, picked.currency)} · unchanged
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">Item detail lines</th>
                          <td>
                            {itemAdditionImpact.currentLineCount} →{' '}
                            {itemAdditionImpact.resultingLineCount}
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">Item gross subtotal</th>
                          <td>
                            {caseMoney(itemAdditionImpact.currentGrossCents / 100, picked.currency)}{' '}
                            →{' '}
                            {caseMoney(
                              itemAdditionImpact.resultingGrossCents / 100,
                              picked.currency
                            )}
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">Added item line</th>
                          <td>
                            {value.trim()} · {addedItemQuantity} ×{' '}
                            {caseMoney(addedItemPrice, picked.currency)} ={' '}
                            {caseMoney(itemAdditionImpact.addedGrossCents / 100, picked.currency)}
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">Added line tax</th>
                          <td>
                            {caseMoney(itemAdditionImpact.addedTaxCents / 100, picked.currency)} ·{' '}
                            {Number(addedItemTaxRate) === 0
                              ? 'no tax'
                              : addedItemTaxTreatment === 'add'
                                ? 'add to tax summary'
                                : addedItemTaxTreatment === 'included'
                                  ? 'use existing tax summary'
                                  : 'select tax summary treatment'}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  {itemAdditionImpact.valid ? (
                    <p className="hint">
                      The transaction header and tenders stay unchanged. Re-audit the added line and
                      re-total the Store Day after approval.
                    </p>
                  ) : (
                    <p className="hint">
                      The shown amounts are rounded estimates. Correct quantity, unit price, or tax
                      rate to match the receipt before submitting.
                    </p>
                  )}
                  <Link
                    href={`/store-days/${encodeURIComponent(picked.store_id)}/${picked.business_date}`}
                  >
                    Review affected Store Day
                  </Link>
                </section>
              )}
            {kind === 'TenderAddition' && tenderLookupReady && tenderAdditionImpact && picked && (
              <section className="corr-impact-preview" aria-label="Tender balance preview">
                <h3>Balance after proposed tender</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Amount</th>
                        <th scope="col">Current / proposed</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <th scope="row">Transaction total</th>
                        <td>
                          {caseMoney(
                            (tenderAdditionImpact.transactionCents / 100).toFixed(2),
                            picked.currency
                          )}
                        </td>
                      </tr>
                      <tr>
                        <th scope="row">Existing tenders</th>
                        <td>
                          {caseMoney(
                            (tenderAdditionImpact.existingTenderCents / 100).toFixed(2),
                            picked.currency
                          )}
                        </td>
                      </tr>
                      <tr>
                        <th scope="row">Proposed tender</th>
                        <td>
                          {amount
                            ? caseMoney(
                                (tenderAdditionImpact.proposedTenderCents / 100).toFixed(2),
                                picked.currency
                              )
                            : '—'}
                        </td>
                      </tr>
                      <tr>
                        <th scope="row">Tender total after proposal</th>
                        <td>
                          {caseMoney(
                            (tenderAdditionImpact.resultingTenderCents / 100).toFixed(2),
                            picked.currency
                          )}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <p>
                  {tenderAdditionImpact.varianceCents === 0
                    ? 'Balanced after proposed tender.'
                    : tenderAdditionImpact.varianceCents > 0
                      ? `Tender short by ${caseMoney((tenderAdditionImpact.varianceCents / 100).toFixed(2), picked.currency)}.`
                      : `Tender exceeds transaction by ${caseMoney((Math.abs(tenderAdditionImpact.varianceCents) / 100).toFixed(2), picked.currency)}.`}
                </p>
                <small>
                  Preview only. After approval, re-audit the transaction and re-total its Store Day
                  before case closure.
                </small>
              </section>
            )}
            {kind === 'Item' &&
              picked &&
              selectedItemLineNo &&
              value.trim() &&
              itemCorrectionContextReady &&
              (() => {
                const line = selectedItemLines.find(
                  (item) => String(item.line_no) === selectedItemLineNo
                );
                if (!line) return null;
                return (
                  <section className="corr-impact-preview" aria-label="Correction impact preview">
                    <h3>Impact after Finance approval</h3>
                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Affected value</th>
                            <th scope="col">Change</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <th scope="row">Line {line.line_no} Product code</th>
                            <td>
                              <div className="corr-product-code-change">
                                <span>
                                  <small>Current Product</small>
                                  <code>{line.item_code}</code>
                                </span>
                                <span className="corr-product-code-arrow" aria-hidden="true">
                                  →
                                </span>
                                <span>
                                  <small>Proposed Product</small>
                                  <code>{value.trim()}</code>
                                </span>
                              </div>
                            </td>
                          </tr>
                          <tr>
                            <th scope="row">Transaction amount</th>
                            <td>
                              {caseMoney(picked.signed_amount, picked.currency)} →{' '}
                              {caseMoney(picked.signed_amount, picked.currency)} · unchanged
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                    <p className="hint">
                      After approval, re-audit the transaction and re-total its Store Day. Product
                      attribution and audit rules update on re-audit.
                    </p>
                    <Link
                      href={`/store-days/${encodeURIComponent(picked.store_id)}/${picked.business_date}`}
                    >
                      Review affected Store Day
                    </Link>
                  </section>
                );
              })()}
            {!['ItemAddition', 'TenderAddition'].includes(kind) && (
              <p className="hint">{active.help}</p>
            )}
            {missing && (
              <p className="hint">
                Approval creates an immutable manual source record and a linked canonical
                transaction.
              </p>
            )}
            <section className="cfg-details" aria-label="Values that will be submitted">
              <h3>Values that will be submitted</h3>
              <StructuredValue value={payload} />
            </section>
          </Card>
        </aside>
      </div>
    </div>
  );
}
