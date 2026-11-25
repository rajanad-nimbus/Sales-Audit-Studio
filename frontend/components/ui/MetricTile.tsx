interface MetricTileProps {
  label: string;
  value: React.ReactNode;
  detail?: React.ReactNode;
  onClick?: () => void;
}

export function MetricTile({ label, value, detail, onClick }: MetricTileProps) {
  if (onClick) {
    return (
      <button className="cc-kpi clickable ds-tile-btn" onClick={onClick}>
        <span>{label}</span>
        <b>{value}</b>
        {detail && <small className="cc-kpi-detail">{detail}</small>}
      </button>
    );
  }
  return (
    <div className="cc-kpi">
      <span>{label}</span>
      <b>{value}</b>
      {detail && <small className="cc-kpi-detail">{detail}</small>}
    </div>
  );
}

/** Responsive row of tiles. */
export function MetricGrid({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <div className={['cc-kpis', className].filter(Boolean).join(' ')}>{children}</div>;
}
