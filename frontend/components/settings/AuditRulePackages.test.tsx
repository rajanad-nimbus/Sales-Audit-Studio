import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { AuditRulePackages } from '@/components/settings/AuditRulePackages';
import { calls, ME, renderAs } from '@/test/utils';

it('offers an approved rule snapshot and does not offer an import action', async () => {
  await renderAs(<AuditRulePackages />, ME('finance'), {
    'GET /api/audit-rules/package': {
      format: 'zetsa.audit-rules',
      version: 1,
      ontology_release: 9,
      rules: [],
    },
  });

  await userEvent.click(screen.getByRole('button', { name: 'Download approved rule snapshot' }));
  expect(calls('get', '/api/audit-rules/package')).toHaveLength(1);
  expect(screen.queryByRole('button', { name: /Import|Preview package/ })).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/package import/i)).not.toBeInTheDocument();
});
