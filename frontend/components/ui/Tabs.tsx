interface TabItem {
  id: string;
  label: string;
  count?: number | string;
}

interface TabsProps {
  items: TabItem[];
  value: string;
  onChange: (id: string) => void;
}

/** Underline tabs for switching sections of one page. */
export function Tabs({ items, value, onChange }: TabsProps) {
  return (
    <div className="cc-tabs" role="tablist">
      {items.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={t.id === value}
          aria-label={
            t.count !== undefined ? `${t.label}, ${t.count.toLocaleString()} items` : t.label
          }
          className={t.id === value ? 'on' : ''}
          onClick={() => onChange(t.id)}
        >
          {t.label}
          {t.count !== undefined && (
            <span className={t.count === 0 ? 'zero' : undefined}> {t.count.toLocaleString()}</span>
          )}
        </button>
      ))}
    </div>
  );
}
