'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '@/lib/api';
import { useMe } from './MeProvider';
import { uiNavigationLabel } from '@/lib/ui-messages';

const PERSONAS = [
  ['finance', 'Finance'],
  ['it', 'IT Admin'],
  ['analyst', 'Sales Auditor'],
] as const;
const ROLE_LABEL: Record<string, string> = {
  analyst: 'Sales Auditor',
  finance: 'Finance',
  it: 'IT Admin',
  admin: 'Administrator',
};

export { useMe } from './MeProvider';

export function UserMenu() {
  const { me } = useMe();
  const tr = uiNavigationLabel;
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  const signedOut = me === null;
  const name =
    me === undefined
      ? '…'
      : signedOut
        ? tr('Signed out')
        : me!.name || me!.user || tr('Unknown user');
  const sub =
    me === undefined
      ? ''
      : signedOut
        ? 'Ontology Studio sign-in required'
        : me!.impersonating
          ? `${tr('Acting as')} ${tr(ROLE_LABEL[me!.role])}`
          : tr(ROLE_LABEL[me!.role] ?? me!.role);
  const canImpersonate = !signedOut && me !== undefined && me!.real_role === 'admin';
  const impersonate = (role: string | null) => {
    try {
      role
        ? localStorage.setItem('nimbus_impersonate', role)
        : localStorage.removeItem('nimbus_impersonate');
    } catch {
      /* ignore */
    }
    window.location.reload();
  };
  const initials =
    signedOut || me === undefined
      ? '?'
      : (
          name
            .split(/[\s._-]+/)
            .filter(Boolean)
            .slice(0, 2)
            .map((w) => w[0])
            .join('') || name.slice(0, 1)
        ).toUpperCase();

  const [signingOut, setSigningOut] = useState(false);
  const signOut = async () => {
    setSigningOut(true);
    // Ends the Ontology Studio session cookie (shared by both apps), then clears what this browser remembers.
    try {
      await api.post('/api/auth/logout');
    } catch {
      /* already signed out, or the service is down: still leave */
    }
    try {
      ['nimbus_impersonate', 'nimbus_next', 'nimbus_token'].forEach((k) => {
        localStorage.removeItem(k);
        sessionStorage.removeItem(k);
      });
    } catch {
      /* ignore */
    }
    window.location.assign('/login?signedout=1');
  };

  return (
    <div className="user-menu" ref={box}>
      <button
        className="user-chip"
        onClick={() => setOpen(!open)}
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <span className="user-avatar">{initials}</span>
        <span className="user-chip-text">
          <b>{name}</b>
          <small>{sub}</small>
        </span>
      </button>
      {open && (
        <div className="user-pop" role="menu">
          <div className="user-pop-head">
            <span className="user-avatar">{initials}</span>
            <div>
              <b>{name}</b>
              <small>
                {signedOut
                  ? 'Sign in through Ontology Studio'
                  : `${me!.user ?? ''}${me!.user ? ' · ' : ''}${tr(ROLE_LABEL[me!.role] ?? me!.role)}`}
              </small>
            </div>
          </div>
          {canImpersonate && (
            <div className="user-pop-imp">
              <small>Impersonate</small>
              {PERSONAS.map(([key, label]) => (
                <button
                  key={key}
                  className={me!.role === key ? 'on' : ''}
                  onClick={() => impersonate(key)}
                >
                  {tr(label)}
                </button>
              ))}
              {me!.impersonating && (
                <button onClick={() => impersonate(null)}>{tr('Stop impersonating')}</button>
              )}
            </div>
          )}
          {!signedOut && me !== undefined && (
            <Link href="/user-guide" className="user-pop-link" onClick={() => setOpen(false)}>
              {tr('User Guide')}
            </Link>
          )}
          {!signedOut && (
            <Link href="/preferences" className="user-pop-link" onClick={() => setOpen(false)}>
              {tr('My preferences')}
            </Link>
          )}
          <Link href="/settings" className="user-pop-link" onClick={() => setOpen(false)}>
            {tr('Admin')}
          </Link>
          {signedOut ? (
            <Link href="/login" className="user-pop-link" onClick={() => setOpen(false)}>
              {tr('Sign in')}
            </Link>
          ) : (
            <button className="user-pop-out" onClick={signOut} disabled={signingOut}>
              {signingOut ? tr('Signing out…') : tr('Sign out')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
