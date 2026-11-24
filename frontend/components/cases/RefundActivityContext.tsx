type RefundCount = {
  rule_id?: string;
  rule_name?: string;
  transaction_types?: string[];
  balance_level?: string;
  dimension_value?: string | null;
  currency?: string | null;
  count?: number;
  comparison?: string;
  limit?: number;
  over_limit?: boolean;
  effective_start_date?: string | null;
  effective_end_date?: string | null;
};

type RefundActivitySummary = {
  policy_status?: string;
  release_id?: string | number | null;
  scope?: string | null;
  truncated?: boolean;
  counts?: RefundCount[];
};

const thresholdText = (comparison?: string, limit?: number) => {
  if (limit === undefined) return 'Threshold not recorded';
  if (comparison === 'GT') return `> ${limit}`;
  if (comparison === 'GTE') return `≥ ${limit}`;
  return `${comparison ?? 'Comparison not recorded'} ${limit}`;
};

const effectivePeriod = (row: RefundCount) =>
  row.effective_start_date || row.effective_end_date
    ? `${row.effective_start_date ?? 'Any date'} to ${row.effective_end_date ?? 'Ongoing'}`
    : 'Any date';

export function RefundActivityContext({ context }: { context: RefundActivitySummary }) {
  const status = context.policy_status ?? 'unavailable';
  const counts = context.counts ?? [];

  return (
    <section className="case-refund-activity" aria-label="Refund activity evidence">
      <h4>Approved refund count check</h4>
      {status === 'active' ? (
        <>
          <p>
            Current approved release {context.release_id ?? 'not recorded'}. Counts cover{' '}
            {context.scope ??
              'canonical Return/Refund transactions currently stored for this Store Day'}
            ; feed completeness is checked separately.
          </p>
          {counts.length > 0 ? (
            <div className="table-scroll">
              <table
                className="data-table case-refund-activity-table"
                aria-label="Approved refund activity counts"
              >
                <thead>
                  <tr>
                    <th>Rule</th>
                    <th>Scope</th>
                    <th className="num">Observed</th>
                    <th className="num">Threshold</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {counts.map((row, index) => (
                    <tr key={`${row.rule_id ?? 'rule'}-${row.dimension_value ?? 'store'}-${index}`}>
                      <td>
                        <b>{row.rule_name ?? 'Unnamed approved rule'}</b>
                        <br />
                        <small>
                          {row.rule_id ?? 'Rule ID not recorded'} · {effectivePeriod(row)}
                        </small>
                      </td>
                      <td>
                        {row.balance_level ?? 'Scope not recorded'}
                        {row.dimension_value ? ` · ${row.dimension_value}` : ''}
                      </td>
                      <td className="num">{row.count ?? '—'}</td>
                      <td className="num">{thresholdText(row.comparison, row.limit)}</td>
                      <td>
                        {row.over_limit === true
                          ? 'Over threshold · review'
                          : row.over_limit === false
                            ? 'Within threshold'
                            : 'Not compared'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p>No matching Return/Refund records were found in the observed Store Day data.</p>
          )}
        </>
      ) : status === 'no_active_rule' ? (
        <p>No active approved refund count rule applies to this Store Day.</p>
      ) : status === 'location_traits_unverified' ? (
        <p>Store traits could not be verified, so the scoped refund threshold was not compared.</p>
      ) : (
        <p>
          The approved refund count rule was unavailable; no current threshold comparison is shown.
        </p>
      )}
      {context.truncated && <p>Only the first 100 rule scopes are shown.</p>}
    </section>
  );
}
