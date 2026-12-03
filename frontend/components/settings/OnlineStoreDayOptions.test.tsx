import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { OnlineStoreDayOptions } from '@/components/settings/OnlineStoreDayOptions';
import { ME, calls, renderAs } from '@/test/utils';

const bundle = {
  format: 'zetsa.system-options',
  version: 1,
  options: { create_store_day_prior: 1 },
};

describe('Online Store Day settings', () => {
  it('previews and applies a two-day lead with a reason', async () => {
    const onApplied = vi.fn().mockResolvedValue(undefined);
    await renderAs(<OnlineStoreDayOptions onApplied={onApplied} />, ME('it'), {
      'GET /api/system-options/package': bundle,
      'POST /api/system-options/package/preview': ({
        data,
      }: {
        data: { package: typeof bundle };
      }) => ({
        valid: true,
        changed: true,
        preview_token: 'a'.repeat(64),
        current: bundle.options,
        proposed: data.package.options,
        changes: [
          {
            key: 'create_store_day_prior',
            label: 'Online Store Day creation lead (days)',
            current: 1,
            proposed: 2,
          },
        ],
      }),
      'POST /api/system-options/package/apply': { status: 'applied' },
    });

    expect(
      screen.getByText(/the system creates ahead for stores marked Online/)
    ).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText('Online Store lead time'), '2');
    await userEvent.click(screen.getByRole('button', { name: 'Review change' }));
    expect(await screen.findByText('Online Store Day creation lead (days)')).toBeInTheDocument();
    await userEvent.type(
      screen.getByLabelText('Reason for change'),
      'Online orders require advance setup'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Apply setting' }));

    await waitFor(() => expect(calls('post', '/api/system-options/package/apply')).toHaveLength(1));
    expect(calls('post', '/api/system-options/package/apply')[0][1]).toMatchObject({
      package: { options: { create_store_day_prior: 2 } },
      reason: 'Online orders require advance setup',
    });
    expect(onApplied).toHaveBeenCalledOnce();
  });
});
