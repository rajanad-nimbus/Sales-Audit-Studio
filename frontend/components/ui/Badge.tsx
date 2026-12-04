import { statusLabel } from '@/lib/humanize';

export type BadgeVariant = 'primary' | 'secondary' | 'success' | 'warning' | 'error' | 'info';

interface BadgeProps {
  children: React.ReactNode;
  variant?: BadgeVariant;
  size?: 'sm' | 'md';
  /** Tooltip, e.g. the raw code behind a readable label. */
  title?: string;
}

export function Badge({ children, variant = 'primary', size = 'md', title }: BadgeProps) {
  return (
    <span className={`badge badge-${variant} badge-${size}`} title={title}>
      {typeof children === 'string' ? statusLabel(children) : children}
    </span>
  );
}
