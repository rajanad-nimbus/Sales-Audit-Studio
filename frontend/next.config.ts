import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // The three summary screens became tabs of one page. Old links keep working, query string included.
  async redirects() {
    return [
      { source: '/item-summary', destination: '/summaries?tab=item', permanent: true },
      { source: '/tender-summary', destination: '/summaries?tab=tender', permanent: true },
      { source: '/misc-totals', destination: '/totals?tab=misc', permanent: true },
      { source: '/total-history', destination: '/totals?tab=trail', permanent: true },
      { source: '/activity', destination: '/audit?tab=agents', permanent: true },
      { source: '/diagnostics/activity', destination: '/audit?tab=summary', permanent: true },
      { source: '/diagnostics/integrity', destination: '/audit?tab=integrity', permanent: true },
      {
        source: '/diagnostics/feeds',
        destination: '/diagnostics/health?tab=feeds',
        permanent: true,
      },
      { source: '/register-summary', destination: '/summaries?tab=cashier', permanent: true },
      { source: '/tasks', destination: '/user-guide', permanent: true },
      { source: '/user-guide/screens', destination: '/user-guide/topics', permanent: true },
      {
        source: '/user-guide/screens/:slug',
        destination: '/user-guide/topics/:slug',
        permanent: true,
      },
      { source: '/user-guide/scenarios', destination: '/user-guide/topics', permanent: true },
      { source: '/user-guide/definitions', destination: '/user-guide/glossary', permanent: true },
      { source: '/settings/agents', destination: '/agents', permanent: true },
    ];
  },
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001',
  },
};

export default nextConfig;
