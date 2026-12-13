import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import {
  CaseOperatorResolutionPaths,
  CaseResolutionPaths,
  canProposeProductCorrection,
  reportedProductCodeState,
  singleReportedProductCode,
  singleReportedProductTransactionId,
} from './CaseResolutionPaths';
import type { ReconciliationDetail } from '@/lib/api';
import { renderAs, ME } from '@/test/utils';

describe('Product resolution paths', () => {
  it.each(['admin', 'analyst', 'finance', 'it'])(
    'offers Product correction to API-authorized role %s',
    (role) => {
      expect(canProposeProductCorrection(role)).toBe(true);
    }
  );

  it.each(['viewer', undefined])(
    'does not offer Product correction to read-only role %s',
    (role) => {
      expect(canProposeProductCorrection(role)).toBe(false);
    }
  );

  it('prefills only one unambiguous code from a complete reconciliation result', () => {
    const line = (item_code: string) => ({
      line_no: 1,
      item_code,
      description: null,
      quantity: '1',
      unit_price: '8.00',
      gross_amount: '8.00',
      tax_code: null,
      tax_amount: '0.00',
    });
    const record = (lines: ReturnType<typeof line>[]) => ({
      transaction_id: 'T1',
      source_system: 'POS',
      source_record_id: 'receipt-1',
      transaction_type: 'Sale',
      business_date: '2026-12-01',
      event_timestamp: '2026-12-01T10:00:00Z',
      amount: '8.00',
      currency: 'USD',
      payment_reference: null,
      settlement_reference: null,
      settlement_date: '2026-12-01',
      reconciliation_status: 'Matched',
      source_lineage: 'POS',
      lines,
    });
    const reconciliation = {
      has_more: false,
      records: [record([line('SKU-NEW')])],
    } as unknown as ReconciliationDetail;
    expect(singleReportedProductCode(reconciliation)).toBe('SKU-NEW');
    expect(singleReportedProductTransactionId(reconciliation)).toBe('T1');
    expect(reportedProductCodeState(reconciliation)).toBe('present');
    expect(singleReportedProductCode({ ...reconciliation, has_more: true })).toBeUndefined();
    expect(
      singleReportedProductTransactionId({ ...reconciliation, has_more: true })
    ).toBeUndefined();
    expect(
      singleReportedProductCode({
        ...reconciliation,
        has_more: undefined,
      } as unknown as ReconciliationDetail)
    ).toBeUndefined();
    expect(
      singleReportedProductCode({
        ...reconciliation,
        records: [record([line('SKU-NEW'), line('SKU-OTHER')])],
      })
    ).toBeUndefined();
    expect(
      singleReportedProductCode({
        ...reconciliation,
        records: [record([line('')])],
      })
    ).toBeUndefined();
    const blankCodeResult = { ...reconciliation, records: [record([line('')])] };
    expect(singleReportedProductTransactionId(blankCodeResult)).toBe('T1');
    expect(reportedProductCodeState(blankCodeResult)).toBe('blank');
    expect(
      singleReportedProductTransactionId({
        ...reconciliation,
        records: [record([line('SKU-NEW')]), record([line('SKU-NEW')])],
      })
    ).toBeUndefined();
    expect(reportedProductCodeState({ ...reconciliation, has_more: true })).toBe('incomplete');
    expect(
      singleReportedProductCode({
        ...reconciliation,
        records: [record([line('NO-SKU')])],
      })
    ).toBeUndefined();
  });

  it('routes missing-Product cases to the ERP batch upload and affected Store Day', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-NEW"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(screen.getByRole('link', { name: 'Open Product batch upload' })).toHaveAttribute(
      'href',
      '/foundation?foundation_tab=products&case_id=123e4567-e89b-12d3-a456-426614174000&store_id=S1&business_date=2026-12-01&code=SKU-NEW&transaction_id=T1&view=upload'
    );
    expect(screen.getByText('SKU-NEW', { exact: true })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Store Day' })).toHaveAttribute(
      'href',
      '/store-days/S1/2026-12-01'
    );
    const resolutions = screen.getByRole('table', { name: 'Product resolution paths' });
    expect(resolutions).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /POS code may be wrong/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review transaction evidence' })).toHaveAttribute(
      'href',
      '/transactions/T1#source-record'
    );
    expect(screen.getByRole('link', { name: 'Propose Product correction' })).toHaveAttribute(
      'href',
      '/corrections/new?kind=Item&transaction_id=T1&case_id=123e4567-e89b-12d3-a456-426614174000'
    );
    expect(screen.getByText(/independent finance approval is required/i)).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /Product may be missing/ })).toBeInTheDocument();
    expect(
      screen.getByText(
        'Create the approved Product in ERP with effective dates covering the sale, then sync it.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Confirm the approved Product is synced and valid on the sale date.')
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Store Day' }).parentElement).toHaveTextContent(
      /Next: rerun transaction audit.*re-total Store Day.*submit for Finance recheck/i
    );
    expect(screen.queryByText(/After the issue is corrected:/i)).not.toBeInTheDocument();
    expect(
      screen.getByText(/all linked lines pass Product validation/).parentElement
    ).toHaveTextContent(
      'Close when: all linked lines pass Product validation, Store Day totals are current, Finance approves, and synced Products are valid on the sale date.'
    );
    expect(
      screen.queryByRole('row', { name: /POS may have omitted the code/ })
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/POS may have omitted the code/i)).not.toBeInTheDocument();
  });

  it('offers Product setup when the applied lookup explicitly did not find the code', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-NEW"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        appliedSnapshotRevision={7}
        existingProductStatus="not_found_in_applied_snapshot"
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Product code absent from applied snapshot' })
    ).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /Product may be missing/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Product batch upload' })).toBeInTheDocument();
    expect(
      screen.queryByRole('row', { name: /Product exists in the current lookup/ })
    ).not.toBeInTheDocument();
  });

  it('blocks Product setup and correction when the POS code differs from the normalized line', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="D335774F58F-SKU-NEW"
        posSourceProductCode="SKU-NEW"
        posSourceCodeMismatch
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(screen.getByRole('heading', { name: /Conflicting Product evidence/ })).toBeVisible();
    expect(
      screen.getByText(
        /POS reports Product code SKU-NEW, while the normalized transaction line uses D335774F58F-SKU-NEW/
      )
    ).toBeVisible();
    expect(
      screen.getByRole('row', { name: /POS and normalized Product codes differ/ })
    ).toHaveTextContent(
      /Do not propose Product setup or a correction until the codes are reconciled/
    );
    expect(screen.queryByRole('row', { name: /Applied Product snapshot/ })).not.toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Review source and transaction evidence' })
    ).toHaveAttribute('href', '/transactions/T1#source-record');
    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
  });

  it('identifies the normalized Product code when POS says the code was suppressed', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="POS-CODE-17"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        posCodeSuppressionConflict
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(screen.getByRole('heading', { name: /Conflicting Product evidence/ })).toBeVisible();
    expect(
      screen.getByText(
        /POS says the code was omitted, but transaction detail contains Product code/
      )
    ).toHaveTextContent('POS-CODE-17');
    expect(screen.getByText(/Transaction detail Product code/)).toHaveTextContent('POS-CODE-17');
    expect(screen.queryByText(/Reported POS code/)).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Applied Product snapshot/ })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
  });

  it('surfaces a cited Product snapshot absence and limits the next action to receipt confirmation', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-NEW"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Product code absent from applied snapshot' })
    ).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /Applied Product snapshot/ })).toBeInTheDocument();
    const snapshotRow = screen.getByRole('row', { name: /Applied Product snapshot/ });
    expect(snapshotRow.textContent).toMatch(/No matching Product at revision 7/);
    expect(snapshotRow.textContent).toMatch(/sale-date validity is still unconfirmed/);
    expect(
      screen.queryByRole('row', { name: /POS may have omitted the code/ })
    ).not.toBeInTheDocument();
  });

  it('does not invent a Product code when the POS line has no usable code', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        productCodeState="blank"
      />,
      ME('finance')
    );

    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Reported POS code/)).not.toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: /Recover the Product code before choosing a remedy/ })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('row', { name: /No Product code on the transaction line/ })
    ).toBeInTheDocument();
    expect(screen.getByText(/Never guess the Product/)).toBeInTheDocument();
  });

  it('routes users without Product access to the authorized setup owner', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-NEW"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch={false}
        canProposeCorrections
      />,
      ME('analyst')
    );

    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(
        'Have the Product steward create it in ERP and sync it through a reviewed batch.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /POS code may be wrong/ })).toBeInTheDocument();
  });

  it('does not offer a forbidden correction action to read-only roles', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-NEW"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch={false}
      />,
      ME('viewer')
    );

    expect(
      screen.queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Ask an authorized reviewer to propose a correction/)
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review transaction evidence' })).toHaveAttribute(
      'href',
      '/transactions/T1#source-record'
    );
  });

  it('shows only source recovery when POS suppression is already supported by evidence', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        posCodeSuppressionConfirmed
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Next steps: recover the Product code' })
    ).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /POS status omitted the code/ })).toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Product may be missing/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Applied Product snapshot/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /POS code may be wrong/ })).not.toBeInTheDocument();
    expect(
      screen.getByText(/sync the recovered code before changing the transaction or Product table/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
  });

  it('does not offer correction or setup when supported POS evidence conflicts with incomplete lines', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        posCodeSuppressionIncomplete
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Complete transaction detail before choosing a remedy' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('row', { name: /Transaction lines are incomplete/ })
    ).toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Product may be missing/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /POS code may be wrong/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Applied Product snapshot/ })).not.toBeInTheDocument();
  });

  it('withholds Product remedies until a prior fallback checks the linked POS code', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="ERP-SKU-17"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        canProposeCorrections
        posSourceCodeUnverified
        appliedSnapshotRevision={7}
      />,
      ME('finance')
    );

    expect(
      screen.getByText(
        /latest investigation did not compare the POS code with the transaction line/
      )
    ).toBeVisible();
    expect(screen.getByRole('row', { name: /Source Product code not verified/ })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open transaction evidence' })).toHaveAttribute(
      'href',
      '/transactions/T1#source-record'
    );
    expect(
      screen.queryByRole('link', { name: 'Propose Product correction' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Open Product batch upload' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /Applied Product snapshot/ })).not.toBeInTheDocument();
  });

  it('reviews a Product that exists now instead of inviting duplicate setup', async () => {
    await renderAs(
      <CaseResolutionPaths
        exceptions={[{ exception_type: 'SKU_NOT_FOUND' } as never]}
        storeId="S1"
        businessDate="2026-12-01"
        reportedProductCode="SKU-LATE"
        transactionId="T1"
        caseId="123e4567-e89b-12d3-a456-426614174000"
        canUploadFoundationBatch
        existingProductStatus="active"
        productEffectiveDateSupport="not_recorded"
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Review the existing Product before revalidation' })
    ).toBeVisible();
    expect(
      screen.getByRole('row', { name: /Product exists in the current lookup/ })
    ).toHaveTextContent('Sale-date validity is unverified.');
    expect(screen.getByRole('link', { name: 'Review Product data' })).toHaveAttribute(
      'href',
      expect.stringContaining('code=SKU-LATE')
    );
    expect(screen.queryByText('Product may be missing')).not.toBeInTheDocument();
    expect(screen.queryByText(/Add the approved Product/)).not.toBeInTheDocument();
    expect(screen.getByText(/Do not add a duplicate Product/)).toBeVisible();
  });
});

describe('Register and cashier resolution paths', () => {
  it('does not treat the Store Day scope as the POS Store code when source detail is absent', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'STORE_NOT_FOUND' } as never]}
        reconciliation={null}
        storeId="UNKNOWN-STORE"
        businessDate="2026-12-01"
        caseId="case-store"
        canUploadFoundationBatch
      />,
      ME('finance')
    );
    expect(screen.getByRole('link', { name: 'Review Store references' })).toHaveAttribute(
      'href',
      '/foundation?tab=stores&case_id=case-store&store_id=UNKNOWN-STORE&business_date=2026-12-01&category=Store'
    );
    expect(screen.getByText(/no single code can be safely prefilled/i)).toBeVisible();
    expect(screen.getByRole('row', { name: /upload an approved ERP sync batch/i })).toBeVisible();
    expect(screen.queryByText(/approved Store reference sync/i)).not.toBeInTheDocument();
  });

  it('gives a Sales Auditor a Finance/IT handoff and separates POS mapping ownership', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'STORE_NOT_FOUND' } as never]}
        reconciliation={null}
        storeId="UNKNOWN-STORE"
        businessDate="2026-12-01"
        caseId="case-store-auditor"
        canUploadFoundationBatch={false}
      />,
      ME('analyst')
    );

    expect(
      screen.getByRole('cell', {
        name: /Ask Finance or IT to upload an approved ERP sync batch.*POS owner correct the source mapping/i,
      })
    ).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Review Store references' })).not.toBeInTheDocument();
  });

  it('prefills a Store reference search only from one complete POS source code', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'STORE_NOT_FOUND' } as never]}
        reconciliation={
          {
            has_more: false,
            records: [
              {
                transaction_id: 'TX-STORE-1',
                source_system: 'POS',
                source_store_id: 'STORE-UNKNOWN',
              },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="DEMO-CASE-SCOPE"
        businessDate="2026-12-01"
        caseId="case-store-source"
        canUploadFoundationBatch
      />,
      ME('finance')
    );

    expect(screen.getByText('STORE-UNKNOWN')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review Store references' })).toHaveAttribute(
      'href',
      '/foundation?tab=stores&case_id=case-store-source&store_id=DEMO-CASE-SCOPE&business_date=2026-12-01&category=Store&code=STORE-UNKNOWN'
    );
  });

  it('leaves the Store reference code blank when linked POS records disagree', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'STORE_NOT_FOUND' } as never]}
        reconciliation={
          {
            has_more: false,
            records: [
              { transaction_id: 'TX-1', source_system: 'POS', source_store_id: 'STORE-1' },
              { transaction_id: 'TX-2', source_system: 'POS', source_store_id: 'STORE-2' },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="DEMO-CASE-SCOPE"
        businessDate="2026-12-01"
        caseId="case-store-mixed-source"
        canUploadFoundationBatch
      />,
      ME('finance')
    );

    const referenceLink = screen.getByRole('link', { name: 'Review Store references' });
    expect(referenceLink).toHaveAttribute('href', expect.not.stringContaining('code='));
    expect(screen.getByText(/no single code can be safely prefilled/i)).toBeVisible();
    expect(screen.queryByText('DEMO-CASE-SCOPE')).not.toBeInTheDocument();
  });

  it('links each POS identifier finding to the matching Foundation reference with a safe prefill', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[
          { exception_type: 'REGISTER_NOT_FOUND' } as never,
          { exception_type: 'CASHIER_NOT_FOUND' } as never,
        ]}
        reconciliation={
          {
            has_more: false,
            records: [
              {
                transaction_id: 'TX-1',
                source_system: 'POS',
                register_id: 'R-9',
                cashier_id: 'C-9',
              },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="S1"
        businessDate="2026-12-01"
        caseId="case-1"
        canUploadFoundationBatch
      />,
      ME('finance')
    );

    expect(
      screen.getByRole('heading', { name: 'Verify the POS identifiers before resolving' })
    ).toBeVisible();
    expect(screen.getByRole('row', { name: /Register ID not found/ })).toBeVisible();
    expect(screen.getByRole('row', { name: /Cashier ID not found/ })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review Register references' })).toHaveAttribute(
      'href',
      '/foundation?tab=registers&case_id=case-1&store_id=S1&business_date=2026-12-01&category=Register&code=R-9&transaction_id=TX-1'
    );
    expect(screen.getByRole('link', { name: 'Review Cashier references' })).toHaveAttribute(
      'href',
      '/foundation?tab=registers&case_id=case-1&store_id=S1&business_date=2026-12-01&category=Cashier&code=C-9&transaction_id=TX-1'
    );
    expect(
      screen.getByText(/After an approved ERP sync, rerun transaction validation/)
    ).toBeVisible();
  });

  it('prefills the source-reported POS identifier when audit normalization left the ID unresolved', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[
          { exception_type: 'REGISTER_NOT_FOUND' } as never,
          { exception_type: 'CASHIER_NOT_FOUND' } as never,
        ]}
        reconciliation={
          {
            has_more: false,
            records: [
              {
                transaction_id: 'TX-1',
                source_system: 'POS',
                register_id: null,
                cashier_id: null,
                source_register_id: 'REG-UNKNOWN',
                source_cashier_id: 'CASHIER-UNKNOWN',
              },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="S1"
        businessDate="2026-12-01"
        caseId="case-unknown-operator"
        canUploadFoundationBatch
      />,
      ME('finance')
    );

    expect(screen.getByText('REG-UNKNOWN')).toBeVisible();
    expect(screen.getByText('CASHIER-UNKNOWN')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Review Register references' })).toHaveAttribute(
      'href',
      '/foundation?tab=registers&case_id=case-unknown-operator&store_id=S1&business_date=2026-12-01&category=Register&code=REG-UNKNOWN&transaction_id=TX-1'
    );
    expect(screen.getByRole('link', { name: 'Review Cashier references' })).toHaveAttribute(
      'href',
      '/foundation?tab=registers&case_id=case-unknown-operator&store_id=S1&business_date=2026-12-01&category=Cashier&code=CASHIER-UNKNOWN&transaction_id=TX-1'
    );
  });

  it('does not prefill an operator reference when normalized and source IDs conflict', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'CASHIER_NOT_FOUND' } as never]}
        reconciliation={
          {
            has_more: false,
            records: [
              {
                transaction_id: 'TX-1',
                source_system: 'POS',
                cashier_id: 'CASHIER-NORMALIZED',
                source_cashier_id: 'CASHIER-SOURCE',
              },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="S1"
        businessDate="2026-12-01"
        caseId="case-conflicting-operator"
        canUploadFoundationBatch
      />,
      ME('finance')
    );

    expect(screen.getByRole('link', { name: 'Review Cashier references' })).toHaveAttribute(
      'href',
      expect.not.stringContaining('code=')
    );
    expect(screen.getByText(/no single code can be safely prefilled/i)).toBeVisible();
  });

  it('does not prefill a reference from truncated or mixed POS evidence', async () => {
    await renderAs(
      <CaseOperatorResolutionPaths
        exceptions={[{ exception_type: 'CASHIER_NOT_FOUND' } as never]}
        reconciliation={
          {
            has_more: true,
            records: [
              { transaction_id: 'TX-1', source_system: 'POS', cashier_id: 'C-9' },
              { transaction_id: 'TX-2', source_system: 'POS', cashier_id: 'C-10' },
            ],
          } as unknown as ReconciliationDetail
        }
        storeId="S1"
        businessDate="2026-12-01"
        caseId="case-1"
        canUploadFoundationBatch={false}
      />,
      ME('viewer')
    );

    expect(
      screen.queryByRole('link', { name: 'Review Cashier references' })
    ).not.toBeInTheDocument();
    expect(screen.getByText(/no single code can be safely prefilled/)).toBeVisible();
    expect(screen.getByText(/Ask Finance or IT to review/)).toBeVisible();
  });
});
