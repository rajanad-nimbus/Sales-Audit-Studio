'use client';

import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { useToast } from '@/components/Feedback';
import { StoreSelect } from '@/components/StoreSelect';
import { Button, Card, DataTable, Field, Modal } from '@/components/ui';

/** A store whose POS does not send Day Close, and the cutoff that ends its store day instead. */
export interface PosCutoff {
  store_id: string;
  cutoff_time: string;
  cutoff_day: 'same' | 'next';
  cutoff_timezone: string;
  updated_by: string | null;
  updated_at: string | null;
}

const DAYS = { same: 'On the business date', next: 'The day after the business date' } as const;
const apiError = (e: unknown, fallback: string) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? fallback;
export const describeCutoff = (
  c: Pick<PosCutoff, 'cutoff_time' | 'cutoff_day' | 'cutoff_timezone'>
) => `${c.cutoff_time}, ${DAYS[c.cutoff_day].toLowerCase()} (${c.cutoff_timezone})`;

/**
 * Most POS systems send a Day Close marker, and each store day waits for it. An administrator lists here the
 * stores whose POS cannot, with the cutoff that ends their store day. Each store day stays independent.
 */
export function PosCutoffCard({ canManage }: { canManage: boolean }) {
  const toast = useToast();
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [rows, setRows] = useState<PosCutoff[]>([]);
  const [store, setStore] = useState('');
  const [time, setTime] = useState('06:00');
  const [day, setDay] = useState<PosCutoff['cutoff_day']>('next');
  const [timezone, setTimezone] = useState(localZone);
  const [busy, setBusy] = useState<string | null>(null);
  /** The form is open: 'new' to add a store, or the store being edited. */
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get<PosCutoff[]>('/api/ingest/pos-cutoffs');
      setRows(data);
    } catch (error) {
      toast(apiError(error, 'Could not load the POS cutoffs.'), 'error');
    }
  }, [toast]);
  useEffect(() => {
    void load();
  }, [load]);

  const add = () => {
    setStore('');
    setTime('06:00');
    setDay('next');
    setTimezone(localZone);
    setEditing('new');
  };
  const close = useCallback(() => setEditing(null), []);
  const edit = (row: PosCutoff) => {
    setEditing(row.store_id);
    setStore(row.store_id);
    setTime(row.cutoff_time);
    setDay(row.cutoff_day);
    setTimezone(row.cutoff_timezone);
  };
  const save = async () => {
    setBusy('save');
    try {
      await api.put(`/api/ingest/pos-cutoffs/${encodeURIComponent(store)}`, {
        cutoff_time: time,
        cutoff_day: day,
        cutoff_timezone: timezone.trim(),
      });
      toast(`Store ${store} now ends its store day at its POS cutoff.`, 'success');
      setEditing(null);
      await load();
    } catch (error) {
      toast(apiError(error, 'Could not save the POS cutoff.'), 'error');
    } finally {
      setBusy(null);
    }
  };
  const remove = async (row: PosCutoff) => {
    setBusy(row.store_id);
    try {
      await api.delete(`/api/ingest/pos-cutoffs/${encodeURIComponent(row.store_id)}`);
      toast(`Store ${row.store_id} now waits for POS Day Close.`, 'success');
      await load();
    } catch (error) {
      toast(apiError(error, 'Could not remove the POS cutoff.'), 'error');
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card title="Stores whose POS does not send Day Close">
      <p className="hint">
        A store day ends when the store&apos;s POS sends Day Close. Add a store here only if its POS
        cannot send Day Close: its store day then ends at the cutoff instead. Data missing at the
        cutoff is raised as a case. Each store day is handled on its own.
        {!canManage && ' Only an administrator can change this list.'}
      </p>
      {canManage && (
        <div className="cluster">
          <Button variant="primary" onClick={add}>
            Add store
          </Button>
        </div>
      )}
      <DataTable
        rows={rows}
        rowKey={(row) => row.store_id}
        emptyTitle="Every store's POS sends Day Close."
        columns={[
          { key: 'store', header: 'Store', primary: true, render: (row) => row.store_id },
          {
            key: 'cutoff',
            header: 'Store day ends at',
            render: (row) => describeCutoff(row),
            csvValue: (row) => describeCutoff(row),
          },
          {
            key: 'updated',
            header: 'Set by',
            render: (row) => row.updated_by ?? '—',
          },
          ...(canManage
            ? [
                {
                  key: 'actions',
                  header: '',
                  stopRowClick: true,
                  render: (row: PosCutoff) => (
                    <span className="cluster">
                      <Button size="sm" variant="ghost" onClick={() => edit(row)}>
                        Edit
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={busy === row.store_id}
                        aria-label={`Remove the POS cutoff for store ${row.store_id}`}
                        onClick={() => remove(row)}
                      >
                        Remove
                      </Button>
                    </span>
                  ),
                },
              ]
            : []),
        ]}
      />
      {editing !== null && (
        <Modal
          title={
            editing === 'new'
              ? 'Add a store without POS Day Close'
              : `POS cutoff for store ${editing}`
          }
          onClose={close}
          footer={
            <>
              <Button onClick={close}>Cancel</Button>
              <Button
                variant="primary"
                disabled={!store || !time || !timezone.trim() || busy === 'save'}
                onClick={save}
              >
                {busy === 'save' ? 'Saving…' : 'Save POS cutoff'}
              </Button>
            </>
          }
        >
          <div className="stack">
            <p className="hint">
              The store day ends at this time instead of waiting for POS Day Close.
            </p>
            {editing === 'new' ? (
              <Field label="Store">
                <StoreSelect value={store} onChange={setStore} emptyLabel="Choose a store" />
              </Field>
            ) : null}
            <Field label="Cutoff time">
              <input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
            </Field>
            <Field label="Cutoff day">
              <select
                value={day}
                onChange={(e) => setDay(e.target.value as PosCutoff['cutoff_day'])}
              >
                <option value="next">{DAYS.next}</option>
                <option value="same">{DAYS.same}</option>
              </select>
            </Field>
            <Field label="Cutoff time zone (IANA)" hint="For example, America/New_York">
              <input type="text" value={timezone} onChange={(e) => setTimezone(e.target.value)} />
            </Field>
          </div>
        </Modal>
      )}
    </Card>
  );
}
