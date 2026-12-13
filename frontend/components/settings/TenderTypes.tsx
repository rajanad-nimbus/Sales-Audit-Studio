'use client';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api, money } from '@/lib/api';
import { useMe } from '@/components/MeProvider';
import { Alert, Badge, Card, DataTable } from '@/components/ui';
import { apiError } from '@/lib/storeDays';

interface Tender {
  id: string;
  code: string;
  name: string;
  active: boolean;
  tender_group: string;
  requires_reference: boolean;
  max_amount: string | null;
  oracle_non_merch_code: string | null;
  tender_lines: number;
}
interface Listing {
  known_codes: string[];
  groups: string[];
  items: Tender[];
}
/** The forms of payment a retailer accepts, and the audit rules each one carries. */
export function TenderTypes() {
  const { me } = useMe();
  const canSync = !!me && ['finance', 'it', 'admin'].includes(me.role);
  const [data, setData] = useState<Listing | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get<Listing>('/api/tender-types');
      setData(data);
    } catch (e) {
      setError(apiError(e, 'Could not load the tender types.'));
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  return (
    <Card title="Tender types">
      <p>
        Tender records are ERP-owned. Sales Audit checks the synced tender codes and attributes;
        add or change them through a reviewed Foundation sync batch.
      </p>
      {canSync && (
        <p className="mt-sm">
          <Link className="btn-secondary" href="/imports?tab=foundation&foundation_tab=tenders">
            Upload ERP batch
          </Link>
        </p>
      )}
      {error && (
        <Alert tone="error" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
      <div className="mt-md">
        <DataTable
          rows={data ? data.items : null}
          rowKey={(t) => t.id}
          emptyTitle="No tender types defined"
          emptyHint="Tender-type reference checks are inactive until ERP tender data is synchronized. Missing tender detail checks still run."
          columns={[
            {
              key: 'code',
              header: 'Tender',
              primary: true,
              render: (t) => `${t.code} · ${t.name}`,
            },
            { key: 'group', header: 'Group', render: (t) => t.tender_group },
            {
              key: 'external-code',
              header: 'External code',
              render: (t) => t.oracle_non_merch_code || 'Not mapped',
            },
            {
              key: 'ref',
              header: 'Reference',
              render: (t) => (t.requires_reference ? 'Required' : 'Optional'),
            },
            {
              key: 'max',
              header: 'Limit per payment',
              numeric: true,
              render: (t) => (t.max_amount ? money(t.max_amount) : 'None'),
            },
            { key: 'used', header: 'Payments', numeric: true, render: (t) => t.tender_lines },
            {
              key: 'state',
              header: 'Status',
              render: (t) => (
                <Badge size="sm" variant={t.active ? 'success' : 'secondary'}>
                  {t.active ? 'Active' : 'Inactive'}
                </Badge>
              ),
            },
          ]}
        />
      </div>
    </Card>
  );
}
