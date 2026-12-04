'use client';

import { useState } from 'react';
import { useToast } from '@/components/Feedback';
import { Alert, Button, Card, Field } from '@/components/ui';
import { api } from '@/lib/api';

export function ShopifyRevisionReview({
  caseId,
  onReviewed,
  cancellationNeedsRefund = false,
}: {
  caseId: string;
  onReviewed: () => Promise<void>;
  cancellationNeedsRefund?: boolean;
}) {
  const [rationale, setRationale] = useState('');
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  return (
    <Card title="Review corrected Shopify order">
      <p>
        After the approved correction, re-total the closed Store Day, run source reconciliation, and
        reconcile the Processor settlement to the bank. Any unresolved discrepancy keeps this case
        open; it does not reopen or block Store Day close.
      </p>
      {cancellationNeedsRefund ? (
        <Alert tone="warning">
          This revision records a Shopify cancellation. Cancellation does not prove that money
          moved; Finance must verify a full Shopify refund, matching Processor refunds, and matched
          bank settlement evidence. This check never creates or submits a refund.
        </Alert>
      ) : null}
      <Field label="Finance review rationale">
        <textarea
          rows={3}
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />
      </Field>
      <Button
        variant="primary"
        disabled={busy || rationale.trim().length < 10}
        onClick={async () => {
          setBusy(true);
          try {
            await api.post(`/api/cases/${caseId}/review-shopify-revisions`, {
              rationale: rationale.trim(),
            });
            setRationale('');
            toast(
              'Shopify revision verified against current audit and settlement evidence.',
              'success'
            );
            await onReviewed();
          } catch (error) {
            const detail = (error as { response?: { data?: { detail?: string } } }).response?.data
              ?.detail;
            toast(detail ?? 'Unable to verify the Shopify revision.', 'error');
          } finally {
            setBusy(false);
          }
        }}
      >
        {cancellationNeedsRefund
          ? 'Verify refund lifecycle and close case'
          : 'Recheck and close case'}
      </Button>
    </Card>
  );
}
