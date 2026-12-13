import type { Screen } from '@/components/MeProvider';

export interface NavItem {
  label: string;
  href: string;
  icon: string;
  /** Show the count of items waiting for a decision. */
  badge?: boolean;
}
export interface NavSection {
  title: string;
  items: NavItem[];
}

/** The order the groups appear in. The server decides which group each screen is in. */
export const GROUP_ORDER = [
  'Workspace',
  'Store Day Audit',
  'Cash & Banking',
  'Investigate & Correct',
  'Agents',
  'Reports',
  'Data & Integrations',
  'Diagnostics',
];
// Configuration is not in the menu: it opens from the account menu, and its screens still carry
// this group so the Configuration page can list them.
const CONFIGURATION = 'Configuration';

const ICONS: Record<string, string> = {
  '/': 'home',
  '/user-guide': 'tasks',
  '/actions': 'actions',
  '/cases': 'cases',
  '/store-days': 'storeDays',
  '/totals': 'sum',
  '/transactions': 'transactions',
  '/summaries': 'items',
  '/register-events': 'registerEvents',
  '/cash-office': 'cash',
  '/ach': 'bank',
  '/audit-errors': 'auditErrors',
  '/corrections': 'corrections',
  '/audit': 'audit',
  '/agents': 'agent',
  '/foundation': 'foundation',
  '/imports': 'imports',
  '/exports': 'exports',
  '/preferences': 'settings',
};
export const iconFor = (path: string) =>
  path.startsWith('/reports/')
    ? 'reports'
    : path.startsWith('/diagnostics/')
      ? 'diagnostics'
      : (ICONS[path] ?? 'controls');

export const MENU_ONLY: string[] | null = null;

/**
 * The menu for a role, built from the screens the server says it may open (GET /api/me). The
 * server owns each screen's label, group and order, so the menu cannot disagree with who may open
 * what. Configuration screens are left out of the menu. `only`, when given, narrows it to those paths.
 */
export function navSections(screens: Screen[], only: string[] | null = null): NavSection[] {
  const allowed = screens.filter(
    (s) => s.allowed && s.path !== '/user-guide' && (!only || only.includes(s.path))
  );
  const item = (s: Screen): NavItem => ({
    label: s.label,
    href: s.path,
    icon: iconFor(s.path),
    badge: s.path === '/actions',
  });
  // A group the server adds that is not listed above still shows, before Configuration.
  const extra = [...new Set(allowed.map((s) => s.group))].filter(
    (g) => g !== CONFIGURATION && !GROUP_ORDER.includes(g)
  );
  const sections = [...GROUP_ORDER, ...extra]
    .map((title) => ({
      title,
      items: allowed.filter((s) => s.group === title).map(item),
    }))
    .filter((section) => section.items.length > 0);
  return sections;
}
