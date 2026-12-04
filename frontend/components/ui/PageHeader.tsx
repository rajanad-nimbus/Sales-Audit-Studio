interface PageHeaderProps {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  actionsId?: string;
}

export function PageHeader({ title, subtitle, actions, actionsId }: PageHeaderProps) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="page-sub">{subtitle}</p>}
      </div>
      {actions && (
        <div id={actionsId} className="action-buttons">
          {actions}
        </div>
      )}
    </div>
  );
}
