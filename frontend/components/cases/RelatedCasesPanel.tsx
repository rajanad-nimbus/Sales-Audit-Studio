import Link from 'next/link';
import { Card } from '@/components/ui';
import { StatusBadge } from '@/components/CaseTable';

export interface RelatedCaseItem {
  case_id: string;
  case_number: string;
  case_type: string;
  status: string;
  shared_transaction_count: number;
  exception_types: string[];
}

export interface RelatedCasesResult {
  linked: boolean;
  items: RelatedCaseItem[];
  has_more: boolean;
  next_cursor: { case_number: string; case_id: string } | null;
}

export function RelatedCasesPanel({
  result,
  loading,
  error,
  showTenderPaymentNote,
  onRetry,
  onLoadMore,
  loadingMore,
  labelCaseType,
  labelException,
}: {
  result: RelatedCasesResult | null;
  loading: boolean;
  error: boolean;
  showTenderPaymentNote: boolean;
  onRetry: () => void;
  onLoadMore?: () => void;
  loadingMore?: boolean;
  labelCaseType: (value: string) => string;
  labelException: (value: string) => string;
}) {
  return (
    <Card className="case-section">
      <h2>Related cases</h2>
      {loading && <p role="status">Checking shared transaction records…</p>}
      {error && (
        <div role="alert">
          <p>Related cases could not be checked. Lineage may be incomplete.</p>
          <button type="button" className="btn btn-sm" onClick={onRetry}>
            Retry related cases
          </button>
        </div>
      )}
      {!loading && !error && result?.linked === false && (
        <p className="hint">Transaction lineage is unavailable.</p>
      )}
      {!loading && !error && result?.linked && result.items.length === 0 && (
        <p className="hint">No other cases share these transactions.</p>
      )}
      {!loading && !error && result?.linked && result.items.length > 0 && (
        <>
          {showTenderPaymentNote && (
            <p className="hint">
              Adding verified tender detail does not prove a processor capture; the payment match
              remains a separate review.
            </p>
          )}
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Case</th>
                  <th>Finding</th>
                  <th>Status</th>
                  <th>Shared transactions</th>
                </tr>
              </thead>
              <tbody>
                {result.items.map((item) => (
                  <tr key={item.case_id}>
                    <td>
                      <Link href={`/cases/${encodeURIComponent(item.case_id)}`}>
                        {item.case_number}
                      </Link>
                    </td>
                    <td>
                      {labelCaseType(item.case_type)}
                      {item.exception_types.length > 0 && (
                        <small className="act-sub">
                          {item.exception_types.map(labelException).join(' · ')}
                        </small>
                      )}
                    </td>
                    <td>
                      <StatusBadge s={item.status} />
                    </td>
                    <td>{item.shared_transaction_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {result.has_more && (
            <div className="case-actions">
              <span className="hint">Showing {result.items.length} related cases.</span>
              {result.next_cursor && onLoadMore && (
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  disabled={loadingMore}
                  onClick={onLoadMore}
                >
                  {loadingMore ? 'Loading…' : 'Load more related cases'}
                </button>
              )}
            </div>
          )}
        </>
      )}
    </Card>
  );
}
