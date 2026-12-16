import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { BankStores } from '@/components/BankStores';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';

vi.mock('@/lib/useStores', () => ({ useStores: () => ['S1', 'S2'] }));

const BANKS = [
  { bank_id: 'B1', name: 'Main Bank', active: true, store_count: 1 },
  { bank_id: 'B2', name: 'Second Bank', active: true, store_count: 0 },
];
const S1 = {
  bank_id: 'B1',
  store_id: 'S1',
  account_type: 'Checking',
  consolidating: true,
  account_reference: 'VAULT/S1',
  partner_country: 'US',
  partner_currency: 'USD',
};
const routes = (extra = {}) => ({
  'GET /api/foundation/bank-stores': BANKS,
  'GET /api/foundation/bank-stores/B1/stores': [S1],
  'GET /api/foundation/bank-stores/B2/stores': [],
  ...extra,
});

describe('Bank stores', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('lists the banks and the stores of the selected bank', async () => {
    await renderAs(<BankStores />, ME('it', 'ops'), routes());

    expect(await screen.findByText('Stores at Main Bank')).toBeInTheDocument();
    const row = await screen.findByRole('row', { name: /S1/ });
    expect(within(row).getByText('VAULT/S1')).toBeInTheDocument();
    expect(within(row).getByText('Consolidating')).toBeInTheDocument();

    await userEvent.click(screen.getByText('Second Bank'));
    expect(await screen.findByText('Stores at Second Bank')).toBeInTheDocument();
    expect(await screen.findByText('No stores at this bank yet.')).toBeInTheDocument();
  });

  it('adds a store and can keep the form open for another', async () => {
    await renderAs(
      <BankStores />,
      ME('it', 'ops'),
      routes({ 'POST /api/foundation/bank-stores/B1/stores': { ...S1, store_id: 'S2' } })
    );
    await screen.findByText('Stores at Main Bank');

    await userEvent.click(screen.getByRole('button', { name: 'Add store' }));
    const add = screen.getByRole('button', { name: 'Add and add another' });
    expect(add).toBeDisabled();
    await userEvent.click(screen.getByRole('combobox', { name: /Store/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'S2' }));
    await userEvent.type(screen.getByLabelText(/Account reference/), 'VAULT/S2');
    await userEvent.click(add);

    await waitFor(() =>
      expect(calls('post', '/api/foundation/bank-stores/B1/stores')).toHaveLength(1)
    );
    expect(calls('post', '/api/foundation/bank-stores/B1/stores')[0][1]).toMatchObject({
      store_id: 'S2',
      account_type: 'Checking',
      account_reference: 'VAULT/S2',
      consolidating: false,
    });
    // the form stays open and empty for the next store
    expect(await screen.findByRole('button', { name: 'Add and add another' })).toBeDisabled();
  });

  it('shows the server’s reason when a second consolidating account is refused', async () => {
    await renderAs(
      <BankStores />,
      ME('it', 'ops'),
      routes({
        'PUT /api/foundation/bank-stores/B1/stores/S1': apiFailure(
          'Store S1 already has a consolidating account at B2. Clear that one first.',
          409
        ),
      })
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText(/already has a consolidating account/)).toBeInTheDocument();
  });

  it('removes a store only after confirmation', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    await renderAs(
      <BankStores />,
      ME('it', 'ops'),
      routes({ 'DELETE /api/foundation/bank-stores/B1/stores/S1': {} })
    );
    const remove = await screen.findByRole('button', { name: 'Delete' });

    await userEvent.click(remove);
    expect(calls('delete', '/api/foundation/bank-stores/B1/stores/S1')).toHaveLength(0);
    await userEvent.click(remove);

    await waitFor(() =>
      expect(calls('delete', '/api/foundation/bank-stores/B1/stores/S1')).toHaveLength(1)
    );
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it('adds a bank', async () => {
    await renderAs(
      <BankStores />,
      ME('it', 'ops'),
      routes({ 'PUT /api/foundation/bank-stores/B3': { bank_id: 'B3', name: 'Third' } })
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Add bank' }));
    await userEvent.type(screen.getByLabelText('Bank ID'), 'B3');
    await userEvent.type(screen.getByLabelText('Bank name'), 'Third');
    await userEvent.click(screen.getByRole('button', { name: 'Save bank' }));

    await waitFor(() =>
      expect(calls('put', '/api/foundation/bank-stores/B3')[0][1]).toEqual({
        name: 'Third',
        active: true,
      })
    );
  });

  it('is read-only for Finance', async () => {
    await renderAs(<BankStores />, ME('finance', 'fin'), routes());
    await screen.findByText('Stores at Main Bank');

    for (const name of ['Add bank', 'Add store', 'Edit', 'Delete']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.getByText(/IT Admin can add and change bank stores/)).toBeInTheDocument();
  });
});
