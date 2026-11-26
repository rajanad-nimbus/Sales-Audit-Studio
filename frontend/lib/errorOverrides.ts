export type ErrorOverrideAuthority = 'Store' | 'HQ' | 'Both';

export function canRequestErrorOverride(
  role: string | undefined,
  authority: ErrorOverrideAuthority | null | undefined
): boolean {
  const effectiveAuthority = authority ?? 'HQ';
  if (effectiveAuthority === 'Store') return role === 'analyst';
  if (effectiveAuthority === 'HQ') return role === 'analyst';
  return role === 'analyst';
}
