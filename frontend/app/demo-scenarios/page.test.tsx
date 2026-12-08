import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DemoScenariosPage from './page';
import { apiFailure, renderAs } from '@/test/utils';

describe('Demo audit scenarios', () => {
  it('explains when only deterministic evidence checks ran', async () => {
    await renderAs(<DemoScenariosPage />, undefined, {
      'GET /api/demo-scenarios': [
        {
          case_id: 'fallback-only-case',
          case_number: 'DEMO-SC-FALLBACK-ONLY',
          scenario: 'tender-mismatch',
          exception_type: 'TENDER_MISMATCH',
          investigation_status: 'Awaiting Evidence',
          actual_recommendation_action: 'Evidence Retrieval',
          agent_runs: 0,
          specialist_runs: 1,
          evidence_fallback_runs: 2,
          result_available: false,
          comparison_source: null,
          run_diagnostics: {
            outcome: 'evidence_checks_only',
            error_type: null,
            tool_call_count: 0,
            fallback_run_count: 2,
          },
        },
      ],
    });

    const row = (await screen.findByRole('link', { name: 'DEMO-SC-FALLBACK-ONLY' })).closest('tr');
    expect(row).toHaveTextContent('Lead agent not run; evidence fallback used');
    expect(row).not.toHaveTextContent('No structured result');
  });

  it('lets the user retry the scenario list after a request failure', async () => {
    let attempts = 0;
    await renderAs(<DemoScenariosPage />, undefined, {
      'GET /api/demo-scenarios': () =>
        attempts++ === 0
          ? apiFailure('Temporary failure', 503)
          : [
              {
                case_id: 'retry-case',
                case_number: 'DEMO-SC-RETRY',
                scenario: 'sku_not_found-pos-code-absent-from-applied-catalog',
                exception_type: 'SKU_NOT_FOUND',
                investigation_status: 'Awaiting Evidence',
                actual_recommendation_action: 'Manual Review',
                agent_runs: 0,
                specialist_runs: 0,
                evidence_fallback_runs: 0,
                result_available: false,
                comparison_source: null,
              },
            ],
    });

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load scenarios. Check your access and try again.'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'DEMO-SC-RETRY' })).toHaveAttribute(
      'href',
      '/cases/retry-case'
    );
    expect(attempts).toBe(2);
  });

  it('shows the POS status-suppressed Product case with its expected findings and case link', async () => {
    await renderAs(<DemoScenariosPage />, undefined, {
      'GET /api/demo-scenarios': [
        {
          case_id: 'status-suppressed-case',
          case_number: 'DEMO-SC-STATUS-SUPPRESSED',
          scenario: 'sku_not_found-pos-status-suppressed-code',
          exception_type: 'SKU_NOT_FOUND',
          investigation_status: 'Awaiting Evidence',
          actual_recommendation_action: 'Evidence Retrieval',
          agent_runs: 1,
          specialist_runs: 0,
          evidence_fallback_runs: 1,
          result_available: true,
          comparison_source: 'evidence_fallback',
          run_diagnostics: {
            outcome: 'no_structured_result',
            error_type: null,
            tool_call_count: 0,
            fallback_run_count: 1,
          },
          expected: {
            supported: ['POS status or source mapping suppressed the Product code'],
            inconclusive: ['Product missing from the Product table'],
            contradicted: ['Item keyed with no SKU'],
            not_supported: [],
            investigation_status: null,
            recommendation_action: 'Evidence Retrieval',
          },
          expectation_review: {
            status: 'no_disagreement_found',
            unsupported_claims: [],
            unlabeled_supported_claims: [],
            missing_expected: [],
            unassessed_expected: [],
            verdict_mismatches: [],
            state_mismatches: [],
          },
        },
      ],
    });

    const row = await screen.findByRole('row', { name: /DEMO-SC-STATUS-SUPPRESSED/ });
    expect(within(row).getByText('Supported:').closest('p')).toHaveTextContent(
      'POS status or source mapping suppressed the Product code'
    );
    expect(within(row).getByText('Inconclusive:').closest('p')).toHaveTextContent(
      'Product missing from the Product table'
    );
    expect(within(row).getByText('Contradicted:').closest('p')).toHaveTextContent(
      'Item keyed with no SKU'
    );
    expect(within(row).getByText('No disagreement')).toBeVisible();
    expect(within(row).getByText('Evidence fallback findings available')).toBeVisible();
    expect(within(row).getByRole('link', { name: 'DEMO-SC-STATUS-SUPPRESSED' })).toHaveAttribute(
      'href',
      '/cases/status-suppressed-case'
    );
    expect(within(row).getByRole('link', { name: 'View agent steps' })).toHaveAttribute(
      'href',
      '/cases/status-suppressed-case#activity'
    );
  });

  it('filters synthetic cases and links to their recorded investigation', async () => {
    await renderAs(<DemoScenariosPage />, undefined, {
      'GET /api/demo-scenarios': [
        {
          case_id: 'item-id',
          case_number: 'DEMO-SC-ITEM',
          scenario: 'sku-not-found',
          exception_type: 'SKU_NOT_FOUND',
          investigation_status: 'Awaiting Evidence',
          actual_recommendation_action: 'Evidence Retrieval',
          agent_runs: 1,
          specialist_runs: 1,
          evidence_fallback_runs: 0,
          result_available: true,
          comparison_source: 'investigation_agent',
          run_diagnostics: {
            outcome: 'no_structured_result',
            error_type: 'ResultError',
            tool_call_count: 9,
            fallback_run_count: 0,
          },
          expected: {
            supported: [],
            inconclusive: ['Product missing from the Product table'],
            contradicted: [],
            not_supported: [],
            investigation_status: 'Awaiting Evidence',
            recommendation_action: 'Evidence Retrieval',
          },
          expectation_review: {
            status: 'review',
            unsupported_claims: ['Product missing from the Product table'],
            unlabeled_supported_claims: ['A novel cause'],
            missing_expected: [],
            unassessed_expected: ['A late item update'],
            verdict_mismatches: ['A late item update (expected inconclusive, got contradicted)'],
            state_mismatches: [
              'recommendation action (expected Evidence Retrieval, got Manual Review)',
            ],
          },
        },
        {
          case_id: 'duplicate-id',
          case_number: 'DEMO-SC-DUP',
          scenario: 'duplicate-sale',
          exception_type: 'DUPLICATE_SALES',
          investigation_status: 'Pending',
          agent_runs: 0,
          specialist_runs: 0,
          evidence_fallback_runs: 0,
          result_available: false,
          comparison_source: null,
        },
        {
          case_id: 'item-id-second-run',
          case_number: 'DEMO-SC-ITEM-SECOND',
          scenario: 'sku-not-found',
          exception_type: 'SKU_NOT_FOUND',
          investigation_status: 'Awaiting Evidence',
          actual_recommendation_action: 'Evidence Retrieval',
          agent_runs: 0,
          specialist_runs: 0,
          evidence_fallback_runs: 0,
          result_available: false,
          comparison_source: null,
        },
      ],
    });
    expect(
      await screen.findByText(
        '3 of 3 demo case records · 2 audit issue types · 2 scenario definitions'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'DEMO-SC-ITEM' })).toHaveAttribute(
      'href',
      '/cases/item-id'
    );
    expect(screen.getByRole('link', { name: 'View agent steps' })).toHaveAttribute(
      'href',
      '/cases/item-id#activity'
    );
    expect(screen.getByText(/1 agent run · 1 specialist · 0 fallback runs/)).toBeInTheDocument();
    expect(screen.getByText(/No structured result · Result error · 9 tool calls/)).toBeVisible();
    expect(screen.getByText('Next action:').closest('p')).toHaveTextContent('Awaiting source data');
    expect(screen.getByText('Inconclusive:').closest('p')).toHaveTextContent(
      'Product missing from the Product table'
    );
    expect(screen.getByText('Review · 5 differences')).toBeVisible();
    expect(screen.getByText(/Unsupported cause:/)).toHaveTextContent(
      'Product missing from the Product table'
    );
    expect(screen.getByText(/Unexpected supported cause:/)).toHaveTextContent('A novel cause');
    expect(screen.getByText(/Expected cause not assessed:/)).toHaveTextContent(
      'A late item update'
    );
    expect(screen.getByText(/Verdict differs:/)).toHaveTextContent(
      'expected inconclusive, got contradicted'
    );
    expect(screen.getByText(/Workflow differs:/)).toHaveTextContent(
      'expected Awaiting source data, got Manual Review'
    );
    expect(screen.getByRole('table').querySelectorAll('details')).toHaveLength(0);
    expect(
      screen.getByRole('link', { name: 'DEMO-SC-ITEM' }).closest('tr')?.querySelector('small')
        ?.textContent
    ).toContain('Action: Awaiting source data');
    expect(screen.queryByText(/Evidence Retrieval|Request Evidence/i)).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search scenarios' }), 'duplicate');
    expect(
      screen.getByText('1 of 3 demo case records · 1 audit issue type · 1 scenario definition')
    ).toBeInTheDocument();
    expect(screen.getByText('Not run yet')).toBeInTheDocument();
    expect(screen.queryByText('DEMO-SC-ITEM')).not.toBeInTheDocument();
  });
});
