import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatPanel, ChatProvider } from './Chat';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';

const navigation = vi.hoisted(() => ({ pathname: '/' }));
let scrollDescriptor: PropertyDescriptor | undefined;

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => navigation.pathname,
  useSearchParams: () => new URLSearchParams(),
}));

describe('Nexus', () => {
  beforeEach(() => {
    localStorage.clear();
    navigation.pathname = '/';
    scrollDescriptor = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
    Object.defineProperty(Element.prototype, 'scrollIntoView', {
      configurable: true,
      value: vi.fn(),
    });
  });

  afterEach(() => {
    if (scrollDescriptor) {
      Object.defineProperty(Element.prototype, 'scrollIntoView', scrollDescriptor);
    } else {
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
    }
  });

  it('sends the current case with each message and retains its cited answer when the assistant is reopened', async () => {
    navigation.pathname = '/cases/case-1';
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    try {
      await renderAs(
        <ChatProvider>
          <ChatPanel />
        </ChatProvider>,
        ME('finance'),
        {
          'GET /api/cases/case-1': {
            case: { case_number: 'CASE-1', case_type: 'Missing tender' },
          },
          'POST /api/chat': {
            answer:
              'The POS sale has no tender rows, and no linked payment detail is available. The cause remains unverified until source payment detail is synchronized; do not infer a tender type or amount from the sale total.',
            sources: [
              { label: 'POS receipt POS-RECEIPT-1', href: '/transactions/TX-1#source-record' },
            ],
            followups: ['Recheck after source payment detail sync'],
            source: 'rules',
          },
        }
      );

      await userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
      expect(
        await screen.findByText(
          (_, element) =>
            element?.tagName === 'P' &&
            element.textContent?.includes('focused on CASE-1 · Missing tender') === true
        )
      ).toBeVisible();
      expect(screen.getByRole('button', { name: 'What does the evidence show?' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'What remains unverified?' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'What should I do next?' })).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Why did this happen?' })).toBeNull();
      expect(
        screen.getByText(/summarize audit work, explain what remains unverified/)
      ).toBeVisible();

      await userEvent.type(
        screen.getByRole('textbox', { name: 'Message' }),
        'Review the missing tender'
      );
      await userEvent.click(screen.getByRole('button', { name: 'Send' }));

      expect(
        await screen.findByText(
          /The cause remains unverified until source payment detail is synchronized/
        )
      ).toBeVisible();
      expect(screen.queryByText(/request .*evidence|request the receipt/i)).toBeNull();
      expect(screen.getByRole('link', { name: 'POS receipt POS-RECEIPT-1' })).toHaveAttribute(
        'href',
        '/transactions/TX-1#source-record'
      );
      expect(calls('post', '/api/chat').at(-1)?.[1]).toMatchObject({
        message: 'Review the missing tender',
        case_id: 'case-1',
      });
      expect(screen.queryByRole('button', { name: 'CASE-1 · Missing tender' })).toBeNull();

      await userEvent.click(screen.getByRole('button', { name: 'Copy' }));
      expect(writeText).toHaveBeenCalledTimes(1);
      expect(writeText).toHaveBeenCalledWith(
        'The POS sale has no tender rows, and no linked payment detail is available. The cause remains unverified until source payment detail is synchronized; do not infer a tender type or amount from the sale total.'
      );

      await userEvent.click(screen.getByRole('button', { name: 'Close' }));
      await userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
      expect(
        await screen.findByText(
          /The cause remains unverified until source payment detail is synchronized/
        )
      ).toBeVisible();
      expect(screen.getByRole('link', { name: 'POS receipt POS-RECEIPT-1' })).toHaveAttribute(
        'href',
        '/transactions/TX-1#source-record'
      );
    } finally {
      if (clipboardDescriptor) {
        Object.defineProperty(navigator, 'clipboard', clipboardDescriptor);
      } else {
        Reflect.deleteProperty(navigator, 'clipboard');
      }
    }
  });

  it('shows a retry message after a temporary failure and accepts a later request', async () => {
    let attempts = 0;
    await renderAs(
      <ChatProvider>
        <ChatPanel />
      </ChatProvider>,
      ME('finance'),
      {
        'POST /api/chat': () =>
          ++attempts === 1
            ? apiFailure('Assistant service unavailable.', 503)
            : {
                answer: 'The current queue has three cases needing review.',
                sources: [{ label: 'Action Center', href: '/actions' }],
                followups: [],
                source: 'rules',
              },
      }
    );

    await userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'First question');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(
      await screen.findByText('I could not reach the backend. Try again in a moment.')
    ).toBeVisible();
    expect(screen.getByText('First question')).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');

    await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'Retry the review');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(
      await screen.findByText('The current queue has three cases needing review.')
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Action Center' })).toHaveAttribute('href', '/actions');
    expect(calls('post', '/api/chat')).toHaveLength(2);
    expect(calls('post', '/api/chat').at(-1)?.[1]).toMatchObject({
      message: 'Retry the review',
      case_id: null,
    });
  });

  it('only runs a proposed action after the user approves it', async () => {
    navigation.pathname = '/cases/case-1';
    await renderAs(
      <ChatProvider>
        <ChatPanel />
      </ChatProvider>,
      ME('finance'),
      {
        'GET /api/cases/case-1': { case: { case_number: 'CASE-1', case_type: 'Missing tender' } },
        'POST /api/chat': {
          answer: 'Run the investigation next.',
          sources: [],
          followups: [],
          source: 'rules',
          proposed_actions: [
            {
              id: 'investigate',
              label: 'Run investigation',
              description: 'Run the Investigation agent on CASE-1.',
              method: 'POST',
              path: '/api/cases/case-1/investigate',
              href: '/cases/case-1',
            },
          ],
        },
        'POST /api/cases/case-1/investigate': {},
      }
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'What next?');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('Run the Investigation agent on CASE-1.')).toBeVisible();
    expect(calls('post', '/api/cases/case-1/investigate')).toHaveLength(0);

    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText(/Done\./)).toBeVisible();
    expect(calls('post', '/api/cases/case-1/investigate')).toHaveLength(1);
  });

  it('runs nothing when the user declines a proposed action', async () => {
    navigation.pathname = '/cases/case-1';
    await renderAs(
      <ChatProvider>
        <ChatPanel />
      </ChatProvider>,
      ME('finance'),
      {
        'GET /api/cases/case-1': { case: { case_number: 'CASE-1', case_type: 'Missing tender' } },
        'POST /api/chat': {
          answer: 'Run the investigation next.',
          sources: [],
          followups: [],
          source: 'rules',
          proposed_actions: [
            {
              id: 'investigate',
              label: 'Run investigation',
              description: 'Run the Investigation agent on CASE-1.',
              method: 'POST',
              path: '/api/cases/case-1/investigate',
              href: null,
            },
          ],
        },
      }
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'What next?');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(await screen.findByText(/Nothing was run/)).toBeVisible();
    expect(calls('post', '/api/cases/case-1/investigate')).toHaveLength(0);
  });
});
