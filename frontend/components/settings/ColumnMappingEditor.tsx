'use client';

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui';

type Row = { field: string; column: string };

const parse = (value: string): Row[] => {
  try {
    const obj = JSON.parse(value) as unknown;
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      return Object.entries(obj as Record<string, unknown>).map(([field, column]) => ({
        field,
        column: typeof column === 'string' ? column : String(column ?? ''),
      }));
    }
  } catch {
    /* fall through */
  }
  return [];
};

export const DUPLICATE = 'duplicate-field';

const serialize = (rows: Row[]) =>
  JSON.stringify(Object.fromEntries(rows.map((r) => [r.field.trim(), r.column.trim()])));

/**
 * Edits a feed's column mapping as rows (Nimbus field ← source column)
 * while the caller keeps storing it as the JSON string the API expects.
 */
export function ColumnMappingEditor({
  value,
  onChange,
  invalid,
}: {
  value: string;
  onChange: (next: string) => void;
  invalid?: boolean;
}) {
  const [rows, setRows] = useState<Row[]>(() => parse(value));
  const emitted = useRef(value);

  useEffect(() => {
    if (value !== emitted.current && value !== DUPLICATE) {
      emitted.current = value;
      setRows(parse(value));
    }
  }, [value]);

  const update = (next: Row[]) => {
    setRows(next);
    const fields = next.map((r) => r.field.trim()).filter(Boolean);
    // A field mapped twice cannot be stored; hand back an unparseable value so the form blocks saving.
    const json = new Set(fields).size === fields.length ? serialize(next) : DUPLICATE;
    emitted.current = json;
    onChange(json);
  };
  const set = (i: number, patch: Partial<Row>) =>
    update(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  const seen = new Set<string>();
  const duplicates = new Set<number>();
  rows.forEach((r, i) => {
    const k = r.field.trim();
    if (k && seen.has(k)) duplicates.add(i);
    seen.add(k);
  });

  return (
    <div className={`map-editor${invalid ? ' invalid' : ''}`}>
      {rows.length === 0 ? (
        <p className="hint">
          No mapping. Source columns are read using the Nimbus field names as they are.
        </p>
      ) : (
        <table className="sv-table map-table">
          <thead>
            <tr>
              <th scope="col">Nimbus field</th>
              <th scope="col">Source column</th>
              <th scope="col">
                <span className="sr-only">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>
                  <input
                    value={r.field}
                    onChange={(e) => set(i, { field: e.target.value })}
                    placeholder="e.g. source_record_id"
                    aria-label={`Nimbus field, row ${i + 1}`}
                    aria-invalid={duplicates.has(i) || !r.field.trim()}
                  />
                  {duplicates.has(i) && <small className="map-error">Already mapped above</small>}
                </td>
                <td>
                  <input
                    value={r.column}
                    onChange={(e) => set(i, { column: e.target.value })}
                    placeholder="e.g. transaction_id"
                    aria-label={`Source column, row ${i + 1}`}
                    aria-invalid={!r.column.trim()}
                  />
                </td>
                <td>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => update(rows.filter((_, j) => j !== i))}
                    aria-label={`Remove mapping row ${i + 1}`}
                  >
                    Remove
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => update([...rows, { field: '', column: '' }])}
          disabled={rows.length >= 100}
        >
          Add column
        </Button>
      </div>
    </div>
  );
}
