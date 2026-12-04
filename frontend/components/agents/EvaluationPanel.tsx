'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { codeLabel } from '@/lib/humanize';
import type { AgentMode } from '@/components/AgentMode';
import { Alert, Button, Card, DataTable, MetricGrid, MetricTile, Segmented } from '@/components/ui';
import type { Column } from '@/components/ui';
import { RateMeter, pct } from './charts';
import type { Evaluation, Rates } from './types';

const RANGES = [
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: '180', label: '6 months' },
  { value: '365', label: '12 months' },
];

const SMALL_SAMPLE_LIMIT = 5;
const rateCols = <T extends Rates>(first: Column<T>): Column<T>[] => [
  first,
  {
    key: 'n',
    header: 'Decisions',
    numeric: true,
    render: (r) =>
      r.decisions < SMALL_SAMPLE_LIMIT ? `${r.decisions} · small sample` : r.decisions,
  },
  { key: 'ok', header: 'Approved', numeric: true, render: (r) => r.approved },
  { key: 'no', header: 'Rejected', numeric: true, render: (r) => r.rejected },
  { key: 'other', header: 'Other', numeric: true, render: (r) => r.other },
  { key: 'rate', header: 'Accepted by people', render: (r) => <RateMeter value={r.agreement} /> },
];
const sampleCount = (numerator: number, denominator: number, noun: string) =>
  denominator
    ? `${numerator} of ${denominator} ${noun}${denominator < SMALL_SAMPLE_LIMIT ? ' · small sample' : ''}`
    : `No ${noun}`;

/** How good the agents' work is, judged by what people did with it. Nothing here changes agent behaviour. */
export function EvaluationPanel({ mode }: { mode: AgentMode }) {
  const [days, setDays] = useState('90');
  const [data, setData] = useState<Evaluation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const requestId = useRef(0);
  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setData(null);
    setError(null);
    try {
      const response = await api.get('/api/agent/evaluation', { params: { days: Number(days) } });
      if (request === requestId.current) setData(response.data);
    } catch {
      if (request === requestId.current) setError('Could not load the evaluation.');
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, [days]);
  useEffect(() => {
    void load();
    return () => {
      requestId.current += 1;
    };
  }, [load]);

  if (loading)
    return (
      <div className="ag-stack">
        <div className="ag-toolbar">
          <Segmented options={RANGES} value={days} onChange={setDays} />
          <span className="hint" role="status" aria-live="polite">
            Loading evaluation…
          </span>
        </div>
      </div>
    );
  if (error)
    return (
      <Alert
        tone="error"
        action={
          <Button size="sm" onClick={load}>
            Retry
          </Button>
        }
      >
        {error}
      </Alert>
    );
  const r = data?.recommendations;
  const highConfidence = data?.by_confidence.find((row) => row.confidence === 'High');
  return (
    <div className="ag-stack">
      <div className="ag-toolbar">
        <Segmented options={RANGES} value={days} onChange={setDays} />
        <span className="hint">
          Accepted means a person approved the recommendation. Rejected and escalated decisions
          count separately. Samples under five are marked small.
        </span>
      </div>
      {(mode.state === 'no_key' || mode.state === 'off') && (
        <Alert tone="info">
          These results cover the selected period.{' '}
          {mode.state === 'no_key'
            ? 'No model provider is configured now; earlier model-assisted runs may still appear.'
            : 'LLM investigations are off now; earlier model-assisted runs may still appear.'}
        </Alert>
      )}
      <div className="ag-evaluation-metrics">
        <MetricGrid>
          <MetricTile label="Recommendations judged" value={r?.decisions ?? '—'} />
          <MetricTile
            label="Accepted by people"
            value={pct(r?.agreement)}
            detail={r ? sampleCount(r.approved, r.decisions, 'decisions') : undefined}
          />
          <MetricTile
            label="High-confidence accepted"
            value={pct(r?.high_confidence_approved)}
            detail={
              highConfidence
                ? sampleCount(highConfidence.approved, highConfidence.decisions, 'decisions')
                : data
                  ? 'No high-confidence decisions'
                  : undefined
            }
          />
          <MetricTile
            label="Automatic approvals undone"
            value={pct(data?.automation.undo_rate)}
            detail={
              data
                ? `${data.automation.undone} of ${data.automation.handled} cases returned to review before work started`
                : undefined
            }
          />
          <MetricTile
            label="Learned rules accepted"
            value={pct(data?.learned_rules.acceptance)}
            detail={
              data
                ? sampleCount(data.learned_rules.accepted, data.learned_rules.decided, 'decisions')
                : undefined
            }
          />
          <MetricTile
            label="Nimbus Assistant answered by the model"
            value={data?.assistant.answers ? pct(1 - (data.assistant.fallback_rate ?? 0)) : '—'}
            detail={
              data
                ? sampleCount(data.assistant.model_answered, data.assistant.answers, 'answers')
                : undefined
            }
          />
          <MetricTile
            label="Supported agent findings with citations"
            value={pct(data?.findings.citation_rate)}
            detail={
              data
                ? sampleCount(
                    data.findings.supported_with_citations,
                    data.findings.supported,
                    'supported findings'
                  )
                : undefined
            }
          />
        </MetricGrid>
      </div>

      {data?.needs_attention.map((a) => (
        <Alert key={a.exception_type} tone="warning">
          <b>{codeLabel(a.exception_type)}</b>: {a.why} ({a.decisions} decisions). Review the
          investigation prompts and any learned rule for this audit issue type.
        </Alert>
      ))}

      <Card title="By audit issue type">
        <DataTable
          columns={rateCols<Rates & { exception_type: string }>({
            key: 'issue_type',
            header: 'Audit issue type',
            primary: true,
            render: (s) => codeLabel(s.exception_type),
          })}
          rows={data?.by_scenario ?? null}
          rowKey={(s) => s.exception_type}
          emptyTitle="No decisions yet"
          emptyHint="Results appear once people decide on agent recommendations."
        />
      </Card>
      <div className="ag-stack">
        <Card title="Is confidence meaningful?">
          <p className="hint">
            Higher-confidence recommendations should be accepted more often than lower ones.
          </p>
          <DataTable
            columns={rateCols<Rates & { confidence: string }>({
              key: 'conf',
              header: 'Confidence',
              primary: true,
              render: (s) => s.confidence,
            })}
            rows={data?.by_confidence ?? null}
            rowKey={(s) => s.confidence}
            emptyTitle="No decisions yet"
          />
        </Card>
        <Card title="Week by week">
          <DataTable
            columns={rateCols<Rates & { week: string }>({
              key: 'week',
              header: 'Week',
              primary: true,
              render: (s) => s.week,
            })}
            rows={data?.trend ?? null}
            rowKey={(s) => s.week}
            emptyTitle="No decisions yet"
          />
        </Card>
      </div>
    </div>
  );
}
