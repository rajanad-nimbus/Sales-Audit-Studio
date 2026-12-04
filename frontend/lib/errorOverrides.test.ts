import { describe, expect, it } from 'vitest';
import { canRequestErrorOverride } from './errorOverrides';

describe('error override authority', () => {
  it.each([
    ['analyst', 'Store', true],
    ['analyst', 'HQ', true],
    ['analyst', 'Both', true],
    ['analyst', undefined, true],
    ['finance', 'Both', false],
    ['viewer', 'HQ', false],
  ] as const)('allows %s for %s: %s', (role, authority, allowed) => {
    expect(canRequestErrorOverride(role, authority)).toBe(allowed);
  });
});
