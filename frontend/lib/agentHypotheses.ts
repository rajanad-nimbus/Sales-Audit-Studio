import { humanizeKey } from '@/lib/humanize';

/** Put the evidence status before the agent's proposed cause so a hypothesis cannot read as fact. */
export function hypothesisStatusLabel(verdict: unknown, cause: unknown): string {
  const normalized = String(verdict ?? '')
    .trim()
    .toLocaleLowerCase();
  const status =
    normalized === 'supported'
      ? 'Supported'
      : normalized === 'contradicted'
        ? 'Ruled out'
        : normalized === 'inconclusive'
          ? 'Unverified possibility'
          : normalized
            ? humanizeKey(normalized)
            : 'Status not recorded';
  return `${status}: ${String(cause ?? 'Cause not recorded')}`;
}
