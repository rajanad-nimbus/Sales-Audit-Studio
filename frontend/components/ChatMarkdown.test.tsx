import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Markdown } from './ChatMarkdown';

vi.mock('next/link', () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

const md = (text: string) => render(<Markdown text={text} />).container;

describe('Markdown inline', () => {
  it('renders bold, italic, strikethrough and code', () => {
    const c = md('**bold** and __also bold__, *italic* and _also italic_, ~~gone~~, `code`');
    expect(c.querySelectorAll('strong')).toHaveLength(2);
    expect(c.querySelectorAll('em')).toHaveLength(2);
    expect(c.querySelector('del')?.textContent).toBe('gone');
    expect(c.querySelector('code')?.textContent).toBe('code');
  });

  it('nests emphasis inside bold', () => {
    const c = md('**very *important* note**');
    expect(c.querySelector('strong em')?.textContent).toBe('important');
  });

  it('does not treat snake_case or a lone asterisk as emphasis', () => {
    const c = md('CASH_OVER_SHORT and 2 * 3 = 6 and a_b_c');
    expect(c.querySelector('em')).toBeNull();
    expect(c.textContent).toBe('CASH_OVER_SHORT and 2 * 3 = 6 and a_b_c');
  });

  it('keeps markdown characters inside code literal', () => {
    const c = md('use `**not bold**` here');
    expect(c.querySelector('strong')).toBeNull();
    expect(c.querySelector('code')?.textContent).toBe('**not bold**');
  });

  it('links into the app only', () => {
    md(
      '[case](/cases/9) [out](https://evil.example) [proto](//evil.example) [js](javascript:alert(1))'
    );
    expect(screen.getByRole('link', { name: 'case' })).toHaveAttribute('href', '/cases/9');
    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByText(/out/)).toBeVisible();
  });
});

describe('Markdown blocks', () => {
  it('renders headings as real headings', () => {
    md('# One\n## Two\n###### Six');
    expect(screen.getByRole('heading', { name: 'One', level: 3 })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Two', level: 4 })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Six', level: 6 })).toBeVisible();
  });

  it('keeps line breaks inside a paragraph and splits paragraphs on blank lines', () => {
    const c = md('line one\nline two\n\nsecond paragraph');
    expect(c.querySelectorAll('p')).toHaveLength(2);
    expect(c.querySelector('p br')).not.toBeNull();
  });

  it('renders bulleted and numbered lists', () => {
    md('- a\n- b\n\n1. one\n2. two');
    expect(screen.getAllByRole('list')).toHaveLength(2);
    expect(screen.getAllByRole('listitem')).toHaveLength(4);
  });

  it('accepts every bullet marker and a closing parenthesis for numbers', () => {
    md('* a\n+ b\n- c\n\n1) one\n2) two');
    expect(screen.getAllByRole('listitem')).toHaveLength(5);
  });

  it('nests lists by indentation', () => {
    md('- parent\n  - child one\n  - child two\n- next\n    1. deep');
    const lists = screen.getAllByRole('list');
    expect(lists.length).toBe(3);
    const parent = screen.getAllByRole('listitem')[0];
    expect(within(parent).getAllByRole('listitem')).toHaveLength(2);
  });

  it('starts a new list when the kind changes', () => {
    md('- bullet\n1. number');
    expect(screen.getAllByRole('list')).toHaveLength(2);
  });

  it('renders fenced code blocks literally, including markdown and angle brackets', () => {
    const c = md('before\n```sql\nSELECT **x** FROM <t>;\n  indented\n```\nafter');
    const pre = c.querySelector('pre');
    expect(pre?.textContent).toBe('SELECT **x** FROM <t>;\n  indented');
    expect(pre?.querySelector('strong')).toBeNull();
    expect(c.querySelectorAll('p')).toHaveLength(2);
  });

  it('closes an unterminated code fence at the end of the text', () => {
    const c = md('```\nopen forever');
    expect(c.querySelector('pre')?.textContent).toBe('open forever');
  });

  it('renders block quotes with markdown inside', () => {
    const c = md('> quoted **text**\n> second line');
    expect(c.querySelector('blockquote strong')?.textContent).toBe('text');
  });

  it('renders a horizontal rule but not a bullet line', () => {
    const c = md('above\n\n---\n\nbelow\n\n- item');
    expect(c.querySelectorAll('hr')).toHaveLength(1);
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
  });

  it('renders a table with header, alignment and inline markdown in cells', () => {
    md(
      '| Item | Amount | Note |\n|:--|--:|:-:|\n| Sales | 112.80 | **ok** |\n| Returns | -20.00 | `r` |\n\nafter'
    );
    const table = screen.getByRole('table');
    const headers = within(table).getAllByRole('columnheader');
    expect(headers.map((h) => h.textContent)).toEqual(['Item', 'Amount', 'Note']);
    expect(headers[1]).toHaveStyle({ textAlign: 'right' });
    expect(headers[2]).toHaveStyle({ textAlign: 'center' });
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(table).getByText('ok').tagName).toBe('STRONG');
    expect(screen.getByText('after')).toBeVisible();
  });

  it('pads short table rows and honours escaped pipes', () => {
    md('| a | b |\n|---|---|\n| only one |\n| x \\| y | z |');
    const cells = screen.getAllByRole('cell').map((c) => c.textContent);
    expect(cells).toEqual(['only one', '', 'x | y', 'z']);
  });

  it('does not mistake a line with a pipe for a table', () => {
    const c = md('use a | b to choose\n\nplain');
    expect(c.querySelector('table')).toBeNull();
  });
});

describe('Markdown safety and edges', () => {
  it('never injects HTML', () => {
    const c = md('<img src=x onerror=alert(1)> <script>alert(1)</script> **<b>x</b>**');
    expect(c.querySelector('img')).toBeNull();
    expect(c.querySelector('script')).toBeNull();
    expect(c.querySelector('b')).toBeNull();
    expect(c.textContent).toContain('<script>alert(1)</script>');
  });

  it('renders nothing for empty text and tolerates CRLF', () => {
    expect(md('').querySelectorAll('p,ul,ol,pre,table')).toHaveLength(0);
    const c = md('one\r\n\r\ntwo');
    expect(c.querySelectorAll('p')).toHaveLength(2);
  });

  it('renders a long mixed answer without losing any block', () => {
    const c = md(
      '**Answer**\n\n## Why\n- a\n- b\n\n| k | v |\n|---|---|\n| 1 | 2 |\n\n```\ncode\n```\n\n> note\n\n**Next:** go'
    );
    expect(c.querySelector('h4')).not.toBeNull();
    expect(c.querySelector('ul')).not.toBeNull();
    expect(c.querySelector('table')).not.toBeNull();
    expect(c.querySelector('pre')).not.toBeNull();
    expect(c.querySelector('blockquote')).not.toBeNull();
  });
});
