'use client';

import Link from 'next/link';
import type { EvidenceItem } from '@/lib/api';

type EvidenceSourceDetail = NonNullable<EvidenceItem['source_details']>[number];

export default function EvidenceSourceDetails({ details }: { details: EvidenceSourceDetail[] }) {
  if (!details.length) return null;

  return (
    <section aria-label="Decision details">
      {details.map((detail) => (
        <article key={detail.source_record_id} className="stack stack-xs">
          <p>
            <strong>{detail.decision_type || 'Manual reconciliation'}</strong>
            {detail.decision && ` · ${detail.decision}`}
            {detail.actor && ` · reviewed by ${detail.actor}`}
          </p>
          {detail.decided_at && <p>Decision time: {detail.decided_at}</p>}
          {detail.payment_reference && <p>Order reference: {detail.payment_reference}</p>}
          {detail.rationale && <p>Rationale: {detail.rationale}</p>}
          {detail.transaction_id && (
            <Link href={`/transactions/${encodeURIComponent(detail.transaction_id)}#source-record`}>
              Open linked transaction
            </Link>
          )}
        </article>
      ))}
    </section>
  );
}
