'use client';

import Link from 'next/link';
import { Alert, Button, Card } from '@/components/ui';

export interface SequenceGapSummary {
  active_gaps: number;
  dismissed_gaps: number;
  total_gaps: number;
  observed_registers: number;
  observed_numbers: number;
  checked_registers: number;
  uncheckable_registers: number;
}

interface Props {
  storeId: string;
  businessDate: string;
  summary: SequenceGapSummary | null;
  loading: boolean;
  failed: boolean;
  onRefresh: () => void;
  onReviewRecords: () => void;
}

export function CaseSequenceGapStatus({
  storeId,
  businessDate,
  summary,
  loading,
  failed,
  onRefresh,
  onReviewRecords,
}: Props) {
  const storeDayHref = `/store-days/${encodeURIComponent(storeId)}/${businessDate}?tab=missing`;
  let message: string | null = null;
  let tone: 'info' | 'success' | 'warning' = 'info';

  if (loading) {
    message = 'Checking the current register sequence…';
  } else if (failed || !summary) {
    tone = 'warning';
    message =
      'Current sequence status is unavailable. Keep the case open until the Store Day gaps are reviewed.';
  } else if (summary.active_gaps > 0) {
    tone = 'warning';
    const noun = summary.active_gaps === 1 ? 'gap remains' : 'gaps remain';
    message = `${summary.active_gaps} transaction-number ${noun}. Resolve them or have Finance review a waiver before validating this case.`;
  } else if (summary.dismissed_gaps > 0) {
    tone = 'warning';
    message = `${summary.dismissed_gaps} gap${summary.dismissed_gaps === 1 ? '' : 's'} ${summary.dismissed_gaps === 1 ? 'was' : 'were'} marked as non-transactions. Finance must review a waiver before this case can close.`;
  } else if (summary.observed_registers === 0) {
    tone = 'warning';
    message =
      'No numbered POS or register records are available, so the original gap cannot be rechecked. Review Store Day source data before validating this case.';
  } else if (summary.uncheckable_registers > 0) {
    tone = 'warning';
    message = `No gaps were found in observed sequences, but ${summary.uncheckable_registers} register${summary.uncheckable_registers === 1 ? ' has' : 's have'} fewer than two numbered records. Verify feed completeness before validating this case.`;
  } else {
    tone = 'success';
    message =
      'No transaction-number gaps remain in the observed Store Day sequences. Review the late POS transaction in Records & evidence, then revalidate; the case stays open until that review is recorded.';
  }

  return (
    <Card title="Current register sequence" className="case-sequence-status">
      <Alert tone={tone}>{message}</Alert>
      <div className="toolbar">
        <Link href={storeDayHref}>View Store Day gaps</Link>
        {!loading && !failed && summary?.active_gaps === 0 && summary.dismissed_gaps === 0 && (
          <button type="button" className="link-button" onClick={onReviewRecords}>
            Review case records
          </button>
        )}
        <Button size="sm" variant="secondary" disabled={loading} onClick={onRefresh}>
          {loading ? 'Checking…' : 'Refresh sequence status'}
        </Button>
      </div>
    </Card>
  );
}
