/** Section intro inside a tabbed page: one line of context and the section's actions, without a second h1. */
export function SummaryIntro({
  subtitle,
  actions,
}: {
  subtitle?: string;
  actions?: React.ReactNode;
}) {
  if (!subtitle && !actions) return null;
  return (
    <div
      className="page-header"
      style={{ alignItems: 'center', justifyContent: subtitle ? 'space-between' : 'flex-end' }}
    >
      {subtitle && (
        <p className="page-sub" style={{ margin: 0 }}>
          {subtitle}
        </p>
      )}
      {actions && <div className="action-buttons">{actions}</div>}
    </div>
  );
}
