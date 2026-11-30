'use client';

import { actorLabel } from '@/lib/activityUtil';
import { humanizeCodesInText, humanizeKey } from '@/lib/humanize';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/preferences';
import { apiError } from '@/lib/storeDays';
import { downloadBlob } from '@/lib/csv';
import { CaseLink } from '@/components/MeProvider';
import { Alert, Badge, Button, Card, StructuredValue } from '@/components/ui';

interface EventRow {
  id: string;
  seq: number | null;
  event_type: string;
  actor: string;
  object_type: string;
  object_id: string;
  case_id: string | null;
  description: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  created_at: string;
}
interface Result {
  items: EventRow[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  export_revisions?: ExportRevision[];
  export_revisions_truncated?: boolean;
  export_revisions_page?: number;
  export_revisions_page_size?: number;
}
interface ExportRevision {
  id: string;
  batch_id: string;
  destination: string;
  dataset: string;
  object_version: string;
  item_status: string;
  batch_status: string;
  created_at: string;
  sent_at: string | null;
  acknowledged_at: string | null;
  delivered_at: string | null;
  retries: number;
  response_code: number | null;
}

export default function TransactionAuditTrail({ transactionId }: { transactionId: string }) {
  const [result, setResult] = useState<Result | null>(null);
  const [resultFor, setResultFor] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [exportPage, setExportPage] = useState(1);
  const [error, setError] = useState('');
  const [canRetryLoad, setCanRetryLoad] = useState(false);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const requestId = useRef(0);
  const path = `/api/transactions/${encodeURIComponent(transactionId)}/audit-trail`;
  const load = useCallback(
    async (nextPage: number, nextExportPage: number) => {
      const currentRequest = ++requestId.current;
      setLoading(true);
      setCanRetryLoad(false);
      try {
        const { data } = await api.get<Result>(path, {
          params: {
            page: nextPage,
            page_size: 25,
            export_page: nextExportPage,
            export_page_size: 50,
          },
        });
        if (currentRequest !== requestId.current) return;
        setResult(data);
        setResultFor(transactionId);
        setPage(nextPage);
        setExportPage(nextExportPage);
        setError('');
      } catch (e) {
        if (currentRequest === requestId.current) {
          setCanRetryLoad(true);
          setError(apiError(e, 'Could not load this transaction’s audit trail.'));
        }
      } finally {
        if (currentRequest === requestId.current) setLoading(false);
      }
    },
    [path, transactionId]
  );
  useEffect(() => {
    setResult(null);
    setPage(1);
    setExportPage(1);
    setError('');
    void load(1, 1);
    return () => {
      requestId.current += 1;
    };
  }, [load]);
  const visibleResult = resultFor === transactionId ? result : null;
  const waitingForCurrentTransaction = loading || (!visibleResult && !error);
  const exportTrail = async () => {
    setExporting(true);
    setError('');
    setCanRetryLoad(false);
    try {
      const { data } = await api.get<Blob>(path, {
        params: { format: 'csv' },
        responseType: 'blob',
      });
      downloadBlob(`transaction-${transactionId}-audit-trail.csv`, data);
    } catch (e) {
      const statusCode = (e as { response?: { status?: number } })?.response?.status;
      setError(
        statusCode === 413
          ? 'This transaction audit trail exceeds the 100,000-event export limit.'
          : apiError(e, 'Could not export this transaction’s audit trail.')
      );
    } finally {
      setExporting(false);
    }
  };

  return (
    <Card className="case-section">
      <h2>Audit trail</h2>
      {!!visibleResult?.total && (
        <div className="toolbar">
          <Button variant="secondary" disabled={exporting} onClick={() => void exportTrail()}>
            {exporting ? 'Preparing CSV…' : 'Export CSV'}
          </Button>
        </div>
      )}
      {error && (
        <Alert
          tone="error"
          action={
            canRetryLoad ? (
              <Button size="sm" onClick={() => void load(page, exportPage)}>
                Retry
              </Button>
            ) : undefined
          }
        >
          {error}
        </Alert>
      )}
      {waitingForCurrentTransaction && <p role="status">Loading audit events…</p>}
      {!waitingForCurrentTransaction &&
        visibleResult?.items.length === 0 &&
        !visibleResult.export_revisions?.length && (
          <p className="cc-empty">No actions or changes are recorded for this transaction yet.</p>
        )}
      {visibleResult && visibleResult.items.length > 0 && (
        <>
          <ol className="case-timeline">
            {visibleResult.items.map((event) => (
              <li key={event.id}>
                <time>{formatDateTime(event.created_at)}</time>
                <div>
                  <b>{humanizeKey(event.event_type)}</b>
                  <p>{humanizeCodesInText(event.description)}</p>
                  <small>
                    {actorLabel(event.actor)}
                    {event.seq ? ` · audit sequence ${event.seq}` : ''}
                    {event.case_id ? (
                      <>
                        {' · '}
                        <CaseLink id={event.case_id}>Open case</CaseLink>
                      </>
                    ) : null}
                  </small>
                  {(event.before || event.after) && (
                    <section aria-label="Recorded change" className="stack stack-sm">
                      <StructuredValue
                        value={{ before: event.before ?? null, after: event.after ?? null }}
                      />
                    </section>
                  )}
                </div>
              </li>
            ))}
          </ol>
          {visibleResult.pages > 1 && (
            <div className="toolbar">
              <span className="hint">
                Page {page} of {visibleResult.pages} · {visibleResult.total} events
              </span>
              <Button
                disabled={loading || page <= 1}
                onClick={() => void load(page - 1, exportPage)}
              >
                Previous
              </Button>
              <Button
                disabled={loading || page >= visibleResult.pages}
                onClick={() => void load(page + 1, exportPage)}
              >
                Next
              </Button>
            </div>
          )}
        </>
      )}
      {visibleResult?.export_revisions && visibleResult.export_revisions.length > 0 && (
        <section className="tx-sub" aria-label="Export revisions">
          <h3 className="tx-group-h">Export revisions</h3>
          <p className="hint">
            Delivery history for this transaction, its item lines, and approved corrections.
          </p>
          {!!visibleResult.export_revisions?.length && (
            <div className="toolbar" aria-label="Delivery history pages">
              <span className="hint">Delivery history page {exportPage}</span>
              <Button
                disabled={loading || exportPage <= 1}
                onClick={() => void load(page, exportPage - 1)}
              >
                Previous deliveries
              </Button>
              <Button
                disabled={loading || !visibleResult.export_revisions_truncated}
                onClick={() => void load(page, exportPage + 1)}
              >
                Older deliveries
              </Button>
            </div>
          )}
          <ul className="tx-rel-list">
            {visibleResult.export_revisions.map((revision) => (
              <li key={revision.id}>
                <div className="tx-rel-row">
                  <b>{revision.destination}</b>
                  <Badge
                    size="sm"
                    variant={
                      revision.item_status === 'Delivered' ||
                      revision.batch_status === 'Acknowledged'
                        ? 'success'
                        : revision.batch_status === 'Failed'
                          ? 'error'
                          : 'warning'
                    }
                  >
                    {revision.item_status} · {revision.batch_status}
                  </Badge>
                </div>
                <small>
                  {humanizeKey(revision.dataset)} · revision {revision.object_version} ·{' '}
                  {formatDateTime(
                    revision.delivered_at ||
                      revision.acknowledged_at ||
                      revision.sent_at ||
                      revision.created_at
                  )}
                  {revision.retries ? ` · ${revision.retries} retry attempt(s)` : ''}
                  {revision.response_code ? ` · response ${revision.response_code}` : ''}
                </small>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Card>
  );
}
