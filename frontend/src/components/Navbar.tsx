import React from 'react';

export function BrandMark() {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <rect x="2" y="2" width="20" height="20" rx="5" fill="#1b3b6f" />
      <circle cx="11" cy="11" r="4.25" stroke="#f7f5f0" strokeWidth="1.9" />
      <path
        d="M14.3 14.3L17.5 17.5"
        stroke="#f7f5f0"
        strokeWidth="1.9"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function Navbar() {
  return (
    <header className="sticky top-0 z-40 border-b border-[var(--color-line)]/80 bg-[var(--color-paper)]/92 backdrop-blur-md">
      <div className="mx-auto flex h-[54px] w-full max-w-[920px] items-center justify-between px-5 md:px-6">
        <a
          href="#top"
          className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-[var(--color-ink)] transition-opacity hover:opacity-75"
        >
          <BrandMark />
          <span className="font-display text-[1.28rem] font-bold leading-none" dir="ltr">
            MiAni
          </span>
        </a>

        <a
          href="#how"
          className="shrink-0 whitespace-nowrap text-[0.88rem] font-medium text-[var(--color-ink-muted)] transition-colors hover:text-[var(--color-ink)]"
        >
          איך זה עובד
        </a>
      </div>
    </header>
  );
}
