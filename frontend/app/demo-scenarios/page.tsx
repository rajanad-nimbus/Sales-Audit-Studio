'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '@/lib/api';
import { Badge, Button, PageHeader } from '@/components/ui';
import { genericAuditTerms, humanizeKey } from '@/lib/humanize';

interface DemoScenario {
  case_id: string;
  case_number: string;
  scenario: string;
  exception_type: string;
  investigation_status: string;
  actual_recommendation_action: string | null;
  agent_runs: number;
  specialist_runs: number;
  evidence_fallback_runs: number;
  result_available: boolean;
  comparison_source: 'investigation_agent' | 'specialist' | 'evidence_fallback' | 'combined' | null;
  run_diagnostics?: {
    outcome: 'not_run' | 'structured_result' | 'no_structured_result' | 'evidence_checks_only';
    error_type: string | null;
    tool_call_count: number;
    fallback_run_count: number;
  };
  expected?: {
    supported: string[];
    inconclusive: string[];
    contradicted: string[];
    not_supported: string[];
    investigation_status: string | null;
    recommendation_action: string | null;
  } | null;
  expectation_review?: {
    status: 'not_evaluated' | 'review' | 'no_disagreement_found';
    unsupported_claims: string[];
    unlabeled_supported_claims: string[];
    missing_expected: string[];
    unassessed_expected: string[];
    verdict_mismatches: string[];
    state_mismatches: string[];
  };
}

function expectationReviewMessages(row: DemoScenario): string[] {
  const review = row.expectation_review;
  if (!review || review.status !== 'review') return [];
  const source =
    row.comparison_source === 'specialist'
      ? 'Specialist'
      : row.comparison_source === 'evidence_fallback'
        ? 'Evidence fallback'
        : row.comparison_source === 'combined'
          ? 'Agent and evidence fallback'
          : 'Agent';
  return [
    ...review.unsupported_claims.map(
      (claim) => `Unsupported cause: ${genericAuditTerms(claim)}. (${source})`
    ),
    ...review.unlabeled_supported_claims.map(
      (claim) => `Unexpected supported cause: ${genericAuditTerms(claim)}.`
    ),
    ...review.missing_expected.map(
      (claim) => `Expected cause missing: ${genericAuditTerms(claim)}.`
    ),
    ...review.unassessed_expected.map(
      (claim) => `Expected cause not assessed: ${genericAuditTerms(claim)}.`
    ),
    ...review.verdict_mismatches.map((claim) => `Verdict differs: ${genericAuditTerms(claim)}.`),
    ...review.state_mismatches.map(
      (claim) => `Workflow differs: ${recommendationActionText(claim)}.`
    ),
  ];
}

function recommendationActionText(value: string): string {
  return value.replace(/evidence retrieval|request evidence/gi, 'Awaiting source data');
}

function recommendationActionLabel(value: string | null): string {
  if (!value) return 'None';
  if (/^(evidence retrieval|request evidence)$/i.test(value.trim())) {
    return 'Awaiting source data';
  }
  return humanizeKey(value);
}

export default function DemoScenariosPage() {
  const [rows, setRows] = useState<DemoScenario[]>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const loadRequest = useRef(0);
  const load = useCallback(async () => {
    const request = ++loadRequest.current;
    setLoading(true);
    setError(false);
    try {
      const { data } = await api.get<DemoScenario[]>('/api/demo-scenarios');
      if (request === loadRequest.current) setRows(data);
    } catch {
      if (request === loadRequest.current) setError(true);
    } finally {
      if (request === loadRequest.current) setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
    return () => {
      loadRequest.current += 1;
    };
  }, [load]);
  const filtered = useMemo(() => {
    const search = query.trim().toLowerCase();
    return rows.filter((row) =>
      [row.scenario, row.exception_type, row.case_number].some((value) =>
        value.toLowerCase().includes(search)
      )
    );
  }, [rows, query]);
  const distinctDefinitions = useMemo(
    () => new Set(filtered.map((row) => row.scenario)).size,
    [filtered]
  );
  const distinctIssueTypes = useMemo(
    () => new Set(filtered.map((row) => row.exception_type)).size,
    [filtered]
  );
  return (
    <div className="page-container">
      <PageHeader
        title="Demo audit scenarios"
        subtitle="Agent runs and expected outcomes for seeded audit cases."
      />
      <p>
        <Link href="/cases">Back to cases</Link>
      </p>
      <label htmlFor="demo-scenario-search">Search scenarios</label>{' '}
      <input
        id="demo-scenario-search"
        type="search"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Item, duplicate, tender, or case number"
      />
      {loading && <p>Loading scenarios…</p>}
      {error && (
        <p role="alert">
          Could not load scenarios. Check your access and try again.{' '}
          <Button size="sm" onClick={load}>
            Retry
          </Button>
        </p>
      )}
      {!loading && !error && (
        <>
          <p>
            {filtered.length} of {rows.length} demo case records · {distinctIssueTypes} audit{' '}
            {distinctIssueTypes === 1 ? 'issue type' : 'issue types'} · {distinctDefinitions}{' '}
            scenario {distinctDefinitions === 1 ? 'definition' : 'definitions'}
          </p>
          <div className="table-scroll demo-scenario-table-scroll">
            <table className="data-table demo-scenario-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Exception</th>
                  <th>Investigation</th>
                  <th>Agent activity</th>
                  <th>Scenario comparison</th>
                  <th>Case</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => (
                  <tr key={row.case_id}>
                    <td>
                      <span className="demo-scenario-label" title={humanizeKey(row.scenario)}>
                        {humanizeKey(row.scenario)}
                      </span>
                    </td>
                    <td>{humanizeKey(row.exception_type)}</td>
                    <td>
                      <strong>{humanizeKey(row.investigation_status)}</strong>
                      <small className="demo-scenario-secondary">
                        Action: {recommendationActionLabel(row.actual_recommendation_action)}
                      </small>
                    </td>
                    <td>
                      {row.agent_runs + row.specialist_runs + row.evidence_fallback_runs === 0 ? (
                        'Not run yet'
                      ) : (
                        <>
                          {row.agent_runs} agent run{row.agent_runs === 1 ? '' : 's'} ·{' '}
                          {row.specialist_runs} specialist{row.specialist_runs === 1 ? '' : 's'} ·{' '}
                          {row.evidence_fallback_runs} fallback run
                          {row.evidence_fallback_runs === 1 ? '' : 's'}
                          <small className="demo-scenario-secondary">
                            {row.result_available
                              ? row.comparison_source === 'evidence_fallback'
                                ? 'Evidence fallback findings available'
                                : row.comparison_source === 'combined'
                                  ? 'Agent and evidence fallback findings available'
                                  : `${row.comparison_source === 'specialist' ? 'Specialist' : 'Agent'} findings available`
                              : 'No model findings returned'}
                          </small>
                        </>
                      )}
                      {row.run_diagnostics?.outcome === 'evidence_checks_only' ||
                      (row.agent_runs === 0 && row.evidence_fallback_runs > 0) ? (
                        <small className="demo-scenario-secondary demo-scenario-diagnostics">
                          Lead agent not run; evidence fallback used
                        </small>
                      ) : row.run_diagnostics?.outcome === 'no_structured_result' ? (
                        <small className="demo-scenario-secondary demo-scenario-diagnostics">
                          No structured result
                          {row.run_diagnostics.error_type
                            ? ` · ${humanizeKey(row.run_diagnostics.error_type)}`
                            : ''}{' '}
                          · {row.run_diagnostics.tool_call_count} tool calls
                        </small>
                      ) : null}
                    </td>
                    <td>
                      {row.expectation_review?.status === 'review' ? (
                        <div className="demo-scenario-differences">
                          <Badge variant="warning" size="sm">
                            Review · {expectationReviewMessages(row).length} differences
                          </Badge>
                          <ul>
                            {expectationReviewMessages(row).map((message) => (
                              <li key={message}>{message}</li>
                            ))}
                          </ul>
                        </div>
                      ) : row.expectation_review?.status === 'no_disagreement_found' ? (
                        <Badge variant="success" size="sm">
                          No disagreement
                        </Badge>
                      ) : row.evidence_fallback_runs > 0 ? (
                        'No model findings'
                      ) : (
                        'Not compared'
                      )}
                      {row.expected && (
                        <div className="demo-scenario-expectations">
                          <strong>Expected</strong>
                          {row.expected.supported.length > 0 && (
                            <p>
                              <b>Supported:</b>{' '}
                              {genericAuditTerms(row.expected.supported.join(', '))}
                            </p>
                          )}
                          {row.expected.inconclusive.length > 0 && (
                            <p>
                              <b>Inconclusive:</b>{' '}
                              {genericAuditTerms(row.expected.inconclusive.join(', '))}
                            </p>
                          )}
                          {row.expected.contradicted.length > 0 && (
                            <p>
                              <b>Contradicted:</b>{' '}
                              {genericAuditTerms(row.expected.contradicted.join(', '))}
                            </p>
                          )}
                          {row.expected.not_supported.length > 0 && (
                            <p>
                              <b>Should not be supported:</b>{' '}
                              {genericAuditTerms(row.expected.not_supported.join(', '))}
                            </p>
                          )}
                          {row.expected.investigation_status && (
                            <p>
                              <b>Status:</b> {humanizeKey(row.expected.investigation_status)}
                            </p>
                          )}
                          {row.expected.recommendation_action && (
                            <p>
                              <b>Next action:</b>{' '}
                              {recommendationActionLabel(row.expected.recommendation_action)}
                            </p>
                          )}
                          {row.expected.supported.length === 0 &&
                            row.expected.inconclusive.length === 0 &&
                            row.expected.contradicted.length === 0 &&
                            row.expected.not_supported.length === 0 &&
                            !row.expected.investigation_status &&
                            !row.expected.recommendation_action && (
                              <p>No fixed cause expectation.</p>
                            )}
                        </div>
                      )}
                    </td>
                    <td>
                      <Link
                        className="demo-scenario-case-link"
                        href={`/cases/${row.case_id}`}
                        title={row.case_number}
                      >
                        {row.case_number}
                      </Link>
                      {row.agent_runs + row.specialist_runs + row.evidence_fallback_runs > 0 && (
                        <Link
                          className="demo-scenario-activity-link"
                          href={`/cases/${row.case_id}#activity`}
                        >
                          View agent steps
                        </Link>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {filtered.length === 0 && <p>No scenarios match this search.</p>}
        </>
      )}
    </div>
  );
}
