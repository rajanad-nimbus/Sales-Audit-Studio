'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { apiError } from '@/lib/storeDays';
import { useMe } from '@/components/MeProvider';
import { useToast } from '@/components/Feedback';
import { StoreSelect } from '@/components/StoreSelect';
import { Alert, Badge, Button, Card, DataTable, Field, PageHeader } from '@/components/ui';

type Bank = { bank_id: string; name: string; active: boolean; store_count: number };
type BankStore = {
  bank_id: string;
  store_id: string;
  account_type: 'Checking' | 'Savings';
  consolidating: boolean;
  account_reference: string;
  partner_country: string;
  partner_currency: string;
};
type Draft = Omit<BankStore, 'bank_id'>;

const EMPTY: Draft = {
  store_id: '',
  account_type: 'Checking',
  consolidating: false,
  account_reference: '',
  partner_country: 'US',
  partner_currency: 'USD',
};
const API = '/api/foundation/bank-stores';

/** Foundation Data > Bank Store: which accounts each store banks with, and the one its ACH transfer lands in. */
export function BankStores() {
  const { me } = useMe();
  const toast = useToast();
  const canEdit = me?.role === 'it' || me?.role === 'admin';
  const [banks, setBanks] = useState<Bank[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [stores, setStores] = useState<BankStore[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [newBank, setNewBank] = useState<{ bank_id: string; name: string } | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);

  const loadBanks = useCallback(async () => {
    try {
      const { data } = await api.get<Bank[]>(API);
      setBanks(data);
      setSelected((current) => current ?? data[0]?.bank_id ?? null);
    } catch (cause) {
      setError(apiError(cause, 'Could not load banks.'));
    }
  }, []);
  const loadStores = useCallback(async (bankId: string) => {
    try {
      const { data } = await api.get<BankStore[]>(`${API}/${encodeURIComponent(bankId)}/stores`);
      setStores(data);
    } catch (cause) {
      setError(apiError(cause, 'Could not load this bank’s stores.'));
    }
  }, []);

  useEffect(() => {
    void loadBanks();
  }, [loadBanks]);
  useEffect(() => {
    if (selected) void loadStores(selected);
    else setStores([]);
  }, [selected, loadStores]);

  const bank = banks?.find((item) => item.bank_id === selected) ?? null;
  const base = bank ? `${API}/${encodeURIComponent(bank.bank_id)}` : '';

  const addBank = async () => {
    if (!newBank) return;
    setSaving(true);
    setError(null);
    try {
      await api.put(`${API}/${encodeURIComponent(newBank.bank_id.trim())}`, {
        name: newBank.name,
        active: true,
      });
      setSelected(newBank.bank_id.trim());
      setNewBank(null);
      await loadBanks();
      toast('Bank added.', 'success');
    } catch (cause) {
      setError(apiError(cause, 'Could not add this bank.'));
    } finally {
      setSaving(false);
    }
  };

  const save = async (another: boolean) => {
    if (!draft || !bank) return;
    setSaving(true);
    setError(null);
    try {
      if (editing) {
        const { store_id, ...change } = draft;
        await api.put(`${base}/stores/${encodeURIComponent(store_id)}`, change);
      } else {
        await api.post(`${base}/stores`, draft);
      }
      toast(editing ? 'Store account updated.' : 'Store added to the bank.', 'success');
      setDraft(
        another && !editing
          ? {
              ...EMPTY,
              partner_country: draft.partner_country,
              partner_currency: draft.partner_currency,
            }
          : null
      );
      await Promise.all([loadStores(bank.bank_id), loadBanks()]);
    } catch (cause) {
      setError(apiError(cause, 'Could not save this store account.'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (row: BankStore) => {
    if (!bank) return;
    if (!window.confirm(`Remove store ${row.store_id} from ${bank.name}?`)) return;
    setError(null);
    try {
      await api.delete(`${base}/stores/${encodeURIComponent(row.store_id)}`);
      toast(`Store ${row.store_id} removed.`, 'success');
      await Promise.all([loadStores(bank.bank_id), loadBanks()]);
    } catch (cause) {
      setError(apiError(cause, 'Could not remove this store.'));
    }
  };

  const set =
    (field: keyof Draft) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setDraft((current) =>
        current
          ? {
              ...current,
              [field]:
                e.target instanceof HTMLInputElement && e.target.type === 'checkbox'
                  ? e.target.checked
                  : e.target.value,
            }
          : current
      );
  const valid = Boolean(
    draft &&
    draft.store_id &&
    draft.account_reference.trim() &&
    /^[A-Za-z]{2}$/.test(draft.partner_country) &&
    /^[A-Za-z]{3}$/.test(draft.partner_currency)
  );

  return (
    <div className="page-container">
      <PageHeader title="Bank stores" />
      <p className="hint">
        Each store&apos;s accounts at each bank. A store&apos;s consolidating account is where its
        ACH transfer lands. Account and routing numbers stay in the deployment secret manager; only
        the name that points to them is kept here.{' '}
        <Link href="/foundation">Back to Foundation data</Link>
      </p>
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      <Card title="Banks">
        <DataTable
          rows={banks ?? []}
          rowKey={(row) => row.bank_id}
          onRowClick={(row) => {
            setSelected(row.bank_id);
            setDraft(null);
          }}
          emptyTitle={banks === null ? 'Loading banks…' : 'No banks yet.'}
          columns={[
            { key: 'bank_id', header: 'Bank ID', primary: true, render: (row) => row.bank_id },
            { key: 'name', header: 'Name', render: (row) => row.name },
            { key: 'stores', header: 'Stores', render: (row) => row.store_count },
            {
              key: 'state',
              header: 'Status',
              render: (row) => (
                <span className="cluster">
                  <Badge size="sm" variant={row.active ? 'success' : 'secondary'}>
                    {row.active ? 'Active' : 'Switched off'}
                  </Badge>
                  {row.bank_id === selected && (
                    <Badge size="sm" variant="info">
                      Selected
                    </Badge>
                  )}
                </span>
              ),
            },
          ]}
        />
        {canEdit && !newBank && (
          <div className="mt-sm">
            <Button size="sm" onClick={() => setNewBank({ bank_id: '', name: '' })}>
              Add bank
            </Button>
          </div>
        )}
        {newBank && (
          <div className="form-row mt-sm">
            <Field label="Bank ID">
              <input
                value={newBank.bank_id}
                maxLength={50}
                onChange={(e) => setNewBank({ ...newBank, bank_id: e.target.value })}
              />
            </Field>
            <Field label="Bank name">
              <input
                value={newBank.name}
                maxLength={100}
                onChange={(e) => setNewBank({ ...newBank, name: e.target.value })}
              />
            </Field>
            <Button
              size="sm"
              variant="primary"
              disabled={saving || !newBank.bank_id.trim() || !newBank.name.trim()}
              onClick={() => void addBank()}
            >
              Save bank
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setNewBank(null)}>
              Cancel
            </Button>
          </div>
        )}
      </Card>
      {bank && (
        <Card title={`Stores at ${bank.name}`}>
          <DataTable
            rows={stores}
            rowKey={(row) => row.store_id}
            emptyTitle="No stores at this bank yet."
            columns={[
              { key: 'store', header: 'Store', primary: true, render: (row) => row.store_id },
              { key: 'type', header: 'Account type', render: (row) => row.account_type },
              { key: 'ref', header: 'Account reference', render: (row) => row.account_reference },
              {
                key: 'consolidating',
                header: 'Consolidating',
                render: (row) =>
                  row.consolidating ? (
                    <Badge size="sm" variant="success">
                      Consolidating
                    </Badge>
                  ) : (
                    '—'
                  ),
              },
              {
                key: 'partner',
                header: 'Country / currency',
                render: (row) => `${row.partner_country} / ${row.partner_currency}`,
              },
              ...(canEdit
                ? [
                    {
                      key: 'actions',
                      header: 'Actions',
                      render: (row: BankStore) => (
                        <span className="cluster">
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => {
                              setEditing(true);
                              setDraft({ ...row });
                            }}
                          >
                            Edit
                          </Button>
                          <Button size="sm" variant="secondary" onClick={() => void remove(row)}>
                            Delete
                          </Button>
                        </span>
                      ),
                    },
                  ]
                : []),
            ]}
          />
          {canEdit && !draft && bank.active && (
            <div className="mt-sm">
              <Button
                size="sm"
                variant="primary"
                onClick={() => {
                  setEditing(false);
                  setDraft(EMPTY);
                }}
              >
                Add store
              </Button>
            </div>
          )}
          {draft && (
            <div className="stack-sm mt-sm">
              <h3>{editing ? `Edit store ${draft.store_id}` : 'Add store'}</h3>
              <div className="form-row">
                {editing ? (
                  <Field label="Store">
                    <input value={draft.store_id} disabled readOnly />
                  </Field>
                ) : (
                  <StoreSelect
                    value={draft.store_id}
                    onChange={(value) => setDraft({ ...draft, store_id: value })}
                  />
                )}
                <Field label="Account type">
                  <select value={draft.account_type} onChange={set('account_type')}>
                    <option>Checking</option>
                    <option>Savings</option>
                  </select>
                </Field>
                <Field
                  label="Account reference"
                  hint="The secret-manager name of the account, not its number."
                >
                  <input
                    value={draft.account_reference}
                    maxLength={100}
                    onChange={set('account_reference')}
                  />
                </Field>
              </div>
              <div className="form-row">
                <Field label="Country">
                  <input
                    value={draft.partner_country}
                    maxLength={2}
                    onChange={set('partner_country')}
                  />
                </Field>
                <Field label="Currency">
                  <input
                    value={draft.partner_currency}
                    maxLength={3}
                    onChange={set('partner_currency')}
                  />
                </Field>
                <label className="checkbox-field">
                  <input
                    type="checkbox"
                    checked={draft.consolidating}
                    onChange={set('consolidating')}
                  />
                  Consolidating account (where this store&apos;s ACH transfer lands)
                </label>
              </div>
              <div className="cluster">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!valid || saving}
                  onClick={() => void save(false)}
                >
                  {saving ? 'Saving…' : editing ? 'Save' : 'Add'}
                </Button>
                {!editing && (
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!valid || saving}
                    onClick={() => void save(true)}
                  >
                    Add and add another
                  </Button>
                )}
                <Button size="sm" variant="secondary" onClick={() => setDraft(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
          {!canEdit && <p className="hint">IT Admin can add and change bank stores.</p>}
        </Card>
      )}
    </div>
  );
}
