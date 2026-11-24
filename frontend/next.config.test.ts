import { describe, expect, it } from 'vitest';
import nextConfig from './next.config';

describe('legacy Agents route', () => {
  it('redirects the retired settings URL to the current Agents screen', async () => {
    const redirects = await nextConfig.redirects?.();

    expect(redirects).toContainEqual({
      source: '/settings/agents',
      destination: '/agents',
      permanent: true,
    });
  });
});
