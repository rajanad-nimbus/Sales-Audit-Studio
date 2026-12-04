import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AgentModeNotice, useAgentMode } from './AgentMode';
import { renderAs, ME } from '@/test/utils';

function AgentModeStatus() {
  return <AgentModeNotice mode={useAgentMode()} />;
}

describe('agent mode status', () => {
  it('warns when the investigation mode cannot be verified', () => {
    render(<AgentModeNotice mode={{ state: 'unknown' }} />);

    expect(screen.getByRole('status')).toHaveTextContent(
      'Agent mode could not be verified. Confirm its status before relying on an automated investigation.'
    );
  });

  it('keeps the unavailable status visible in compact navigation', () => {
    render(<AgentModeNotice mode={{ state: 'unknown' }} compact />);

    expect(screen.getByText('Mode unavailable')).toHaveAttribute(
      'title',
      'Agent mode could not be verified. Confirm its status before relying on an automated investigation.'
    );
  });

  it('uses provider-neutral language when rule checks are the fallback', () => {
    render(<AgentModeNotice mode={{ state: 'no_key' }} />);

    expect(screen.getByRole('status')).toHaveTextContent(
      'No model provider configured. Case investigations use deterministic evidence checks; configured audit, validation and reconciliation controls remain active.'
    );
    expect(screen.queryByText(/Claude|ANTHROPIC|OAUTH_TOKEN/i)).toBeNull();
  });

  it('shows the active rules-based workflows in compact status', () => {
    render(<AgentModeNotice mode={{ state: 'no_key' }} compact />);

    expect(screen.getByText('No LLM · rules active')).toBeInTheDocument();
  });

  it('reports the missing provider even when LLM investigations are switched off', async () => {
    await renderAs(<AgentModeStatus />, ME('analyst'), {
      'GET /api/agent/config': {
        settings: { investigator_enabled: false, model: 'test-model' },
        llm_key_configured: false,
      },
    });

    expect(
      await screen.findByText(
        'No model provider configured. Case investigations use deterministic evidence checks; configured audit, validation and reconciliation controls remain active.'
      )
    ).toBeVisible();
  });

  it('does not label an incomplete configuration as a missing provider', async () => {
    await renderAs(<AgentModeStatus />, ME('analyst'), {
      'GET /api/agent/config': { settings: {}, agents: [] },
    });

    expect(
      await screen.findByText(
        'Agent mode could not be verified. Confirm its status before relying on an automated investigation.'
      )
    ).toBeVisible();
    expect(screen.queryByText(/No model provider configured/)).toBeNull();
  });

  it('shows the configured automatic run schedule without exposing the model name', async () => {
    await renderAs(<AgentModeStatus />, ME('analyst'), {
      'GET /api/agent/config': {
        settings: {
          investigator_enabled: true,
          auto_investigate: true,
          model: 'private-model-name',
        },
        llm_key_configured: true,
      },
    });

    const status = await screen.findByText('LLM · automatic');
    expect(status).toHaveAttribute(
      'title',
      'LLM-assisted investigations are configured to automatic after batch. Deterministic audit rules remain active; human approvals are still required.'
    );
    expect(screen.queryByText('private-model-name')).toBeNull();
  });

  it('distinguishes investigations that run on request from automatic runs', async () => {
    await renderAs(<AgentModeStatus />, ME('analyst'), {
      'GET /api/agent/config': {
        settings: {
          investigator_enabled: true,
          auto_investigate: false,
          model: 'private-model-name',
        },
        llm_key_configured: true,
      },
    });

    expect(await screen.findByText('LLM · on request')).toBeVisible();
  });
});
