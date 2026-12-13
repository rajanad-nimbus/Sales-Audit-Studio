import type { NimbusException } from '@/lib/api';
import type { ReconciliationDetail } from '@/lib/api';
import Link from 'next/link';
import { Alert } from '@/components/ui';

export function singleReportedProductCode(
  reconciliation: ReconciliationDetail | null
): string | undefined {
  if (
    !reconciliation ||
    reconciliation.has_more !== false ||
    reconciliation.records.length === 0 ||
    reconciliation.records.some((record) => !record.lines?.length)
  ) {
    return undefined;
  }
  const codes = reconciliation.records.flatMap((record) =>
    (record.lines ?? []).map((line) => line.item_code.trim())
  );
  if (
    !codes.length ||
    codes.some((code) => !code || code.toLocaleUpperCase() === 'NO-SKU') ||
    new Set(codes).size !== 1
  ) {
    return undefined;
  }
  return codes[0];
}

export function singleReportedProductTransactionId(
  reconciliation: ReconciliationDetail | null
): string | undefined {
  if (!reconciliation || reconciliation.has_more !== false || reconciliation.records.length !== 1) {
    return undefined;
  }
  const transactionId = reconciliation.records[0].transaction_id.trim();
  return transactionId || undefined;
}

function singleReportedPosTransactionId(
  reconciliation: ReconciliationDetail | null
): string | undefined {
  if (
    !reconciliation ||
    reconciliation.has_more !== false ||
    reconciliation.records.length !== 1 ||
    reconciliation.records[0].source_system !== 'POS'
  ) {
    return undefined;
  }
  return reconciliation.records[0].transaction_id.trim() || undefined;
}

function singleReportedPosIdentifier(
  reconciliation: ReconciliationDetail | null,
  field: 'source_store_id' | 'register_id' | 'cashier_id'
): string | undefined {
  if (!reconciliation || reconciliation.has_more !== false || reconciliation.records.length === 0)
    return undefined;
  const records = reconciliation.records.filter((record) => record.source_system === 'POS');
  if (!records.length) return undefined;
  const sourceField =
    field === 'source_store_id'
      ? 'source_store_id'
      : field === 'register_id'
        ? 'source_register_id'
        : 'source_cashier_id';
  const identifiers = new Set(
    records.map((record) => {
      const normalized = record[field]?.trim();
      const sourceReported = record[sourceField]?.trim();
      if (
        normalized &&
        sourceReported &&
        normalized.toLocaleUpperCase() !== sourceReported.toLocaleUpperCase()
      )
        return '';
      return sourceReported || normalized || '';
    })
  );
  const identifier = identifiers.size === 1 ? [...identifiers][0] : undefined;
  return identifier || undefined;
}

/** Action paths for POS store/register/cashier reference findings. */
export function CaseOperatorResolutionPaths({
  exceptions,
  reconciliation,
  storeId,
  businessDate,
  caseId,
  canUploadFoundationBatch,
}: {
  exceptions: NimbusException[];
  reconciliation: ReconciliationDetail | null;
  storeId: string;
  businessDate: string;
  caseId: string;
  canUploadFoundationBatch: boolean;
}) {
  const findings = exceptions
    .filter((item) =>
      ['STORE_NOT_FOUND', 'REGISTER_NOT_FOUND', 'CASHIER_NOT_FOUND'].includes(item.exception_type)
    )
    .map((item) => {
      const isRegister = item.exception_type === 'REGISTER_NOT_FOUND';
      const isStore = item.exception_type === 'STORE_NOT_FOUND';
      const category = isStore ? 'Store' : isRegister ? 'Register' : 'Cashier';
      const identifier = isStore
        ? singleReportedPosIdentifier(reconciliation, 'source_store_id')
        : singleReportedPosIdentifier(reconciliation, isRegister ? 'register_id' : 'cashier_id');
      const params = new URLSearchParams({
        tab: isStore ? 'stores' : 'registers',
        case_id: caseId,
        store_id: storeId,
        business_date: businessDate,
        category,
      });
      if (identifier) params.set('code', identifier);
      const transactionId = singleReportedPosTransactionId(reconciliation);
      if (category !== 'Store' && transactionId) params.set('transaction_id', transactionId);
      return {
        label: `${category} ID not found`,
        category,
        identifier,
        href: `/foundation?${params.toString()}`,
      };
    });
  if (!findings.length) return null;

  return (
    <section
      className="case-resolution-paths"
      aria-label="Store, register, and cashier resolution paths"
    >
      <h4>Verify the POS identifiers before resolving</h4>
      <div className="table-scroll">
        <table className="data-table" aria-label="Store, register, and cashier resolution paths">
          <thead>
            <tr>
              <th scope="col">Finding</th>
              <th scope="col">Action</th>
              <th scope="col">Recheck</th>
            </tr>
          </thead>
          <tbody>
            {findings.map((finding) => (
              <tr key={`${finding.category}-${finding.identifier ?? 'unknown'}`}>
                <th scope="row">{finding.label}</th>
                <td>
                  {finding.identifier ? (
                    <>
                      POS sent <code>{finding.identifier}</code>. Confirm it against the source
                      record and active {finding.category} references.
                    </>
                  ) : (
                    `Confirm the POS ${finding.category.toLowerCase()} ID from complete source records; no single code can be safely prefilled.`
                  )}{' '}
                  {canUploadFoundationBatch ? (
                    <Link href={finding.href}>
                      {finding.category === 'Store'
                        ? 'Review Store references'
                        : `Review ${finding.category} references`}
                    </Link>
                  ) : (
                    'Ask Finance or IT to review the reference or source mapping.'
                  )}
                </td>
                <td>
                  {finding.category === 'Store'
                    ? canUploadFoundationBatch
                      ? 'If Store setup is missing, upload an approved ERP sync batch. If the POS mapping is wrong, have its owner correct the source. Then rerun audit and re-total the Store Day.'
                      : 'Ask Finance or IT to upload an approved ERP sync batch for missing Store setup, or have the POS owner correct the source mapping. Then rerun audit and re-total the Store Day.'
                    : canUploadFoundationBatch
                      ? `If ${finding.category} setup is missing, upload an approved ERP sync batch. If the POS mapping is wrong, have its owner correct the source. Then rerun audit and re-total the Store Day.`
                      : `Ask Finance or IT to upload an approved ERP sync batch for missing ${finding.category} setup, or have the POS owner correct the source mapping. Then rerun audit and re-total the Store Day.`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="case-resolution-gate">
        <b>Close gate:</b> every linked POS transaction must pass fresh validation. Current
        reference status alone does not prove the ID was valid on the sale date. After an approved
        ERP sync, rerun transaction validation and re-total the affected Store Day before closing.
      </p>
    </section>
  );
}

/** Whether complete linked transaction detail has a Product code on any reported line. */
export function reportedProductCodeState(
  reconciliation: ReconciliationDetail | null
): 'blank' | 'present' | 'incomplete' {
  if (
    !reconciliation ||
    reconciliation.has_more !== false ||
    reconciliation.records.length === 0 ||
    reconciliation.records.some((record) => !record.lines?.length)
  ) {
    return 'incomplete';
  }
  const codes = reconciliation.records.flatMap((record) =>
    (record.lines ?? []).map((line) => line.item_code.trim())
  );
  if (!codes.length) return 'incomplete';
  return codes.every((code) => !code || code.toLocaleUpperCase() === 'NO-SKU')
    ? 'blank'
    : 'present';
}

/** Roles accepted by the correction proposal API for shared Sales Audit work. */
export function canProposeProductCorrection(role?: string): boolean {
  return ['admin', 'analyst', 'finance', 'it'].includes(role ?? '');
}

/** Visible, scenario-specific remedies for a POS product lookup failure. */
export function CaseResolutionPaths({
  exceptions,
  storeId,
  businessDate,
  reportedProductCode,
  transactionId,
  caseId,
  canUploadFoundationBatch,
  canProposeCorrections = false,
  productCodeState = 'present',
  appliedSnapshotRevision,
  existingProductStatus,
  productEffectiveDateSupport,
  productValidOnBusinessDate,
  posCodeSuppressionConfirmed = false,
  posCodeSuppressionConflict = false,
  posSourceCodeMismatch = false,
  posSourceProductCode,
  posSourceCodeUnverified = false,
  posCodeSuppressionIncomplete = false,
}: {
  exceptions: NimbusException[];
  storeId: string;
  businessDate: string;
  reportedProductCode?: string;
  transactionId?: string;
  caseId: string;
  canUploadFoundationBatch: boolean;
  canProposeCorrections?: boolean;
  productCodeState?: 'blank' | 'present' | 'incomplete';
  /** Revision from a completed, cited lookup confirming this code is absent. */
  appliedSnapshotRevision?: number;
  /** Current exact-code lookup result, when the latest applied snapshot contains the Product. */
  existingProductStatus?: string;
  productEffectiveDateSupport?: string | null;
  productValidOnBusinessDate?: boolean | null;
  posCodeSuppressionConfirmed?: boolean;
  posCodeSuppressionConflict?: boolean;
  posSourceCodeMismatch?: boolean;
  posSourceProductCode?: string;
  posSourceCodeUnverified?: boolean;
  posCodeSuppressionIncomplete?: boolean;
}) {
  if (!exceptions.some((item) => item.exception_type === 'SKU_NOT_FOUND')) return null;
  const productExistsInCurrentLookup =
    !!existingProductStatus && existingProductStatus !== 'not_found_in_applied_snapshot';
  const canShowAppliedSnapshotPath =
    appliedSnapshotRevision !== undefined &&
    productCodeState === 'present' &&
    !posCodeSuppressionConfirmed &&
    !posCodeSuppressionConflict &&
    !posCodeSuppressionIncomplete &&
    !posSourceCodeMismatch &&
    !posSourceCodeUnverified;
  const productSetupParams = new URLSearchParams({
    tab: 'products',
    case_id: caseId,
    store_id: storeId,
    business_date: businessDate,
  });
  if (reportedProductCode) productSetupParams.set('code', reportedProductCode);
  if (transactionId) productSetupParams.set('transaction_id', transactionId);
  const productBatchParams = new URLSearchParams({
    tab: 'foundation',
    foundation_tab: 'products',
    case_id: caseId,
    store_id: storeId,
    business_date: businessDate,
  });
  if (reportedProductCode) productBatchParams.set('code', reportedProductCode);
  if (transactionId) productBatchParams.set('transaction_id', transactionId);
  productBatchParams.set('view', 'upload');
  productBatchParams.delete('tab');
  const productBatchHref = `/foundation?${productBatchParams.toString()}`;
  const productsHref = `/foundation?${productSetupParams.toString()}`;
  const transactionHref = transactionId
    ? `/transactions/${encodeURIComponent(transactionId)}#source-record`
    : undefined;
  const productCorrectionHref = transactionId
    ? `/corrections/new?${new URLSearchParams({
        kind: 'Item',
        transaction_id: transactionId,
        case_id: caseId,
      }).toString()}`
    : undefined;

  return (
    <section className="case-resolution-paths" aria-label="Product resolution paths">
      <h4>
        {posCodeSuppressionIncomplete
          ? 'Complete transaction detail before choosing a remedy'
          : posSourceCodeMismatch || posCodeSuppressionConflict
            ? 'Conflicting Product evidence · verify before acting'
            : posSourceCodeUnverified
              ? 'Verify the POS Product code before choosing a remedy'
              : posCodeSuppressionConfirmed
                ? 'Next steps: recover the Product code'
                : productCodeState === 'blank'
                  ? 'Recover the Product code before choosing a remedy'
                  : productCodeState === 'incomplete'
                    ? 'Load complete transaction detail before choosing a remedy'
                    : productExistsInCurrentLookup
                      ? 'Review the existing Product before revalidation'
                      : appliedSnapshotRevision !== undefined
                        ? 'Product code absent from applied snapshot'
                        : 'Resolve the missing Product'}
      </h4>
      {posCodeSuppressionIncomplete && (
        <Alert tone="warning">
          POS reports an omitted code, but transaction detail is incomplete. Load all lines before
          proposing a correction or Product setup.
        </Alert>
      )}
      {posSourceCodeUnverified && (
        <Alert tone="warning">
          The latest investigation did not compare the POS code with the transaction line.
        </Alert>
      )}
      {posSourceCodeMismatch && (
        <Alert tone="warning">
          POS reports Product code {posSourceProductCode ?? 'unknown'}, while the normalized
          transaction line uses {reportedProductCode ?? 'a different code'}. Confirm the receipt and
          approved source mapping before proposing Product setup or a line correction.
        </Alert>
      )}
      {posCodeSuppressionConflict && !posSourceCodeMismatch && (
        <Alert tone="warning">
          POS says the code was omitted, but transaction detail contains Product code{' '}
          {reportedProductCode ? <code>{reportedProductCode}</code> : 'unknown'}. Refresh both
          records and verify their lineage before acting.
        </Alert>
      )}
      {!posCodeSuppressionIncomplete &&
        !posCodeSuppressionConflict &&
        !posCodeSuppressionConfirmed &&
        productCodeState === 'incomplete' && (
          <Alert tone="warning">
            Transaction detail is incomplete. Load all lines and compare them with the POS record
            before acting.
          </Alert>
        )}
      <div className="table-scroll">
        <table
          className="data-table case-product-resolution-table"
          aria-label="Product resolution paths"
        >
          <thead>
            <tr>
              <th scope="col">Finding</th>
              <th scope="col">Action</th>
              <th scope="col">Recheck</th>
            </tr>
          </thead>
          <tbody>
            {canShowAppliedSnapshotPath && (
              <tr>
                <th scope="row">Applied Product snapshot</th>
                <td>
                  No matching Product at revision {appliedSnapshotRevision}; sale-date validity is
                  still unconfirmed.
                </td>
                <td>
                  Confirm the receipt code. Add it with approved effective dates, or propose a
                  correction to a confirmed Product.
                </td>
              </tr>
            )}
            {posCodeSuppressionIncomplete ||
            (!posCodeSuppressionConfirmed && productCodeState === 'incomplete') ? (
              <tr>
                <th scope="row">Transaction lines are incomplete</th>
                <td>Load all linked lines and compare them with the POS record.</td>
                <td>Confirm the code before choosing a remedy.</td>
              </tr>
            ) : posSourceCodeUnverified ? (
              <tr>
                <th scope="row">Source Product code not verified</th>
                <td>
                  Compare the source and transaction codes.{' '}
                  {transactionHref && <Link href={transactionHref}>Open transaction evidence</Link>}
                </td>
                <td>Confirm the code and approved mapping before choosing a remedy.</td>
              </tr>
            ) : productCodeState === 'blank' && !posCodeSuppressionConfirmed ? (
              <tr>
                <th scope="row">No Product code on the transaction line</th>
                <td>
                  Recover the original code from POS status or mapping. Never guess the Product.
                  {transactionHref && (
                    <>
                      {' '}
                      <Link href={transactionHref}>Open transaction detail</Link>
                    </>
                  )}
                </td>
                <td>Confirm the recovered code against source evidence.</td>
              </tr>
            ) : posCodeSuppressionConfirmed ? (
              <tr>
                <th scope="row">POS status omitted the code</th>
                <td>
                  Correct the POS source record or approved mapping, then sync the recovered code
                  before changing the transaction or Product table.
                </td>
                <td>Confirm the recovered code and approved mapping.</td>
              </tr>
            ) : posSourceCodeMismatch ? (
              <tr>
                <th scope="row">POS and normalized Product codes differ</th>
                <td>
                  POS reports {posSourceProductCode ?? 'a different Product code'}; the transaction
                  line uses {reportedProductCode ?? 'another code'}. Verify the receipt and source
                  mapping. Do not propose Product setup or a correction until the codes are
                  reconciled.
                  {transactionHref && (
                    <>
                      {' '}
                      <Link href={transactionHref}>Review source and transaction evidence</Link>
                    </>
                  )}
                </td>
                <td>Reconcile the source code and approved mapping.</td>
              </tr>
            ) : posCodeSuppressionConflict ? (
              <tr>
                <th scope="row">POS source and transaction conflict</th>
                <td>
                  Refresh POS and transaction records and verify their lineage. Do not propose a
                  Product correction or setup until the reported code is confirmed.
                </td>
                <td>Confirm the source code and record lineage.</td>
              </tr>
            ) : (
              <>
                <tr>
                  <th scope="row">POS code may be wrong</th>
                  <td>
                    Confirm the Product from the receipt; propose a line correction.
                    {canProposeCorrections && transactionHref && productCorrectionHref && (
                      <>
                        {' '}
                        <Link href={transactionHref}>Review transaction evidence</Link>
                        {' · '}
                        <Link href={productCorrectionHref}>Propose Product correction</Link>
                      </>
                    )}
                    {!canProposeCorrections && (
                      <p>
                        Ask an authorized reviewer to propose a correction after checking the
                        receipt.
                        {transactionHref && (
                          <>
                            {' '}
                            <Link href={transactionHref}>Review transaction evidence</Link>
                          </>
                        )}
                      </p>
                    )}
                  </td>
                  <td>Independent Finance approval is required.</td>
                </tr>
                {productExistsInCurrentLookup ? (
                  <tr>
                    <th scope="row">Product exists in the current lookup</th>
                    <td>
                      Status: {existingProductStatus.replaceAll('_', ' ')}.{' '}
                      {productEffectiveDateSupport === 'not_recorded' ||
                      productValidOnBusinessDate === null ||
                      productValidOnBusinessDate === undefined
                        ? 'Sale-date validity is unverified.'
                        : productValidOnBusinessDate
                          ? 'Recorded effective dates cover the sale date.'
                          : 'Recorded effective dates do not cover the sale date.'}{' '}
                      <Link href={productsHref}>Review Product data</Link>
                    </td>
                    <td>
                      Confirm effective dates cover the sale date; refresh Product data. Do not add
                      a duplicate Product.
                    </td>
                  </tr>
                ) : (
                  <tr>
                    <th scope="row">Product may be missing</th>
                    <td>
                      {canUploadFoundationBatch ? (
                        <>
                          Create the approved Product in ERP with effective dates covering the sale,
                          then sync it.{' '}
                          <Link href={productBatchHref}>Open Product batch upload</Link>
                        </>
                      ) : (
                        'Have the Product steward create it in ERP and sync it through a reviewed batch.'
                      )}
                    </td>
                    <td>Confirm the approved Product is synced and valid on the sale date.</td>
                  </tr>
                )}
              </>
            )}
          </tbody>
        </table>
      </div>
      {reportedProductCode && (
        <p className="case-product-reported-code">
          Transaction detail Product code: <code>{reportedProductCode}</code>
        </p>
      )}
      <p className="case-resolution-day-link">
        <b>Next:</b> rerun transaction audit → re-total Store Day → submit for Finance recheck.{' '}
        <Link
          href={`/store-days/${encodeURIComponent(storeId)}/${encodeURIComponent(businessDate)}`}
        >
          Open Store Day
        </Link>{' '}
      </p>
      <p className="case-resolution-gate">
        <b>Close when:</b> all linked lines pass Product validation, Store Day totals are current,
        Finance approves, and synced Products are valid on the sale date.
      </p>
    </section>
  );
}
