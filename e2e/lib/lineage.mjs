import { check } from './checks.mjs';

/** Check both the POS original-sale reference and the sale/product linkage the application resolved. */
export async function verifyReturnLineage(apiCall, store, date, expected) {
  const query = new URLSearchParams({
    store_id: store,
    date_from: date,
    date_to: date,
    page_size: '200',
  });
  const listed = await apiCall('GET', `/api/transactions?${query}`);
  if (listed.status !== 200 || !Array.isArray(listed.data?.items)) {
    throw new Error(
      `Could not load transactions for return-lineage check (HTTP ${listed.status}).`
    );
  }

  const returns = listed.data.items.filter((item) => item.transaction_type === 'Return');
  if (returns.length !== 1) {
    return {
      checks: [check('Return transaction count', 1, returns.length)],
      returnId: null,
      originalId: null,
    };
  }

  const returnRow = returns[0];
  const detailResponse = await apiCall(
    'GET',
    `/api/transactions/${encodeURIComponent(returnRow.id)}`
  );
  if (detailResponse.status !== 200 || !detailResponse.data?.returns) {
    throw new Error(
      `Could not load return lineage for ${returnRow.id} (HTTP ${detailResponse.status}).`
    );
  }

  const returnDetail = detailResponse.data.returns;
  const original = returnDetail.original;
  const product = returnDetail.items?.find((item) => item.item_code === expected.productCode);
  return {
    checks: [
      check('Return transaction count', 1, returns.length),
      check(
        'POS reference identifies the intended original sale',
        true,
        String(returnRow.original_reference ?? '').endsWith(expected.originalReferenceSuffix)
      ),
      check('Return is linked to an original Sale', true, Boolean(original?.id)),
      check('Returned Product exists on the linked Sale', expected.soldQuantity, product?.sold_qty),
    ],
    returnId: returnRow.id,
    originalId: original?.id ?? null,
  };
}
