'use client';

import { api } from '@/lib/api';
import { downloadBlob } from '@/lib/csv';
import { useToast } from '@/components/Feedback';
import { Alert, Button } from '@/components/ui';
import { useState } from 'react';

type RulePackage = { format: 'zetsa.audit-rules'; version: number; rules: Record<string, unknown>[] };

export function AuditRulePackages() {
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);

  const downloadPackage = async () => {
    setError(null);
    try {
      const { data } = await api.get<RulePackage>('/api/audit-rules/package');
      downloadBlob(
        `approved-audit-rules-${new Date().toISOString().slice(0, 10)}.json`,
        new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' })
      );
      toast('Approved audit rule snapshot downloaded.', 'success');
    } catch (cause) {
      const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail;
      setError(typeof detail === 'string' ? detail : 'Could not download the approved rule snapshot.');
    }
  };

  return (
    <div className="stack stack-sm mt-md">
      <p className="hint">
        Downloading creates a read-only snapshot of the approved release. Rule changes and release
        promotion must be completed in Ontology Studio.
      </p>
      {error && <Alert tone="error">{error}</Alert>}
      <div className="cluster">
        <Button size="sm" variant="secondary" onClick={() => void downloadPackage()}>
          Download approved rule snapshot
        </Button>
      </div>
    </div>
  );
}
