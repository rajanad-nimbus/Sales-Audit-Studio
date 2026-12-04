/** Small, dependency-free charts for the agent screens. Navy is the brand colour; red marks failures. */

export const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);

/** One bar per period, split into completed and failed. Each bar is labelled for screen readers. */
export function RunBars({
  data,
  label,
}: {
  data: { key: string; ok: number; failed: number }[];
  label: string;
}) {
  const max = Math.max(1, ...data.map((d) => d.ok + d.failed));
  if (!data.length) return <p className="hint">No runs in this period.</p>;
  return (
    <div className="ag-bars" role="img" aria-label={label}>
      {data.map((d) => (
        <div
          key={d.key}
          className="ag-bar"
          title={`${d.key}: ${d.ok} completed, ${d.failed} failed`}
        >
          <span className="ag-bar-stack" style={{ height: `${((d.ok + d.failed) / max) * 100}%` }}>
            {d.failed > 0 && <i className="fail" style={{ flexGrow: d.failed }} />}
            <i className="ok" style={{ flexGrow: d.ok }} />
          </span>
          <small>{d.key.slice(5)}</small>
        </div>
      ))}
    </div>
  );
}

/** A horizontal meter for a 0–1 rate, with the figure beside it. */
export function RateMeter({ value, warn = 0.6 }: { value: number | null; warn?: number }) {
  if (value == null) return <span className="hint">No decisions</span>;
  return (
    <span className="ag-meter" aria-label={`${pct(value)}`}>
      <span className="ag-meter-track">
        <i className={value < warn ? 'low' : ''} style={{ width: `${Math.round(value * 100)}%` }} />
      </span>
      <b>{pct(value)}</b>
    </span>
  );
}
