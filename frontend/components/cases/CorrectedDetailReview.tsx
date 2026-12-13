'use client';

import { useState } from 'react';
import { useToast } from '@/components/Feedback';
import { Button, Card, Field } from '@/components/ui';
import { api } from '@/lib/api';

const supported = new Set([
  'SKU_NOT_FOUND',
  'TAX_MISMATCH',
  'DISC_REASON_REQ',
  'TENDER_MISSING',
  'TENDER_NOT_FOUND',
  'TENDER_REF_REQ',
  'TENDER_OVER_LIMIT',
  'TRAN_OUT_BAL',
  'REGISTER_NOT_FOUND',
  'CASHIER_NOT_FOUND',
  'STORE_NOT_FOUND',
]);

export function canReviewCorrectedDetail(
  role: string | undefined,
  status: string,
  amountNeedsReview: boolean,
  truncated: boolean,
  exceptions: { exception_type: string; status?: string; override_requested_by?: string | null }[]
) {
  return (
    role === 'finance' &&
    ['Open', 'In Review', 'Pending Validation'].includes(status) &&
    !amountNeedsReview &&
    !truncated &&
    exceptions.length > 0 &&
    supported.has(exceptions[0].exception_type) &&
    exceptions.every(
      (item) =>
        item.exception_type === exceptions[0].exception_type &&
        item.status === 'Open' &&
        !item.override_requested_by
    )
  );
}

export function CorrectedDetailReview({
  caseId,
  lineageReady,
  onReviewed,
}: {
  caseId: string;
  lineageReady: boolean;
  onReviewed: () => Promise<void>;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const toast = useToast();
  return (
    <Card title="Recheck linked transactions">
      {!lineageReady ? (
        <p role="status">
          Recheck is unavailable until complete linked transaction records are loaded. Context-only
          records cannot support case closure.
        </p>
      ) : (
        <>
          <p>
            Finance rechecks every linked transaction and confirms current Store Day totals before
            closing.
          </p>
          <Field label="Finance review rationale">
            <textarea rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
          </Field>
          <Button
            variant="primary"
            disabled={busy || reason.trim().length < 10}
            onClick={async () => {
              setBusy(true);
              try {
                await api.post(`/api/cases/${caseId}/review-corrected-detail`, {
                  rationale: reason.trim(),
                });
                setReason('');
                toast('Corrected details reviewed; case closed.', 'success');
                await onReviewed();
              } catch (error) {
                const detail = (error as { response?: { data?: { detail?: string } } }).response
                  ?.data?.detail;
                setNeedsRefresh(
                  detail === 'Follow-up parent lineage changed; refresh the follow-up'
                );
                toast(detail ?? 'Unable to review corrected details.', 'error');
              } finally {
                setBusy(false);
              }
            }}
          >
            Recheck and close case
          </Button>
          {needsRefresh && (
            <Button
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.post(`/api/cases/${caseId}/refresh-follow-up-lineage`);
                  setNeedsRefresh(false);
                  toast('Transaction links refreshed. Review the updated case amounts.', 'success');
                  await onReviewed();
                } catch (error) {
                  toast(
                    (error as { response?: { data?: { detail?: string } } }).response?.data
                      ?.detail ?? 'Unable to refresh transaction links.',
                    'error'
                  );
                } finally {
                  setBusy(false);
                }
              }}
            >
              Refresh transaction links
            </Button>
          )}
        </>
      )}
    </Card>
  );
}
