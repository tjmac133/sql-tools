import React from 'react';

interface AppLogoProps {
  size?: number;
  className?: string;
}

/**
 * Brand icon for sql-tools:
 * Stacked database cylinder (DB management) + AI four-point spark (LLM intelligence) + emerald check badge (Safe review).
 */
export const AppLogo: React.FC<AppLogoProps> = ({ size = 26, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 64 64"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={`shrink-0 ${className}`}
    aria-label="sql-tools AI 数据库工作台"
  >
    <defs>
      <linearGradient id="st-bg" x1="6" y1="4" x2="58" y2="60" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#0f172a" />
        <stop offset="100%" stopColor="#082f49" />
      </linearGradient>
      <linearGradient id="st-db" x1="14" y1="16" x2="46" y2="52" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#38bdf8" />
        <stop offset="100%" stopColor="#0284c7" />
      </linearGradient>
      <linearGradient id="st-spark" x1="42" y1="8" x2="56" y2="24" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#fde047" />
        <stop offset="100%" stopColor="#38bdf8" />
      </linearGradient>
    </defs>

    {/* Rounded square backdrop */}
    <rect x="2" y="2" width="60" height="60" rx="14" fill="url(#st-bg)" stroke="#38bdf8" strokeOpacity="0.35" strokeWidth="1.5" />

    {/* Stacked database cylinder */}
    <ellipse cx="29" cy="21" rx="14" ry="5.2" fill="#7dd3fc" />
    <path
      d="M15 21V31C15 33.87 21.27 36.2 29 36.2C36.73 36.2 43 33.87 43 31V21C43 23.87 36.73 26.2 29 26.2C21.27 26.2 15 23.87 15 21Z"
      fill="url(#st-db)"
      fillOpacity="0.92"
    />
    <path
      d="M15 33V43C15 45.87 21.27 48.2 29 48.2C36.73 48.2 43 45.87 43 43V33C43 35.87 36.73 38.2 29 38.2C21.27 38.2 15 35.87 15 33Z"
      fill="url(#st-db)"
    />

    {/* AI four-point sparkle */}
    <path
      d="M49 9L51.1 14.9L57 17L51.1 19.1L49 25L46.9 19.1L41 17L46.9 14.9L49 9Z"
      fill="url(#st-spark)"
    />

    {/* Safe review emerald shield-check badge */}
    <circle cx="48" cy="46" r="8.5" fill="#064e3b" stroke="#34d399" strokeWidth="1.8" />
    <path d="M44.3 46.2L46.9 48.8L51.8 43.6" stroke="#6ee7b7" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
