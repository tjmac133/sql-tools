import React, { useEffect } from 'react';

export interface ContextMenuItem {
  label?: string;
  danger?: boolean;
  divider?: boolean;
  disabled?: boolean;
  onClick?: () => void;
}

interface Props {
  x: number;
  y: number;
  items: ContextMenuItem[];
  onClose: () => void;
}

export const ContextMenu: React.FC<Props> = ({ x, y, items, onClose }) => {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onDown = () => onClose();
    window.addEventListener('keydown', onKey);
    window.addEventListener('click', onDown);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('click', onDown);
    };
  }, [onClose]);

  const left = Math.min(x, window.innerWidth - 220);
  const top = Math.min(y, window.innerHeight - Math.min(items.length * 32 + 16, 360));

  return (
    <div
      style={{ left, top }}
      onClick={(e) => e.stopPropagation()}
      onContextMenu={(e) => e.preventDefault()}
      className="fixed z-50 w-[210px] bg-slate-900 border border-slate-700 rounded-lg shadow-2xl py-1.5 text-xs select-none"
    >
      {items.map((item, idx) =>
        item.divider ? (
          <div key={idx} className="my-1 border-t border-slate-800" />
        ) : (
          <button
            key={idx}
            disabled={item.disabled}
            onClick={() => {
              onClose();
              item.onClick?.();
            }}
            className={`w-full text-left px-3 py-1.5 transition disabled:opacity-40 ${
              item.danger
                ? 'text-rose-300 hover:bg-rose-500/20 hover:text-rose-200'
                : 'text-slate-200 hover:bg-sky-600 hover:text-white'
            }`}
          >
            {item.label}
          </button>
        )
      )}
    </div>
  );
};
