import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatPanel, ChatProvider } from './Chat';
import { apiFailure, calls, ME, renderAs, type Routes } from '@/test/utils';

const navigation = vi.hoisted(() => ({ pathname: '/' }));
let scrollDescriptor: PropertyDescriptor | undefined;
let clipboardDescriptor: PropertyDescriptor | undefined;
const writeText = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => navigation.pathname,
  useSearchParams: () => new URLSearchParams(),
}));

const ui = (
  <ChatProvider>
    <ChatPanel />
  </ChatProvider>
);
const reply = (answer: string, extra: Record<string, unknown> = {}) => ({
  answer,
  sources: [],
  followups: [],
  source: 'rules',
  ...extra,
});
const CASE_ROUTE = {
  'GET /api/cases/case-1': { case: { case_number: 'CASE-1', case_type: 'Missing tender' } },
};
const render = (routes: Routes = {}) =>
  renderAs(ui, ME('finance'), { 'POST /api/chat': reply('Answer one.'), ...routes });
const openPanel = async () =>
  userEvent.click(await screen.findByRole('button', { name: 'Open Nexus' }));
const box = () => screen.getByRole('textbox', { name: 'Message' });
const send = async (text: string) => {
  await userEvent.type(box(), text);
  await userEvent.click(screen.getByRole('button', { name: 'Send' }));
};
const lastBody = () => calls('post', '/api/chat').at(-1)?.[1] as Record<string, any>;
const deferred = () => {
  let resolve!: (v: unknown) => void;
  const promise = new Promise((r) => (resolve = r));
  return { promise, resolve };
};
const action = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  label: `Label ${id}`,
  description: `Description ${id}`,
  method: 'POST',
  path: `/api/do/${id}`,
  href: `/cases/${id}`,
  ...extra,
});
const findGreeting = (t: string) =>
  screen.findByText((_, el) => el?.tagName === 'P' && !!el.textContent?.includes(t));
const saved = () => JSON.parse(localStorage.getItem('nimbus_assistant_v2') ?? 'null');

beforeEach(() => {
  localStorage.clear();
  navigation.pathname = '/';
  writeText.mockReset().mockResolvedValue(undefined);
  scrollDescriptor = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
  clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  Object.defineProperty(Element.prototype, 'scrollIntoView', {
    configurable: true,
    value: vi.fn(),
  });
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
});
afterEach(() => {
  if (scrollDescriptor)
    Object.defineProperty(Element.prototype, 'scrollIntoView', scrollDescriptor);
  else Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
  if (clipboardDescriptor) Object.defineProperty(navigator, 'clipboard', clipboardDescriptor);
  else Reflect.deleteProperty(navigator, 'clipboard');
});

describe('Nexus launcher and panel', () => {
  it('shows only the launcher until opened, then only the panel', async () => {
    await render();
    const launcher = await screen.findByRole('button', { name: 'Open Nexus' });
    expect(screen.queryByRole('complementary', { name: 'Nexus' })).toBeNull();
    await userEvent.click(launcher);
    expect(screen.getByRole('complementary', { name: 'Nexus' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open Nexus' })).toBeNull();
  });

  it('closes with the Close button and reopens with the conversation retained', async () => {
    await render();
    await openPanel();
    await send('Hello there');
    expect(await screen.findByText('Answer one.')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('complementary', { name: 'Nexus' })).toBeNull();
    await openPanel();
    expect(screen.getByText('Hello there')).toBeVisible();
    expect(screen.getByText('Answer one.')).toBeVisible();
  });

  it('starts open when it was left open', async () => {
    localStorage.setItem('nimbus_chat_open', '1');
    await render();
    expect(await screen.findByRole('complementary', { name: 'Nexus' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open Nexus' })).toBeNull();
  });

  it('floats by default and persists the docking choice', async () => {
    await render();
    await openPanel();
    const panel = screen.getByRole('complementary', { name: 'Nexus' });
    expect(panel).toHaveClass('floating');
    await userEvent.click(screen.getByRole('button', { name: 'Toggle docking' }));
    expect(panel).toHaveClass('docked');
    expect(localStorage.getItem('nimbus_chat_mode')).toBe('docked');
    await userEvent.click(screen.getByRole('button', { name: 'Toggle docking' }));
    expect(panel).toHaveClass('floating');
    expect(localStorage.getItem('nimbus_chat_mode')).toBe('floating');
  });

  it('restores a docked panel on a later visit', async () => {
    localStorage.setItem('nimbus_chat_mode', 'docked');
    localStorage.setItem('nimbus_chat_open', '1');
    await render();
    expect(await screen.findByRole('complementary', { name: 'Nexus' })).toHaveClass('docked');
  });
});

describe('Nexus welcome and sending', () => {
  it('greets with portfolio scope and portfolio suggestions', async () => {
    await render();
    await openPanel();
    expect(screen.getByText(/grounded in your data/)).not.toHaveTextContent('focused on');
    for (const name of [
      'What needs my decision?',
      'Give me a summary',
      'Which connectors are unhealthy?',
    ])
      expect(screen.getByRole('button', { name })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'What does the evidence show?' })).toBeNull();
  });

  it('greets with case scope on a case page', async () => {
    navigation.pathname = '/cases/case-1';
    await render(CASE_ROUTE);
    await openPanel();
    expect(await findGreeting('focused on CASE-1')).toBeVisible();
    expect(screen.getByRole('button', { name: 'What does the evidence show?' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'What needs my decision?' })).toBeNull();
  });

  it('sends with the button, clears the input and posts the payload', async () => {
    await render();
    await openPanel();
    await send('  Summarize  ');
    expect(await screen.findByText('Answer one.')).toBeVisible();
    expect(box()).toHaveValue('');
    expect(calls('post', '/api/chat')).toHaveLength(1);
    expect(lastBody()).toMatchObject({ message: 'Summarize', case_id: null });
    expect(lastBody()).not.toHaveProperty('persona');
    expect(lastBody().history).toHaveLength(1);
  });

  it('sends with Enter but not with Shift+Enter', async () => {
    await render();
    await openPanel();
    await userEvent.type(box(), 'Line one{Shift>}{Enter}{/Shift}line two');
    expect(calls('post', '/api/chat')).toHaveLength(0);
    await userEvent.type(box(), '{Enter}');
    expect(await screen.findByText('Answer one.')).toBeVisible();
    expect(lastBody().message).toBe('Line one\nline two');
  });

  it('does not send empty or whitespace-only messages', async () => {
    await render();
    await openPanel();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    await userEvent.type(box(), '   ');
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    await userEvent.type(box(), '{Enter}');
    expect(calls('post', '/api/chat')).toHaveLength(0);
  });

  it('is busy while waiting: shows thinking and blocks a second send', async () => {
    const gate = deferred();
    await render({ 'POST /api/chat': () => gate.promise.then(() => reply('Late answer.')) });
    await openPanel();
    await send('First');
    expect(await screen.findByText('Thinking…')).toBeVisible();
    await userEvent.type(box(), 'Second');
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    await userEvent.type(box(), '{Enter}');
    expect(calls('post', '/api/chat')).toHaveLength(1);
    gate.resolve(null);
    expect(await screen.findByText('Late answer.')).toBeVisible();
    expect(screen.queryByText('Thinking…')).toBeNull();
  });

  it("has no perspective picker: the user's own role is used by the server", async () => {
    await render();
    await openPanel();
    expect(screen.queryByRole('combobox', { name: 'Perspective' })).toBeNull();
    await send('Status?');
    await screen.findByText('Answer one.');
    expect(lastBody()).not.toHaveProperty('persona');
  });

  it('sends only the last 10 turns as history', async () => {
    const messages = Array.from({ length: 14 }, (_, i) => ({
      id: `m${i}`,
      role: i % 2 ? 'assistant' : 'user',
      content: `turn ${i}`,
      ts: new Date().toISOString(),
    }));
    localStorage.setItem(
      'nimbus_assistant_v2',
      JSON.stringify({
        active: 's1',
        sessions: [
          {
            id: 's1',
            title: 'Old',
            context: { type: 'portfolio' },
            messages,
            updatedAt: new Date().toISOString(),
          },
        ],
      })
    );
    await render();
    await openPanel();
    await send('Newest');
    await screen.findByText('Answer one.');
    const { history } = lastBody();
    expect(history).toHaveLength(10);
    expect(history[0]).toEqual({ role: 'user', content: 'turn 4' });
    expect(history[9]).toEqual({ role: 'assistant', content: 'turn 13' });
  });

  it('sends the case id for a case conversation', async () => {
    navigation.pathname = '/cases/case-1';
    await render(CASE_ROUTE);
    await openPanel();
    await findGreeting('focused on CASE-1');
    await send('Why?');
    await screen.findByText('Answer one.');
    expect(lastBody().case_id).toBe('case-1');
  });
});

describe('Nexus answers', () => {
  it('renders markdown bold, lists, code and links safely', async () => {
    await render({
      'POST /api/chat': reply(
        'This is **important** and `code`.\n- first\n- second\n1. one\n2. two\nSee [the case](/cases/9) or [outside](https://evil.example).'
      ),
    });
    await openPanel();
    await send('md');
    expect(await screen.findByText('important')).toContainHTML('important');
    expect(screen.getByText('important').tagName).toBe('STRONG');
    expect(screen.getByText('code').tagName).toBe('CODE');
    expect(screen.getAllByRole('list')).toHaveLength(2);
    expect(screen.getAllByRole('listitem')).toHaveLength(4);
    expect(screen.getByRole('link', { name: 'the case' })).toHaveAttribute('href', '/cases/9');
    expect(screen.queryByRole('link', { name: 'outside' })).toBeNull();
    expect(screen.getByText(/outside/)).toBeVisible();
  });

  it('renders sources as links, and plain text when a source has no href', async () => {
    await render({
      'POST /api/chat': reply('Grounded.', {
        sources: [
          { type: 'case', label: 'Case CASE-9', href: '/cases/9' },
          { type: 'ontology', label: 'Policy note', href: null },
        ],
      }),
    });
    await openPanel();
    await send('src');
    expect(await screen.findByRole('link', { name: 'Case CASE-9' })).toHaveAttribute(
      'href',
      '/cases/9'
    );
    expect(screen.getByText('Policy note')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Policy note' })).toBeNull();
  });

  it('shows the AI-drafted badge only for model answers', async () => {
    let n = 0;
    await render({
      'POST /api/chat': () => reply(`Answer ${++n}.`, { source: n === 1 ? 'llm' : 'rules' }),
    });
    await openPanel();
    await send('one');
    await screen.findByText('Answer 1.');
    expect(screen.getAllByText('AI-drafted')).toHaveLength(1);
    await send('two');
    await screen.findByText('Answer 2.');
    expect(screen.getAllByText('AI-drafted')).toHaveLength(1);
  });

  it('sends a follow-up suggestion as the next message', async () => {
    let n = 0;
    await render({
      'POST /api/chat': () =>
        n++ === 0 ? reply('First.', { followups: ['Dig deeper'] }) : reply('Deeper.'),
    });
    await openPanel();
    await send('start');
    await userEvent.click(await screen.findByRole('button', { name: 'Dig deeper' }));
    expect(await screen.findByText('Deeper.')).toBeVisible();
    expect(lastBody().message).toBe('Dig deeper');
  });

  it('sends a starter suggestion on click', async () => {
    await render();
    await openPanel();
    await userEvent.click(screen.getByRole('button', { name: 'Give me a summary' }));
    expect(await screen.findByText('Answer one.')).toBeVisible();
    expect(lastBody().message).toBe('Give me a summary');
  });
});

describe('Nexus errors', () => {
  it('asks the user to sign in on a 401', async () => {
    await render({ 'POST /api/chat': () => apiFailure('Unauthorized', 401) });
    await openPanel();
    await send('hi');
    expect(await screen.findByText('Please sign in to use the assistant.')).toBeVisible();
  });

  it('shows the retry message on a 500 and recovers on the next send', async () => {
    let n = 0;
    await render({
      'POST /api/chat': () => (n++ === 0 ? apiFailure('boom', 500) : reply('Recovered.')),
    });
    await openPanel();
    await send('hi');
    expect(
      await screen.findByText('I could not reach the backend. Try again in a moment.')
    ).toBeVisible();
    await send('again');
    expect(await screen.findByText('Recovered.')).toBeVisible();
  });

  it('shows the retry message on a network error', async () => {
    await render({ 'POST /api/chat': () => new Error('Network Error') });
    await openPanel();
    await send('hi');
    expect(
      await screen.findByText('I could not reach the backend. Try again in a moment.')
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  });
});

describe('Nexus conversations', () => {
  const history = () => userEvent.click(screen.getByRole('button', { name: 'Conversations' }));

  it('titles a conversation from its first message', async () => {
    await render();
    await openPanel();
    await send('Short question');
    await screen.findByText('Answer one.');
    await history();
    expect(screen.getByText('Short question', { selector: 'b' })).toBeVisible();
  });

  it('truncates long titles to 36 characters plus an ellipsis', async () => {
    const long = 'abcdefghij'.repeat(5);
    await render();
    await openPanel();
    await send(long);
    await screen.findByText('Answer one.');
    await history();
    expect(screen.getByText(`${long.slice(0, 36)}…`, { selector: 'b' })).toBeVisible();
  });

  it('does not add an ellipsis at exactly 36 characters, and keeps the first title', async () => {
    const exact = 'x'.repeat(36);
    await render();
    await openPanel();
    await send(exact);
    await screen.findByText('Answer one.');
    await send('Another');
    await history();
    expect(screen.getByText(exact, { selector: 'b' })).toBeVisible();
  });

  it('starts a new conversation and switches back to the old one', async () => {
    await render();
    await openPanel();
    await send('Old topic');
    await screen.findByText('Answer one.');
    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }));
    expect(screen.queryByText('Old topic')).toBeNull();
    expect(screen.getByRole('button', { name: 'Give me a summary' })).toBeVisible();
    await history();
    expect(screen.getAllByText('New conversation', { selector: 'b' })).toHaveLength(1);
    await userEvent.click(screen.getByText('Old topic', { selector: 'b' }));
    expect(screen.getByText('Answer one.')).toBeVisible();
    expect(screen.getByText('Old topic')).toBeVisible();
  });

  it('deletes a conversation, and always keeps one', async () => {
    await render();
    await openPanel();
    await send('Doomed');
    await screen.findByText('Answer one.');
    await history();
    await userEvent.click(screen.getByRole('button', { name: 'Delete Doomed' }));
    expect(screen.queryByText('Doomed', { selector: 'b' })).toBeNull();
    expect(screen.getByText('New conversation', { selector: 'b' })).toBeVisible();
  });

  it('searches conversations by title and content', async () => {
    let n = 0;
    await render({
      'POST /api/chat': () => reply(n++ === 0 ? 'Zebra details.' : 'Other details.'),
    });
    await openPanel();
    await send('Alpha topic');
    await screen.findByText('Zebra details.');
    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }));
    await send('Beta topic');
    await screen.findByText('Other details.');
    await history();
    const search = screen.getByRole('textbox', { name: 'Search conversations' });
    await userEvent.type(search, 'alpha');
    expect(screen.getByText('Alpha topic', { selector: 'b' })).toBeVisible();
    expect(screen.queryByText('Beta topic', { selector: 'b' })).toBeNull();
    await userEvent.clear(search);
    await userEvent.type(search, 'zebra');
    expect(screen.getByText('Alpha topic', { selector: 'b' })).toBeVisible();
    expect(screen.queryByText('Beta topic', { selector: 'b' })).toBeNull();
    await userEvent.clear(search);
    await userEvent.type(search, 'nomatch');
    expect(screen.getByText('No conversations match.')).toBeVisible();
  });

  it('persists conversations across remounts', async () => {
    const first = await render();
    await openPanel();
    await send('Remember me');
    await screen.findByText('Answer one.');
    expect(saved().sessions[0].title).toBe('Remember me');
    first.unmount();
    await render();
    expect(await screen.findByText('Remember me')).toBeVisible();
    expect(screen.getByText('Answer one.')).toBeVisible();
  });

  it('uses the case page the user is on for each message', async () => {
    navigation.pathname = '/cases/case-1';
    const first = await render(CASE_ROUTE);
    await openPanel();
    await send('About this case');
    await screen.findByText('Answer one.');
    expect(lastBody().case_id).toBe('case-1');
    first.unmount();
    navigation.pathname = '/';
    await render(CASE_ROUTE);
    await send('Anything else?');
    await screen.findAllByText('Answer one.');
    expect(lastBody().case_id).toBeNull();
  });

  it('follows case navigation before the first message', async () => {
    navigation.pathname = '/cases/case-1';
    const first = await render(CASE_ROUTE);
    await openPanel();
    await findGreeting('focused on CASE-1');
    first.unmount();
    navigation.pathname = '/cases';
    await render();
    expect(await screen.findByText(/grounded in your data/)).not.toHaveTextContent('focused on');
  });

  it('has no case selector: every case stays available', async () => {
    navigation.pathname = '/cases/case-1';
    await render(CASE_ROUTE);
    await openPanel();
    await findGreeting('focused on CASE-1');
    expect(screen.queryByRole('button', { name: 'CASE-1 · Missing tender' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'All cases' })).toBeNull();
    await send('Compare with the other cases');
    await screen.findByText('Answer one.');
    expect(lastBody().case_id).toBe('case-1');
  });
});

describe('Nexus message tools', () => {
  it('copies a single answer', async () => {
    await render();
    await openPanel();
    await send('q');
    await screen.findByText('Answer one.');
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect(writeText).toHaveBeenCalledWith('Answer one.');
  });

  it('copies the whole conversation as Markdown', async () => {
    await render();
    await openPanel();
    await send('My question');
    await screen.findByText('Answer one.');
    await userEvent.click(screen.getByRole('button', { name: 'Copy conversation' }));
    expect(writeText).toHaveBeenCalledTimes(1);
    const out = writeText.mock.calls[0][0] as string;
    expect(out).toContain('### You');
    expect(out).toContain('My question');
    expect(out).toContain('### Nexus');
    expect(out).toContain('Answer one.');
  });

  it('regenerates the last answer without duplicating the question', async () => {
    let n = 0;
    await render({ 'POST /api/chat': () => reply(`Take ${++n}.`) });
    await openPanel();
    await send('Ask once');
    await screen.findByText('Take 1.');
    await userEvent.click(screen.getByRole('button', { name: 'Regenerate' }));
    expect(await screen.findByText('Take 2.')).toBeVisible();
    expect(screen.queryByText('Take 1.')).toBeNull();
    expect(screen.getAllByText('Ask once')).toHaveLength(1);
    expect(calls('post', '/api/chat')).toHaveLength(2);
    expect(lastBody().message).toBe('Ask once');
  });

  it('toggles helpful and not helpful feedback and persists it', async () => {
    await render();
    await openPanel();
    await send('q');
    await screen.findByText('Answer one.');
    const up = screen.getByRole('button', { name: 'Helpful' });
    const down = screen.getByRole('button', { name: 'Not helpful' });
    await userEvent.click(up);
    expect(up).toHaveClass('on');
    expect(Object.values(JSON.parse(localStorage.getItem('nimbus_feedback')!))).toEqual(['up']);
    await userEvent.click(down);
    expect(down).toHaveClass('on');
    expect(up).not.toHaveClass('on');
    await userEvent.click(down);
    expect(down).not.toHaveClass('on');
  });

  it('has no copy or rating tools on the greeting', async () => {
    await render();
    await openPanel();
    expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Helpful' })).toBeNull();
  });
});

describe('Nexus proposed actions', () => {
  const withActions = (actions: unknown[], extra: Routes = {}) =>
    render({
      'POST /api/chat': reply('Proposals.', { proposed_actions: actions }),
      ...extra,
    });

  it('shows label and description and posts nothing until Approve', async () => {
    await withActions([action('a')]);
    await openPanel();
    await send('go');
    expect(await screen.findByText('Label a')).toBeVisible();
    expect(screen.getByText('Description a')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeVisible();
    expect(calls('post', '/api/do/a')).toHaveLength(0);
  });

  it('runs once on Approve, shows Running then Done with a case link', async () => {
    const gate = deferred();
    await withActions([action('a')], { 'POST /api/do/a': () => gate.promise.then(() => ({})) });
    await openPanel();
    await send('go');
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(screen.getByText('Running…')).toBeVisible();
    gate.resolve(null);
    expect(await screen.findByText(/Done\./)).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open the case' })).toHaveAttribute('href', '/cases/a');
    expect(calls('post', '/api/do/a')).toHaveLength(1);
    expect(calls('post', '/api/do/a')[0][1]).toEqual({});
  });

  it('does not double-post when Approve is double-clicked', async () => {
    const gate = deferred();
    await withActions([action('a')], { 'POST /api/do/a': () => gate.promise.then(() => ({})) });
    await openPanel();
    await send('go');
    await userEvent.dblClick(await screen.findByRole('button', { name: 'Approve' }));
    gate.resolve(null);
    await screen.findByText(/Done\./);
    expect(calls('post', '/api/do/a')).toHaveLength(1);
  });

  it('shows the server detail on failure and allows a retry', async () => {
    let n = 0;
    await withActions([action('a')], {
      'POST /api/do/a': () => (n++ === 0 ? apiFailure('Case is locked.', 409) : {}),
    });
    await openPanel();
    await send('go');
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Case is locked.');
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText(/Done\./)).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(calls('post', '/api/do/a')).toHaveLength(2);
  });

  it('falls back to a generic message when the failure has no detail', async () => {
    await withActions([action('a')], { 'POST /api/do/a': () => new Error('network') });
    await openPanel();
    await send('go');
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The action could not be completed.'
    );
  });

  it('declines with Not now and posts nothing', async () => {
    await withActions([action('a')]);
    await openPanel();
    await send('go');
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(screen.getByText('Declined. Nothing was run.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(calls('post', '/api/do/a')).toHaveLength(0);
  });

  it('keeps multiple actions independent', async () => {
    await withActions([action('a'), action('b')], { 'POST /api/do/a': {} });
    await openPanel();
    await send('go');
    await screen.findByText('Label b');
    const cardA = screen.getByText('Label a').closest('.as-action') as HTMLElement;
    const cardB = screen.getByText('Label b').closest('.as-action') as HTMLElement;
    await userEvent.click(within(cardA).getByRole('button', { name: 'Approve' }));
    expect(await within(cardA).findByText(/Done\./)).toBeVisible();
    expect(within(cardB).getByRole('button', { name: 'Approve' })).toBeVisible();
    await userEvent.click(within(cardB).getByRole('button', { name: 'Not now' }));
    expect(within(cardB).getByText(/Declined/)).toBeVisible();
    expect(within(cardA).getByText(/Done\./)).toBeVisible();
    expect(calls('post', '/api/do/b')).toHaveLength(0);
  });

  it('keeps action state when the panel is closed and reopened', async () => {
    await withActions([action('a'), action('b')], { 'POST /api/do/a': {} });
    await openPanel();
    await send('go');
    await userEvent.click((await screen.findAllByRole('button', { name: 'Approve' }))[0]);
    await screen.findByText(/Done\./);
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    await openPanel();
    expect(screen.getByText(/Done\./)).toBeVisible();
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1);
  });
});

describe('Nexus welcome text is temporary', () => {
  it('disappears once the conversation starts', async () => {
    await render();
    await openPanel();
    expect(screen.getByText(/grounded in your data/)).toBeVisible();
    await send('Summarize');
    await screen.findByText('Answer one.');
    expect(screen.queryByText(/grounded in your data/)).toBeNull();
  });
});

describe('Nexus deep dive', () => {
  it('shows how many parallel readers reviewed a broad question', async () => {
    await render({
      'POST /api/chat': { ...reply('Broad answer.'), source: 'llm', deep_dive: { readers: 3 } },
    });
    await openPanel();
    await send('Deep dive on all open cases');
    expect(await screen.findByText('Broad answer.')).toBeVisible();
    expect(screen.getByText('Deep dive · 3 readers')).toBeVisible();
  });

  it('shows no deep dive badge for an ordinary answer', async () => {
    await render();
    await openPanel();
    await send('Summarize');
    await screen.findByText('Answer one.');
    expect(screen.queryByText(/Deep dive/)).toBeNull();
  });
});
