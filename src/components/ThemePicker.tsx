import React, { useEffect, useRef, useState } from 'react';
import { Check, Moon, Palette, Sun } from 'lucide-react';
import { THEMES, type ThemeDefinition, type ThemeId } from '../lib/themes';
import { IconButton } from './IconButton';

interface ThemePickerProps {
  themeId: ThemeId;
  onChangeTheme: (id: ThemeId) => void;
}

export const ThemePicker: React.FC<ThemePickerProps> = ({ themeId, onChangeTheme }) => {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const warmThemes = THEMES.filter((t) => t.group === 'warm');
  const classicThemes = THEMES.filter((t) => t.group === 'classic');

  const renderItem = (t: ThemeDefinition) => {
    const active = t.id === themeId;
    return (
      <button
        key={t.id}
        type="button"
        onClick={() => {
          onChangeTheme(t.id);
          setOpen(false);
        }}
        className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-left transition border ${
          active
            ? 'bg-sky-600/15 border-sky-500/60'
            : 'border-transparent hover:bg-slate-800/70'
        }`}
      >
        {/* 3-tone swatch preview */}
        <span
          className="w-8 h-6 rounded-md border border-slate-700 shrink-0 flex overflow-hidden shadow-sm"
          aria-hidden="true"
        >
          <span className="flex-1" style={{ backgroundColor: t.swatches[0] }} />
          <span className="flex-1" style={{ backgroundColor: t.swatches[1] }} />
          <span className="w-2.5" style={{ backgroundColor: t.swatches[2] }} />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-medium text-slate-100 truncate">{t.name}</span>
            {t.mode === 'light' ? (
              <Sun className="w-3 h-3 text-amber-400 shrink-0" />
            ) : (
              <Moon className="w-3 h-3 text-sky-400 shrink-0" />
            )}
          </div>
          <div className="text-[10px] text-slate-400 truncate mt-0.5">{t.description}</div>
        </div>

        {active && <Check className="w-3.5 h-3.5 text-sky-400 shrink-0" />}
      </button>
    );
  };

  return (
    <div ref={containerRef} className="relative">
      <IconButton
        tooltip="切换界面主题"
        tooltipAlign="right"
        onClick={() => setOpen((v) => !v)}
        className={`p-2 rounded-md border ${
          open
            ? 'bg-sky-600/25 border-sky-500/50 text-sky-200'
            : 'border-slate-700 hover:bg-slate-800 text-slate-300 hover:text-white'
        }`}
      >
        <Palette className="w-4 h-4" />
      </IconButton>

      {open && (
        <div className="absolute right-0 top-full mt-2 z-50 w-72 rounded-xl bg-slate-900 border border-slate-700 shadow-2xl p-2 space-y-2">
          <div className="px-2 pt-1 pb-1.5 border-b border-slate-800 flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-100">外观主题</span>
            <span className="text-[10px] text-slate-400">高对比度护眼配色</span>
          </div>

          <div className="space-y-1">
            <div className="px-2 text-[10px] font-semibold text-slate-400">暖色主题</div>
            {warmThemes.map(renderItem)}
          </div>

          <div className="space-y-1 pt-1 border-t border-slate-800">
            <div className="px-2 text-[10px] font-semibold text-slate-400">护眼与经典主题</div>
            {classicThemes.map(renderItem)}
          </div>
        </div>
      )}
    </div>
  );
};
