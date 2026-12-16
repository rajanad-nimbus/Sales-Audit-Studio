'use client';

import { money } from '@/lib/api';
import type { Total } from '@/lib/storeDays';
import { Alert, Card, DataTable, MetricGrid, MetricTile } from '@/components/ui';

const ACCOUNTABLE = 'Accountable For';
const ACCOUNTED = 'Accounted For';

type Member = {
  key: string;
  name: string;
  label: string;
  currency: string;
  operator: '+' | '-';
  amount: number;
  displayGroup: number;
};

/** What each Over/Short total contributes to its side: the store-level value, signed by its operator. */
function members(totals: Total[], group: string): Member[] {
  const byTotal = new Map<string, Member>();
  for (const total of totals) {
    if (total.category !== 'Over/Short' || total.over_short_group !== group) continue;
    const key = `${total.name}|${total.currency}`;
    const operator = total.over_short_operator === '-' ? '-' : '+';
    const value = Number(total.calculated_amount);
    const current = byTotal.get(key);
    // A total split by register or cashier contributes the sum of its parts.
    byTotal.set(key, {
      key,
      name: total.name,
      label: total.label || total.name,
      currency: total.currency,
      operator,
      amount: (current?.amount ?? 0) + (operator === '-' ? -value : value),
      displayGroup: total.display_group ?? 0,
    });
  }
  return [...byTotal.values()].sort(
    (a, b) => a.displayGroup - b.displayGroup || a.name.localeCompare(b.name)
  );
}

function Side({ title, hint, rows }: { title: string; hint: string; rows: Member[] }) {
  return (
    <Card title={title}>
      <p className="hint">{hint}</p>
      <DataTable
        rows={rows}
        rowKey={(row) => row.key}
        emptyTitle={`No ${title} totals are defined.`}
        columns={[
          { key: 'name', header: 'Total', primary: true, render: (row) => row.label },
          { key: 'code', header: 'Code', render: (row) => row.name },
          {
            key: 'operator',
            header: 'Operator',
            render: (row) => (row.operator === '-' ? 'Subtracts' : 'Adds'),
          },
          {
            key: 'amount',
            header: 'Contribution',
            numeric: true,
            render: (row) => money(row.amount, row.currency),
          },
        ]}
      />
    </Card>
  );
}

/** A store day's Over/Short: what the store is accountable for, what it accounted for, and the difference. */
export function OverShortTotals({ totals }: { totals: Total[] }) {
  const result = totals.filter((total) => total.name === 'Over/Short' && total.level === 'Store');
  const accountable = members(totals, ACCOUNTABLE);
  const accounted = members(totals, ACCOUNTED);

  if (!result.length && !accountable.length && !accounted.length) {
    return <p className="hint">No Over/Short totals are defined for this store day.</p>;
  }
  return (
    <div className="stack">
      {result.length > 0 && !accounted.length && (
        <Alert tone="warning">
          No Accounted For total is configured, so this store day cannot show what the store
          accounted for.
        </Alert>
      )}
      {result.map((total) => {
        const variance = Number(total.variance_amount ?? 0);
        return (
          <MetricGrid key={total.id}>
            <MetricTile
              label="Accountable for"
              value={money(total.calculated_amount, total.currency)}
            />
            <MetricTile
              label="Accounted for"
              value={money(total.declared_amount ?? 0, total.currency)}
            />
            <MetricTile
              label={variance > 0 ? 'Short' : variance < 0 ? 'Over' : 'Over / short'}
              value={money(Math.abs(variance), total.currency)}
            />
          </MetricGrid>
        );
      })}
      <Side
        title="Accountable for"
        hint="What the store should hold, from transaction data."
        rows={accountable}
      />
      <Side
        title="Accounted for"
        hint="What the store can show it holds, from counts and deposits."
        rows={accounted}
      />
    </div>
  );
}
