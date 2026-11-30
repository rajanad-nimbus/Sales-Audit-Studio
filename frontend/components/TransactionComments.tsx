'use client';

import { actorLabel } from '@/lib/activityUtil';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/preferences';
import { apiError } from '@/lib/storeDays';
import { useMe } from '@/components/MeProvider';
import { Button, Card } from '@/components/ui';

type Comment = { id: string; text: string; actor: string; created_at: string };
type Page = { items: Comment[]; has_more: boolean };

export default function TransactionComments({
  transactionId,
  refreshToken = 0,
}: {
  transactionId: string;
  refreshToken?: number;
}) {
  const { me } = useMe();
  const [items, setItems] = useState<Comment[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const requestId = useRef(0);
  const currentTransactionId = useRef(transactionId);
  currentTransactionId.current = transactionId;
  const path = `/api/transactions/${encodeURIComponent(transactionId)}/comments`;
  const load = useCallback(
    async (offset: number) => {
      const currentRequest = ++requestId.current;
      setLoading(true);
      const commentsRequest = api.get<Page>(path, { params: { offset } });
      const commentsResult = await commentsRequest.then(
        (value) => ({ status: 'fulfilled' as const, value }),
        (reason) => ({ status: 'rejected' as const, reason })
      );

      if (currentRequest !== requestId.current) return;

      if (commentsResult.status === 'fulfilled') {
        const { data } = commentsResult.value;
        setItems((previous) => (offset ? [...previous, ...data.items] : data.items));
        setHasMore(data.has_more);
        setError('');
      } else {
        setError(apiError(commentsResult.reason, 'Could not load transaction comments.'));
      }
      setLoading(false);
    },
    [path]
  );
  useEffect(() => {
    setItems([]);
    setError('');
    setHasMore(false);
    setText('');
    void load(0);
    return () => {
      requestId.current += 1;
    };
  }, [load, refreshToken]);
  const canWrite = me && ['admin', 'finance', 'analyst'].includes(me.role);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      await api.post(path, { text });
      if (currentTransactionId.current !== transactionId) return;
      setText('');
      await load(0);
    } catch (e) {
      if (currentTransactionId.current === transactionId) {
        setError(apiError(e, 'Could not add the comment.'));
      }
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card className="case-section tx-comments">
      <h2>Comments</h2>
      <p className="hint">Comments are permanent audit records.</p>
      {error && <p role="alert">{error}</p>}
      <section className="tx-comment-list" aria-label="Comments">
        {loading && <p role="status">Loading comments…</p>}
        {!loading && !items.length && !error && <p className="hint">No comments yet.</p>}
        {items.map((item) => (
          <article key={item.id}>
            <p style={{ whiteSpace: 'pre-wrap' }}>{item.text}</p>
            <p className="hint">
              {actorLabel(item.actor)} · {formatDateTime(item.created_at)}
            </p>
          </article>
        ))}
        {hasMore && (
          <Button
            size="sm"
            type="button"
            disabled={loading}
            onClick={() => void load(items.length)}
          >
            Load more
          </Button>
        )}
        {canWrite && (
          <form onSubmit={submit}>
            <label htmlFor="transaction-comment">Add a comment</label>
            <textarea
              id="transaction-comment"
              value={text}
              maxLength={2000}
              onChange={(e) => setText(e.target.value)}
            />
            <Button size="sm" variant="primary" type="submit" disabled={busy || !text.trim()}>
              {busy ? 'Saving…' : 'Add comment'}
            </Button>
          </form>
        )}
      </section>
    </Card>
  );
}
