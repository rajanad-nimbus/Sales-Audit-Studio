'use client';

/**
 * Sales Audit Studio emblem: a flat navy audit shield with ledger lines and a
 * white verification check. Navy only, per the brand theme, so it reads on
 * light surfaces.
 */
export function Logo({
  size = 20,
  title,
  className,
}: {
  size?: number;
  title?: string;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <path
        d="M16 2.5L27.5 7.5V16.5C27.5 22.6 22.8 27.4 16 29.5C9.2 27.4 4.5 22.6 4.5 16.5V7.5L16 2.5Z"
        fill="#0f2454"
      />
      <path
        d="M16 5L25 8.9V16.4C25 21.2 21.4 25 16 26.9C10.6 25 7 21.2 7 16.4V8.9L16 5Z"
        fill="#1e3a8a"
      />
      <path
        d="M11 10.5H21"
        stroke="#fff"
        strokeOpacity="0.55"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path
        d="M11 14H16"
        stroke="#fff"
        strokeOpacity="0.35"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path
        d="M10.5 17.8L14.3 21.5L22 12.8"
        stroke="#fff"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
