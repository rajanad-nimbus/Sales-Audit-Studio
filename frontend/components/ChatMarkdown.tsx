import Link from 'next/link';
import type { ReactNode } from 'react';

/**
 * A small, safe Markdown renderer for chat answers. It builds React elements only (no HTML is ever
 * injected), so model or document text cannot add markup. Only links into the app are made clickable;
 * an outside address is shown as its plain label.
 *
 * Supported: headings, paragraphs with line breaks, bold, italic, strikethrough, inline code, fenced code
 * blocks, bulleted and numbered lists (nested by indentation), block quotes, tables, horizontal rules.
 */

const INLINE =
  /(\*\*(?:[^*]|\*(?!\*))+\*\*|__[^_]+__|~~[^~]+~~|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|\*[^*\s](?:[^*]*[^*\s])?\*|(?<![A-Za-z0-9])_[^_\s](?:[^_]*[^_\s])?_(?![A-Za-z0-9]))/g;

export function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  let m: RegExpExecArray | null;
  const re = new RegExp(INLINE.source, 'g');
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    const k = `${key}-${i}`;
    if (t.startsWith('**') || t.startsWith('__'))
      out.push(<strong key={k}>{inline(t.slice(2, -2), k)}</strong>);
    else if (t.startsWith('~~')) out.push(<del key={k}>{inline(t.slice(2, -2), k)}</del>);
    else if (t.startsWith('`')) out.push(<code key={k}>{t.slice(1, -1)}</code>);
    else if (t.startsWith('[')) {
      const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(t)!;
      out.push(
        /^\/(?!\/)/.test(link[2]) ? (
          <Link key={k} href={link[2]}>
            {link[1]}
          </Link>
        ) : (
          link[1]
        )
      );
    } else out.push(<em key={k}>{inline(t.slice(1, -1), k)}</em>);
    last = m.index + t.length;
    i++;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const splitRow = (line: string) =>
  line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, '|'));
const isSeparator = (line: string) =>
  line.includes('-') && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(line);
const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

interface ListNode {
  ordered: boolean;
  items: Array<{ text: string; children: ListNode[] }>;
}

function renderList(list: ListNode, key: string): ReactNode {
  const Tag = list.ordered ? 'ol' : 'ul';
  return (
    <Tag key={key}>
      {list.items.map((item, i) => (
        <li key={i}>
          {inline(item.text, `${key}-${i}`)}
          {item.children.map((child, j) => renderList(child, `${key}-${i}-${j}`))}
        </li>
      ))}
    </Tag>
  );
}

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;
  const key = () => `b${blocks.length}`;

  while (i < lines.length) {
    const line = lines[i].trimEnd();

    if (!line.trim()) {
      i++;
      continue;
    }

    const fence = /^\s*(```|~~~)\s*([\w-]*)\s*$/.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) body.push(lines[i++]);
      i++; // closing fence (or end of text)
      blocks.push(
        <pre key={key()}>
          <code>{body.join('\n')}</code>
        </pre>
      );
      continue;
    }

    const heading = /^(#{1,6})\s+(.*?)\s*#*$/.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length + 2, 6);
      const Tag = `h${level}` as 'h3' | 'h4' | 'h5' | 'h6';
      blocks.push(<Tag key={key()}>{inline(heading[2], key())}</Tag>);
      i++;
      continue;
    }

    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line) && !LIST_ITEM.test(line)) {
      blocks.push(<hr key={key()} />);
      i++;
      continue;
    }

    if (line.includes('|') && i + 1 < lines.length && isSeparator(lines[i + 1])) {
      const head = splitRow(line);
      const align = splitRow(lines[i + 1]).map((c) =>
        c.startsWith(':') && c.endsWith(':') ? 'center' : c.endsWith(':') ? 'right' : undefined
      );
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      const k = key();
      blocks.push(
        <div className="as-table" key={k}>
          <table>
            <thead>
              <tr>
                {head.map((c, j) => (
                  <th key={j} style={{ textAlign: align[j] }}>
                    {inline(c, `${k}h${j}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {head.map((_, j) => (
                    <td key={j} style={{ textAlign: align[j] }}>
                      {inline(r[j] ?? '', `${k}r${ri}c${j}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i]))
        quote.push(lines[i++].replace(/^\s*>\s?/, ''));
      blocks.push(
        <blockquote key={key()}>
          <Markdown text={quote.join('\n')} />
        </blockquote>
      );
      continue;
    }

    if (LIST_ITEM.test(line)) {
      const first = LIST_ITEM.exec(line)!;
      const root: ListNode = { ordered: /\d/.test(first[2]), items: [] };
      const baseIndent = first[1].replace(/\t/g, '  ').length;
      const stack: Array<{ indent: number; list: ListNode }> = [{ indent: baseIndent, list: root }];
      while (i < lines.length && LIST_ITEM.test(lines[i].trimEnd())) {
        const [, pad, marker, body] = LIST_ITEM.exec(lines[i].trimEnd())!;
        const indent = pad.replace(/\t/g, '  ').length;
        const ordered = /\d/.test(marker);
        while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
        let top = stack[stack.length - 1];
        if (indent > top.indent && top.list.items.length) {
          const child: ListNode = { ordered, items: [] };
          top.list.items[top.list.items.length - 1].children.push(child);
          top = { indent, list: child };
          stack.push(top);
        } else if (stack.length === 1 && root.items.length && root.ordered !== ordered) {
          break; // a different kind of list at the top level starts a new list
        }
        top.list.items.push({ text: body, children: [] });
        i++;
      }
      blocks.push(renderList(root, key()));
      continue;
    }

    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*(```|~~~|#{1,6}\s|>)/.test(lines[i]) &&
      !LIST_ITEM.test(lines[i].trimEnd()) &&
      !(lines[i].includes('|') && i + 1 < lines.length && isSeparator(lines[i + 1]))
    )
      para.push(lines[i++].trimEnd());
    const k = key();
    blocks.push(
      <p key={k}>
        {para.map((p, j) => (
          <span key={j}>
            {j > 0 && <br />}
            {inline(p, `${k}-${j}`)}
          </span>
        ))}
      </p>
    );
  }

  return <div className="as-md">{blocks}</div>;
}
