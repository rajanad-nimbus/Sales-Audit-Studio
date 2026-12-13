'use client';

import { useEffect, useRef, type ReactNode } from 'react';

/** The pop-up shell used across the User Guide: navy header, scrolling body and an optional footer. */
export function GuideDialog({
  kicker,
  title,
  subtitle,
  onClose,
  footer,
  children,
}: {
  kicker?: string;
  title: string;
  subtitle?: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element || element.open) return;
    if (typeof element.showModal === 'function') element.showModal();
    else element.setAttribute('open', '');
  }, []);

  useEffect(() => {
    body.current?.scrollTo?.({ top: 0 });
  }, [title]);

  return (
    <dialog
      ref={ref}
      className="guide-dialog"
      aria-labelledby="guide-dialog-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === ref.current) onClose();
      }}
    >
      <header className="guide-dialog-head">
        <div>
          {kicker && <span className="guide-kicker">{kicker}</span>}
          <h3 id="guide-dialog-title">{title}</h3>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button type="button" className="guide-dialog-close" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </header>
      <div className="guide-dialog-body" ref={body}>
        {children}
      </div>
      {footer && <footer className="guide-dialog-foot">{footer}</footer>}
    </dialog>
  );
}
