'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api';
import type { Source } from '@/lib/sources';
import { useToast } from '@/components/Feedback';
import { Button, Card, Field } from '@/components/ui';

interface Props {
  source: Source;
  canManage: boolean;
  onUpdated: (source: Source) => void;
}

const sourceName = (source: string) => (source === 'Shopify' ? 'Shopify' : source);
const apiError = (e: unknown) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ??
  'Could not save the Store Day cutoff.';

/** Configure the online source boundary independently of feed delivery timing. */
export function OnlineStoreDayCutoffCard({ source, canManage, onUpdated }: Props) {
  const toast = useToast();
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [time, setTime] = useState(source.store_day_cutoff_time ?? '');
  const [timezone, setTimezone] = useState(source.store_day_cutoff_timezone ?? localZone);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setTime(source.store_day_cutoff_time ?? '');
    setTimezone(source.store_day_cutoff_timezone ?? localZone);
  }, [source.store_day_cutoff_time, source.store_day_cutoff_timezone, localZone]);

  const currentTime = source.store_day_cutoff_time ?? '';
  const currentTimezone = source.store_day_cutoff_timezone ?? '';
  const unchanged = time === currentTime && (!time || timezone === currentTimezone);
  const save = async () => {
    setSaving(true);
    try {
      const { data } = await api.put(`/api/ingest/sources/${source.source_system}`, {
        store_day_cutoff_time: time || null,
        store_day_cutoff_timezone: time ? timezone : null,
      });
      onUpdated(data);
      toast(time ? `${sourceName(source.source_system)} Store Day cutoff saved.` : 'Store Day cutoff cleared.', 'success');
    } catch (error) {
      toast(apiError(error), 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title={`${sourceName(source.source_system)} Store Day cutoff`}>
      <p className="hint">
        The Store Day Agent waits for this local time and current totals before it closes the
        online business day. Reconciliation findings remain follow-up work.
      </p>
      <div className="form-row">
        <Field label="Store Day cutoff time">
          <input
            type="time"
            value={time}
            onChange={(event) => setTime(event.target.value)}
            disabled={!canManage || !source.enabled || saving}
          />
        </Field>
        <Field label="Store Day cutoff time zone (IANA)" hint="For example, America/New_York">
          <input
            type="text"
            value={timezone}
            onChange={(event) => setTimezone(event.target.value)}
            disabled={!canManage || !source.enabled || saving || !time}
          />
        </Field>
        <Button
          variant="primary"
          disabled={
            !canManage || !source.enabled || saving || unchanged || (!!time && !timezone.trim())
          }
          onClick={save}
        >
          {saving ? 'Saving…' : 'Save Store Day cutoff'}
        </Button>
      </div>
      <p className="hint" role="status">
        {currentTime
          ? `Current cutoff: ${currentTime} ${currentTimezone}.`
          : 'No online Store Day cutoff is configured.'}
      </p>
    </Card>
  );
}
