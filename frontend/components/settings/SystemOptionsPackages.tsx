'use client';

import { useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { downloadBlob } from '@/lib/csv';
import { useToast } from '@/components/Feedback';
import { useMe } from '@/components/MeProvider';
import { Alert, Button, DataTable, Field } from '@/components/ui';

interface Options {
  export_unit_of_work: 'Transaction' | 'Store Day';
  store_days_worked_in_order: boolean;
  max_backdated_transaction_days: number | null;
  duplicate_missing_transaction_checks: boolean;
  automatic_audit_after_import: boolean;
  automatic_store_day_close: boolean;
  card_security_level: 'Restricted Access' | 'Block';
  card_number_mask: string;
  fuel_items_included: boolean;
  fuel_department: string | null;
  inventory_reservation_for_layaway: boolean;
  inventory_reservation_from_sim: boolean;
  transaction_number_appended_with_workstation_id: boolean;
  partner_id_unique_across_types?: boolean;
  default_chain?: string | null;
  balancing_level?: 'Store' | 'Register' | 'Cashier';
  sastdycr_commit_interval?: number;
}
interface Package {
  format: 'zetsa.system-options';
  version: 1;
  options: Options;
}
interface Change {
  key: string;
  label: string;
  current: string | number | boolean | null;
  proposed: string | number | boolean | null;
}
interface Preview {
  valid: boolean;
  preview_token: string;
  changed: boolean;
  current: Options;
  proposed: Options;
  changes: Change[];
  errors?: Array<{ message: string }>;
}

function errorMessage(cause: unknown, fallback: string) {
  const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

function display(value: Change['current']) {
  if (value === null) return 'Unlimited';
  if (typeof value === 'boolean') return value ? 'Enabled' : 'Disabled';
  return String(value);
}

export function SystemOptionsPackages({ onApplied }: { onApplied: () => Promise<void> }) {
  const { me } = useMe();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<{ fileName: string; bundle: Package } | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [balancingLevel, setBalancingLevel] = useState<Options['balancing_level']>('Store');
  const [savedBalancingLevel, setSavedBalancingLevel] =
    useState<Options['balancing_level']>('Store');
  const [commitInterval, setCommitInterval] = useState(1);
  const [savedCommitInterval, setSavedCommitInterval] = useState(1);
  const canPromote = me?.role === 'it' || me?.role === 'admin';

  useEffect(() => {
    let mounted = true;
    api
      .get<Package>('/api/system-options/package')
      .then(({ data }) => {
        if (mounted) {
          setBalancingLevel(data.options.balancing_level ?? 'Store');
          setSavedBalancingLevel(data.options.balancing_level ?? 'Store');
          setCommitInterval(data.options.sastdycr_commit_interval ?? 1);
          setSavedCommitInterval(data.options.sastdycr_commit_interval ?? 1);
        }
      })
      .catch((cause) => {
        if (mounted) setError(errorMessage(cause, 'Could not load the system balancing level.'));
      });
    return () => {
      mounted = false;
    };
  }, []);

  const previewBalancingLevel = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data: existing } = await api.get<Package>('/api/system-options/package');
      const bundle: Package = {
        ...existing,
        options: { ...existing.options, balancing_level: balancingLevel },
      };
      const { data } = await api.post<Preview>('/api/system-options/package/preview', {
        package: bundle,
      });
      setSelected({ fileName: 'System balancing level', bundle });
      setPreview(data);
      setReason('');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not preview the system balancing level.'));
    } finally {
      setBusy(false);
    }
  };

  const downloadPackage = async () => {
    setError(null);
    try {
      const { data } = await api.get<Package>('/api/system-options/package');
      downloadBlob(
        `system-options-${new Date().toISOString().slice(0, 10)}.json`,
        new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' })
      );
      toast('System options package downloaded.', 'success');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not download the system options package.'));
    }
  };

  const previewCommitInterval = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data: existing } = await api.get<Package>('/api/system-options/package');
      const bundle: Package = {
        ...existing,
        options: { ...existing.options, sastdycr_commit_interval: commitInterval },
      };
      const { data } = await api.post<Preview>('/api/system-options/package/preview', {
        package: bundle,
      });
      setSelected({ fileName: 'Expected Store Day commit interval', bundle });
      setPreview(data);
      setReason('');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not preview the expected Store Day commit interval.'));
    } finally {
      setBusy(false);
    }
  };

  const previewPackage = async (file?: File) => {
    if (!file) return;
    setBusy(true);
    setError(null);
    setSelected(null);
    setPreview(null);
    try {
      if (file.size > 100_000)
        throw new Error('System options packages must be smaller than 100 KB.');
      const bundle = JSON.parse(await file.text()) as Package;
      const { data } = await api.post<Preview>('/api/system-options/package/preview', {
        package: bundle,
      });
      setSelected({ fileName: file.name, bundle });
      setPreview(data);
      setReason('');
    } catch (cause) {
      setError(
        cause instanceof SyntaxError
          ? 'The selected system options package is not valid JSON.'
          : cause instanceof Error && !('response' in cause)
            ? cause.message
            : errorMessage(cause, 'Could not preview the system options package.')
      );
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };

  const applyPackage = async () => {
    if (
      !selected ||
      !preview?.valid ||
      !preview.changed ||
      !canPromote ||
      reason.trim().length < 10
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await api.post('/api/system-options/package/apply', {
        package: selected.bundle,
        preview_token: preview.preview_token,
        reason,
      });
      const appliedLevel = preview.proposed.balancing_level ?? savedBalancingLevel;
      setBalancingLevel(appliedLevel);
      setSavedBalancingLevel(appliedLevel);
      const appliedCommitInterval = preview.proposed.sastdycr_commit_interval ?? savedCommitInterval;
      setCommitInterval(appliedCommitInterval);
      setSavedCommitInterval(appliedCommitInterval);
      setSelected(null);
      setPreview(null);
      setReason('');
      await onApplied();
      toast('System options package applied.', 'success');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not apply the package. Preview it again and retry.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack stack-sm">
      <p className="hint">
        Promote operational defaults, the primary transaction chain, import timing, payment-card
        handling, customer-order inventory routing, and partner identity controls as one reviewed
        package. Applying changes affects future processing; it does not rewrite prior audit
        findings or stored records.
      </p>
      {error && <Alert tone="error">{error}</Alert>}
      <div className="cluster">
        <Field
          label="System balancing level"
          hint="Totals defined at Balancing level use this Store, Register, or Cashier dimension."
        >
          <select
            aria-label="System balancing level"
            value={balancingLevel}
            disabled={!canPromote || busy}
            onChange={(event) =>
              setBalancingLevel(event.target.value as Options['balancing_level'])
            }
          >
            <option>Store</option>
            <option>Register</option>
            <option>Cashier</option>
          </select>
        </Field>
        <Button
          size="sm"
          variant="secondary"
          disabled={!canPromote || busy || balancingLevel === savedBalancingLevel}
          onClick={() => void previewBalancingLevel()}
        >
          Review balancing level
        </Button>
      </div>
      <p className="hint">
        Store balancing requires the configured OVRSHT_S total.{' '}
        {balancingLevel === 'Store'
          ? 'Store balancing uses that required total.'
          : `${balancingLevel} balancing also requires an active, system-required OVRSHT_B total. Check Total Definitions before promotion; preview will block this change if OVRSHT_B is missing or inactive.`}
      </p>
      <div className="cluster">
        <Field
          label="Expected Store Day commit interval"
          hint="Sets how many complete Store Days are committed together. The default is one."
        >
          <input
            aria-label="Expected Store Day commit interval"
            type="number"
            min={1}
            max={100_000}
            step={1}
            value={commitInterval}
            disabled={!canPromote || busy}
            onChange={(event) => setCommitInterval(Number(event.target.value))}
          />
        </Field>
        <Button
          size="sm"
          variant="secondary"
          disabled={
            !canPromote || busy || !Number.isInteger(commitInterval) || commitInterval < 1 ||
            commitInterval > 100_000 || commitInterval === savedCommitInterval
          }
          onClick={() => void previewCommitInterval()}
        >
          Review commit interval
        </Button>
      </div>
      <div className="cluster">
        <Button
          size="sm"
          variant="secondary"
          disabled={!canPromote}
          onClick={() => void downloadPackage()}
        >
          Download system options package
        </Button>
        <input
          ref={input}
          type="file"
          accept=".json,application/json"
          hidden
          onChange={(event) => void previewPackage(event.target.files?.[0])}
        />
        <Button
          size="sm"
          variant="secondary"
          disabled={busy || !canPromote}
          onClick={() => input.current?.click()}
        >
          {busy ? 'Preparing…' : 'Preview package import'}
        </Button>
        {!canPromote && (
          <span className="page-sub">IT or Admin role is required to promote options.</span>
        )}
      </div>
      {selected && preview && (
        <div className="stack stack-sm">
          {preview.errors?.map((item) => (
            <Alert key={item.message} tone="error">
              {item.message}
            </Alert>
          ))}
          <p>
            <b>Preview: {selected.fileName}</b> · {preview.changes.length} setting
            {preview.changes.length === 1 ? '' : 's'} changed
          </p>
          <DataTable
            rows={preview.changes}
            rowKey={(row) => row.key}
            emptyTitle="System options already match this package"
            columns={[
              { key: 'setting', header: 'Setting', primary: true, render: (row) => row.label },
              { key: 'current', header: 'Current', render: (row) => display(row.current) },
              { key: 'proposed', header: 'Proposed', render: (row) => display(row.proposed) },
            ]}
          />
          <Field
            label="Reason for promotion"
            hint="At least 10 characters; recorded with the before and after values in the audit trail."
          >
            <textarea
              aria-label="Reason for promotion"
              value={reason}
              maxLength={2000}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
          <div className="cluster">
            <Button
              size="sm"
              variant="primary"
              disabled={
                !preview.valid ||
                !preview.changed ||
                busy ||
                !canPromote ||
                reason.trim().length < 10
              }
              onClick={() => void applyPackage()}
            >
              {busy ? 'Applying…' : 'Apply system options'}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() => {
                setSelected(null);
                setPreview(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
