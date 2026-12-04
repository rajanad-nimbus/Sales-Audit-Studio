/** Total names the system builds from Totals setup carry this prefix; screens show the bare name. */
const CONFIGURED_PREFIX = 'Configured: ';

export function displayTotalName(name: string): string {
  return name.startsWith(CONFIGURED_PREFIX) ? name.slice(CONFIGURED_PREFIX.length) : name;
}

/** What the API sends beside a total's stored name: its ReSA code, readable short form, label and description. */
export interface TotalNaming {
  code?: string | null;
  short_code?: string | null;
  label?: string | null;
  display_description?: string | null;
}

/** The name screens lead with: the readable label, or the bare code when the API sent none. */
export function totalLabel(name: string, naming: TotalNaming = {}): string {
  return naming.label || displayTotalName(name);
}

/** The readable short form that identifies a total, e.g. CASH_OVER_SHORT; the bare code when none was sent. */
export function totalCodes(name: string, naming: TotalNaming = {}): string {
  return (
    naming.short_code ||
    naming.code ||
    (name.startsWith(CONFIGURED_PREFIX) ? displayTotalName(name) : '')
  );
}

/**
 * The line under a total's label: its full description when that says more than the label, then its codes,
 * e.g. "Over/Short for Cash tender (CASH_OVER_SHORT)".
 */
export function totalReference(name: string, naming: TotalNaming = {}): string {
  const label = totalLabel(name, naming);
  const codes = totalCodes(name, naming);
  const description =
    naming.display_description && naming.display_description.toLowerCase() !== label.toLowerCase()
      ? naming.display_description
      : null;
  if (description && codes) return `${description} (${codes})`;
  return description ?? (codes && codes !== label ? codes : '');
}

/** A business date (YYYY-MM-DD) shown as MM/DD/YYYY. Anything else is returned as given. */
export function formatMdy(value: string | null | undefined): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? '');
  return match ? `${match[2]}/${match[3]}/${match[1]}` : (value ?? '');
}
