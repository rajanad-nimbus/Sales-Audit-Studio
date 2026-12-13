'use client';

import { humanizeCodesInText } from '@/lib/humanize';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useLive } from '@/lib/sync';
import { useCanOpen } from '@/components/MeProvider';
import { api, AuditEvent } from '@/lib/api';

type Level = 'info' | 'success' | 'warning';
interface Note {
  id: string;
  title: string;
  body: string;
  level: Level;
  caseId: string | null;
  at: string;
}

/**
 * Only events that need a person to act become notifications.
 * Everything else in the Audit Trail (agent runs, chat runs, policy evaluations, routine
 * store day steps) stays there. Each message says what happened and what to do next, in one
 * line, without internal ids.
 */
const ACTIONABLE: Record<string, (e: AuditEvent) => [string, string, Level]> = {
  INVESTIGATION_COMPLETED: (e) => {
    const rec = /produced (.+?) recommendation/i.exec(e.action_description)?.[1];
    return [
      'Decision needed',
      rec ? `Recommended: ${humanizeCodesInText(rec)}.` : 'Approve or reject.',
      'warning',
    ];
  },
  VALIDATION_WAITING: () => [
    'Validation blocked',
    'No fresh evidence to verify the fix.',
    'warning',
  ],
  CASE_EVIDENCE_DEADLINE_ESCALATED: () => [
    'Evidence overdue',
    'Case escalated. Provide the evidence.',
    'warning',
  ],
  STORE_DAY_DEPENDENCY_RAISED: () => [
    'Store day blocked',
    'POS Day Close marker is missing.',
    'warning',
  ],
};

const toNote = (e: AuditEvent): Note | null => {
  const make = ACTIONABLE[e.event_type];
  if (!make) return null;
  const [title, body, level] = make(e);
  return { id: e.id, title, body, level, caseId: e.case_id, at: e.created_at };
};

const timeOf = (iso: string) => {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? 0 : t;
};

export const ago = (iso: string, now = Date.now()) => {
  const s = Math.max(0, Math.round((now - timeOf(iso)) / 1000));
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)}d ago`;
  return new Date(timeOf(iso)).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};

const SEEN = 'nimbus_notif_seen';
const READ = 'nimbus_notif_read';
const UNREAD = 'nimbus_notif_unread';
const MAX_KEPT = 200;

const loadList = (key: string): string[] => {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(saved) ? saved.filter((x) => typeof x === 'string') : [];
  } catch {
    return [];
  }
};
const saveList = (key: string, list: string[]) => {
  try {
    localStorage.setItem(key, JSON.stringify(list.slice(-MAX_KEPT)));
  } catch {
    /* ignore */
  }
};

/**
 * A note is unread when it arrived after the last "mark all read" and the
 * person has not opened it, or when they marked it unread again.
 */
export const isUnreadNote = (
  n: { id: string; at: string },
  seen: string,
  read: string[],
  forcedUnread: string[]
) => forcedUnread.includes(n.id) || (timeOf(n.at) > timeOf(seen) && !read.includes(n.id));

type View = 'all' | 'unread';

export function NotificationBell() {
  const router = useRouter();
  const canOpen = useCanOpen();
  const [notes, setNotes] = useState<Note[]>([]);
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<View>('all');
  const [seen, setSeen] = useState<string>('');
  const [read, setRead] = useState<string[]>([]);
  const [forced, setForced] = useState<string[]>([]);
  const [toasts, setToasts] = useState<Note[]>([]);
  const known = useRef<Set<string> | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let s = '';
    try {
      s = localStorage.getItem(SEEN) || '';
    } catch {
      /* ignore */
    }
    if (!s) {
      s = new Date().toISOString();
      try {
        localStorage.setItem(SEEN, s);
      } catch {
        /* ignore */
      }
    }
    setSeen(s);
    setRead(loadList(READ));
    setForced(loadList(UNREAD));
  }, []);

  const poll = useCallback(async () => {
    if (!canOpen('/audit')) return;
    try {
      const list = ((await api.get('/api/audit?limit=100')).data as AuditEvent[])
        .map(toNote)
        .filter((n): n is Note => n !== null)
        .slice(0, 30);
      setNotes(list);
      if (known.current === null) {
        known.current = new Set(list.map((n) => n.id));
        return;
      }
      const fresh = list.filter((n) => !known.current!.has(n.id));
      fresh.forEach((n) => known.current!.add(n.id));
      if (fresh.length) {
        setToasts((t) => [...fresh.slice(0, 3).reverse(), ...t].slice(0, 3));
        fresh
          .slice(0, 3)
          .forEach((n) => setTimeout(() => setToasts((t) => t.filter((x) => x.id !== n.id)), 6000));
      }
    } catch {
      /* offline: keep last list */
    }
  }, [canOpen]);

  useLive(poll, 10000);

  useEffect(() => {
    if (canOpen('/audit')) void poll();
  }, [canOpen, poll]);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  const isUnread = (n: Note) => isUnreadNote(n, seen, read, forced);
  const unread = notes.filter(isUnread).length;
  const markAll = () => {
    const now = new Date().toISOString();
    setSeen(now);
    setForced([]);
    saveList(UNREAD, []);
    try {
      localStorage.setItem(SEEN, now);
    } catch {
      /* ignore */
    }
  };
  const markRead = (id: string) => {
    if (forced.includes(id)) {
      const next = forced.filter((x) => x !== id);
      setForced(next);
      saveList(UNREAD, next);
    }
    if (!read.includes(id)) {
      const next = [...read, id].slice(-MAX_KEPT);
      setRead(next);
      saveList(READ, next);
    }
  };
  const markUnread = (id: string) => {
    const nextRead = read.filter((x) => x !== id);
    setRead(nextRead);
    saveList(READ, nextRead);
    if (!forced.includes(id)) {
      const next = [...forced, id];
      setForced(next);
      saveList(UNREAD, next);
    }
  };
  const go = (n: Note) => {
    markRead(n.id);
    setToasts((t) => t.filter((x) => x.id !== n.id));
    if (n.caseId && canOpen('/cases')) {
      setOpen(false);
      router.push(`/cases/${n.caseId}`);
    }
  };

  const fresh = notes.filter(isUnread);
  const earlier = notes.filter((n) => !isUnread(n));
  const sections: [string, Note[]][] =
    view === 'unread'
      ? [['', fresh]]
      : [
          ['New', fresh],
          ['Earlier', earlier],
        ];

  // Notifications are derived from the global Audit Trail endpoint. Do not poll it for roles
  // that cannot access that data, and keep an empty, misleading bell out of their workspace.
  if (!canOpen('/audit')) return null;

  const item = (n: Note) => {
    const u = isUnread(n);
    const linked = !!n.caseId && canOpen('/cases');
    return (
      <li key={n.id} className={`notif-item${u ? ' unread' : ' read'}`}>
        <button
          type="button"
          className="notif-main"
          onClick={() => go(n)}
          aria-label={`${u ? 'Unread: ' : ''}${n.title}. ${n.body}`}
        >
          <span className="notif-title">
            {n.level !== 'info' && <i className={`lvl ${n.level}`} aria-hidden="true" />}
            <b>{n.title}</b>
            <time dateTime={n.at} title={new Date(timeOf(n.at)).toLocaleString()}>
              {ago(n.at)}
            </time>
          </span>
          <small>{n.body}</small>
          {linked && <span className="notif-open">Open case</span>}
        </button>
        <button
          type="button"
          className="notif-toggle"
          onClick={() => (u ? markRead(n.id) : markUnread(n.id))}
          aria-label={u ? `Mark "${n.title}" as read` : `Mark "${n.title}" as unread`}
          title={u ? 'Mark as read' : 'Mark as unread'}
        >
          <span className={`notif-dot${u ? ' on' : ''}`} aria-hidden="true" />
        </button>
      </li>
    );
  };

  return (
    <>
      <div className="notif" ref={box}>
        <button
          className={`hdr-btn icon${open ? ' on' : ''}`}
          onClick={() => setOpen(!open)}
          aria-label={`Notifications${unread ? `, ${unread} unread` : ''}`}
          aria-expanded={open}
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M6 9a6 6 0 1 1 12 0c0 5 2 6 2 6H4s2-1 2-6ZM10 19a2 2 0 0 0 4 0" />
          </svg>
          {unread > 0 && <span className="notif-badge">{unread > 9 ? '9+' : unread}</span>}
        </button>
        {open && (
          <div className="notif-menu" role="dialog" aria-label="Notifications">
            <div className="notif-head">
              <b>Notifications</b>
              <button type="button" onClick={markAll} disabled={unread === 0}>
                Mark all as read
              </button>
            </div>
            <div className="notif-tabs" role="tablist">
              {(
                [
                  ['all', 'All'],
                  ['unread', unread ? `Unread (${unread})` : 'Unread'],
                ] as [View, string][]
              ).map(([v, label]) => (
                <button
                  key={v}
                  type="button"
                  role="tab"
                  aria-selected={view === v}
                  className={view === v ? 'on' : ''}
                  onClick={() => setView(v)}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="notif-list">
              {notes.length === 0 ? (
                <p className="notif-empty">
                  No activity yet. Items that need a decision or are blocked appear here.
                </p>
              ) : view === 'unread' && fresh.length === 0 ? (
                <p className="notif-empty">You are all caught up.</p>
              ) : (
                sections
                  .filter(([, list]) => list.length > 0)
                  .map(([label, list]) => (
                    <section key={label || 'list'} aria-label={label || 'Unread'}>
                      {label && <h4 className="notif-group">{label}</h4>}
                      <ul>{list.map(item)}</ul>
                    </section>
                  ))
              )}
            </div>
          </div>
        )}
      </div>
      <div className="toasts" aria-live="polite">
        {toasts.map((n) => (
          <button key={n.id} className={`toast ${n.level}`} onClick={() => go(n)}>
            <b>{n.title}</b>
            <small>{n.body}</small>
          </button>
        ))}
      </div>
    </>
  );
}
