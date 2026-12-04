'use client';

import { LocationDraft, VOUCHER_LOCATIONS, VoucherLocation } from '@/lib/vouchers';

const ROLE_HINT: Record<VoucherLocation, string> = {
  Store: 'Where it is issued. Blank uses the store’s foundation jurisdiction.',
  Issuer: 'Optional. The party issuing the voucher.',
  Recipient: 'Optional. The party receiving the voucher.',
};

/** Jurisdiction sub-form: one compact row per party, always visible, with column headings stated once. */
export function VoucherJurisdictions({
  value,
  onChange,
  disabled = false,
}: {
  value: LocationDraft;
  onChange: (value: LocationDraft) => void;
  disabled?: boolean;
}) {
  const change = (level: VoucherLocation, patch: Partial<LocationDraft[VoucherLocation]>) =>
    onChange({ ...value, [level]: { ...value[level], ...patch } });
  const grid: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: 'minmax(90px, 140px) 90px minmax(140px, 1fr)',
    gap: '8px 12px',
    alignItems: 'center',
  };
  const head: React.CSSProperties = {
    fontSize: 'var(--text-xs)',
    color: 'var(--fg-tertiary)',
    textTransform: 'uppercase',
    letterSpacing: '.04em',
  };
  return (
    <fieldset
      style={{
        border: '1px solid var(--border)',
        borderRadius: 8,
        background: 'var(--bg-secondary)',
        padding: 'var(--space-md)',
        margin: 0,
        minWidth: 0,
      }}
    >
      <legend style={{ padding: '0 6px', fontWeight: 600 }}>
        Jurisdictions <span style={{ ...head, textTransform: 'none', fontWeight: 400 }}>(optional)</span>
      </legend>
      <div style={grid}>
        <span style={head}>Party</span>
        <span style={head}>Country</span>
        <span style={head}>State / province</span>
        {VOUCHER_LOCATIONS.map((level) => (
          <div key={level} role="group" aria-label={`${level} jurisdiction`} style={{ display: 'contents' }}>
            <span title={ROLE_HINT[level]} style={{ fontWeight: 500 }}>
              {level}
            </span>
            <input
              aria-label={`${level} country`}
              placeholder="US"
              value={value[level].country}
              maxLength={2}
              disabled={disabled}
              onChange={(event) => change(level, { country: event.target.value.toUpperCase() })}
            />
            <input
              aria-label={`${level} state / province`}
              placeholder="CA"
              value={value[level].state}
              maxLength={100}
              disabled={disabled}
              onChange={(event) => change(level, { state: event.target.value.toUpperCase() })}
            />
          </div>
        ))}
      </div>
      <p className="hint" style={{ marginBottom: 0 }}>
        Use two-letter country codes. State or province must match the routing policy. Store defaults to the issuing store’s jurisdiction.
      </p>
    </fieldset>
  );
}
