'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { useToast } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import { Alert, Button, DataTable, Field } from '@/components/ui';

type Bundle = {
  format: 'zetsa.system-options';
  version: 1;
  options: Record<string, unknown> & { create_store_day_prior: 1 | 2 };
};
type Preview = {
  valid: boolean;
  changed: boolean;
  preview_token: string;
  current: Bundle['options'];
  proposed: Bundle['options'];
  changes: Array<{ key: string; label: string; current: unknown; proposed: unknown }>;
  errors?: Array<{ message: string }>;
};

export function OnlineStoreDayOptions({ onApplied }: { onApplied: () => Promise<void> }) {
  const { me } = useMe();
  const toast = useToast();
  const canEdit = ['it', 'admin'].includes(me?.role ?? '');
  const [days, setDays] = useState<1 | 2>(1);
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .get<Bundle>('/api/system-options/package')
      .then(({ data }) => {
        if (active) setDays(data.options.create_store_day_prior ?? 1);
      })
      .catch(() => {
        if (active) setError('Could not load the Online Store day setting.');
      });
    return () => {
      active = false;
    };
  }, []);

  const review = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data: current } = await api.get<Bundle>('/api/system-options/package');
      const next = { ...current, options: { ...current.options, create_store_day_prior: days } };
      const { data } = await api.post<Preview>('/api/system-options/package/preview', {
        package: next,
      });
      setBundle(next);
      setPreview(data);
      setReason('');
    } catch {
      setError('Could not preview the Online Store day setting.');
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!bundle || !preview?.valid || !preview.changed || reason.trim().length < 10) return;
    setBusy(true);
    setError(null);
    try {
      await api.post('/api/system-options/package/apply', {
        package: bundle,
        preview_token: preview.preview_token,
        reason,
      });
      setPreview(null);
      setBundle(null);
      await onApplied();
      toast('Online Store day setting applied.', 'success');
    } catch {
      setError('Could not apply the setting. Review it again and retry.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack stack-sm">
      <p className="hint">
        Choose how many expected business dates the system creates ahead for stores marked Online.
        Physical stores receive the next business date only. Store Day opening proceeds
        independently of later reconciliation differences.
      </p>
      {error && <Alert tone="error">{error}</Alert>}
      <div className="cluster">
        <Field label="Online Store lead time">
          <select
            aria-label="Online Store lead time"
            value={days}
            disabled={!canEdit || busy}
            onChange={(event) => setDays(Number(event.target.value) as 1 | 2)}
          >
            <option value={1}>1 day ahead</option>
            <option value={2}>2 days ahead</option>
          </select>
        </Field>
        <Button
          size="sm"
          variant="secondary"
          disabled={!canEdit || busy}
          onClick={() => void review()}
        >
          Review change
        </Button>
        {!canEdit && <span className="page-sub">IT or Admin role is required.</span>}
      </div>
      {preview && (
        <div className="stack stack-sm">
          {preview.errors?.map((item) => (
            <Alert key={item.message} tone="error">
              {item.message}
            </Alert>
          ))}
          <DataTable
            rows={preview.changes}
            rowKey={(row) => row.key}
            emptyTitle="No setting changes"
            columns={[
              { key: 'setting', header: 'Setting', primary: true, render: (row) => row.label },
              { key: 'current', header: 'Current', render: (row) => String(row.current) },
              { key: 'proposed', header: 'Proposed', render: (row) => String(row.proposed) },
            ]}
          />
          <Field
            label="Reason for change"
            hint="At least 10 characters; recorded in the audit trail."
          >
            <textarea
              aria-label="Reason for change"
              value={reason}
              maxLength={2000}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
          <Button
            size="sm"
            variant="primary"
            disabled={!preview.valid || !preview.changed || busy || reason.trim().length < 10}
            onClick={() => void apply()}
          >
            Apply setting
          </Button>
        </div>
      )}
    </div>
  );
}
