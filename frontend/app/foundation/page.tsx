import { Suspense } from 'react';
import { FoundationData } from '@/components/FoundationData';

export default function FoundationPage() {
  return (
    <Suspense fallback={<main className="page-container" aria-busy="true" />}>
      <FoundationData />
    </Suspense>
  );
}
