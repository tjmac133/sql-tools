import React from 'react';

interface IconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  tooltip: string;
  tooltipAlign?: 'center' | 'left' | 'right';
  badge?: number;
  children: React.ReactNode;
}

/**
 * Compact icon-only button with an instant styled hover tooltip + native title/aria-label.
 */
export const IconButton: React.FC<IconButtonProps> = ({
  tooltip,
  tooltipAlign = 'center',
  badge,
  className = '',
  children,
  ...rest
}) => {
  const alignCls =
    tooltipAlign === 'left'
      ? 'left-0'
      : tooltipAlign === 'right'
      ? 'right-0'
      : 'left-1/2 -translate-x-1/2';

  return (
    <span className="relative inline-flex group/tip">
      <button
        type="button"
        title={tooltip}
        aria-label={tooltip}
        className={`relative inline-flex items-center justify-center transition ${className}`}
        {...rest}
      >
        {children}
        {badge !== undefined && badge > 0 && (
          <span className="absolute -top-1 -right-1 min-w-[15px] h-[15px] px-1 rounded-full bg-amber-500 text-slate-950 text-[9px] font-bold flex items-center justify-center leading-none">
            {badge > 99 ? '99+' : badge}
          </span>
        )}
      </button>
      <span
        role="tooltip"
        className={`pointer-events-none opacity-0 group-hover/tip:opacity-100 transition-opacity duration-150 absolute top-full mt-1.5 ${alignCls} z-50 px-2 py-1 rounded-md bg-slate-950 border border-slate-700 text-[11px] text-slate-100 whitespace-nowrap shadow-xl`}
      >
        {tooltip}
      </span>
    </span>
  );
};
