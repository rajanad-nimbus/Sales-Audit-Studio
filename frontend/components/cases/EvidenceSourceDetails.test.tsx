import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import EvidenceSourceDetails from './EvidenceSourceDetails';

describe('EvidenceSourceDetails', () => {
  it('shows reviewer, decision, order, rationale, and transaction link', () => {
    render(
      <EvidenceSourceDetails
        details={[
          {
            source_record_id: 'match-1',
            transaction_id: 'shopify-order-1',
            payment_reference: 'ORDER-1024',
            decision: 'Approved',
            decision_type: 'Shopify to POS',
            actor: 'finance.reviewer@example.test',
            decided_at: '2026-12-01T10:30:00Z',
            rationale: 'The order reference and amount were checked against the POS sale.',
          },
        ]}
      />
    );

    expect(screen.getByRole('region', { name: 'Decision details' })).toBeInTheDocument();
    expect(screen.getByText('Shopify to POS')).toBeInTheDocument();
    expect(screen.getByText(/reviewed by finance.reviewer@example.test/)).toBeInTheDocument();
    expect(screen.getByText('Order reference: ORDER-1024')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Rationale: The order reference and amount were checked against the POS sale.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open linked transaction' })).toHaveAttribute(
      'href',
      '/transactions/shopify-order-1#source-record'
    );
  });

  it('renders nothing when no decision details are available', () => {
    const { container } = render(<EvidenceSourceDetails details={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
