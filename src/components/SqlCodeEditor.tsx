import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { AutocompleteMeta } from '../lib/types';

const SQL_KEYWORDS = [
  'SELECT', 'FROM', 'WHERE', 'JOIN', 'LEFT JOIN', 'INNER JOIN', 'RIGHT JOIN', 'ON', 'GROUP BY', 'ORDER BY',
  'HAVING', 'LIMIT', 'OFFSET', 'WITH', 'AS', 'AND', 'OR', 'NOT', 'IN', 'IS NULL', 'IS NOT NULL', 'LIKE',
  'BETWEEN', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'UNION', 'UNION ALL', 'DISTINCT', 'COUNT(*)', 'SUM(', 'AVG(',
  'MIN(', 'MAX(', 'ROUND(', 'COALESCE(', 'UPDATE', 'SET', 'DELETE FROM', 'INSERT INTO', 'VALUES',
  'ALTER TABLE', 'CREATE INDEX', 'DESC', 'ASC',
];

const SQL_KEYWORD_SET = new Set([
  'SELECT', 'FROM', 'WHERE', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'ON', 'GROUP', 'BY', 'ORDER',
  'HAVING', 'LIMIT', 'OFFSET', 'WITH', 'AS', 'AND', 'OR', 'NOT', 'IN', 'IS', 'NULL', 'LIKE',
  'BETWEEN', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'UNION', 'ALL', 'DISTINCT', 'COUNT',
  'SUM', 'AVG', 'MIN', 'MAX', 'ROUND', 'COALESCE', 'UPDATE', 'SET', 'DELETE', 'INSERT',
  'INTO', 'VALUES', 'ALTER', 'TABLE', 'DROP', 'TRUNCATE', 'CREATE', 'INDEX', 'VIEW', 'DESC', 'ASC',
]);

interface SuggestItem {
  label: string;
  insertText: string;
  kind: 'table' | 'column' | 'keyword';
  meta?: string;
}

function highlightSqlLine(line: string): React.ReactNode[] {
  const parts = line.split(/('[^']*'|`[^`]*`|"[^"]*"|--.*$|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)/g);
  return parts.map((p, idx) => {
    if (!p) return null;
    if (p.startsWith('--')) return <span key={idx} className="sql-highlight-comment">{p}</span>;
    if (p.startsWith("'") || p.startsWith('"') || p.startsWith('`')) return <span key={idx} className="sql-highlight-string">{p}</span>;
    if (/^\d+(?:\.\d+)?$/.test(p)) return <span key={idx} className="sql-highlight-number">{p}</span>;
    if (SQL_KEYWORD_SET.has(p.toUpperCase())) return <span key={idx} className="sql-highlight-keyword">{p}</span>;
    return <React.Fragment key={idx}>{p}</React.Fragment>;
  });
}

function extractTableAliases(sql: string): Record<string, string> {
  const map: Record<string, string> = {};
  const re = /\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:[`"]?[A-Za-z_][A-Za-z0-9_]*[`"]?\.)?[`"]?([A-Za-z_][A-Za-z0-9_]*)[`"]?(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(sql)) !== null) {
    const tbl = m[1].toLowerCase();
    map[tbl] = tbl;
    const alias = m[2];
    if (alias && !SQL_KEYWORD_SET.has(alias.toUpperCase())) {
      map[alias.toLowerCase()] = tbl;
    }
  }
  return map;
}

function rankMatch(candidate: string, query: string): number {
  if (!query) return 1;
  const low = candidate.toLowerCase();
  if (low === query) return 0; // exact match already typed
  if (low.startsWith(query)) return 3;
  if (low.includes(query)) return 2;
  return 0;
}

interface SqlCodeEditorProps {
  value: string;
  onChange: (val: string) => void;
  onRun?: (selectedOrFull: string) => void;
  autocompleteMeta?: AutocompleteMeta | null;
  height?: string;
}

export const SqlCodeEditor: React.FC<SqlCodeEditorProps> = ({
  value,
  onChange,
  onRun,
  autocompleteMeta,
  height = '220px',
}) => {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const preRef = useRef<HTMLPreElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [showSuggest, setShowSuggest] = useState(false);
  const [manualTrigger, setManualTrigger] = useState(false);
  const [cursorPos, setCursorPos] = useState(0);
  const [selectedIdx, setSelectedIdx] = useState(0);

  const lines = useMemo(() => value.split('\n'), [value]);

  const { suggestions, replaceTokenLen } = useMemo<{ suggestions: SuggestItem[]; replaceTokenLen: number }>(() => {
    const pos = Math.min(cursorPos, value.length);
    const prefix = value.slice(0, pos);
    const tables = autocompleteMeta?.tables || [];
    const tableByLow = new Map(tables.map((t) => [t.name.toLowerCase(), t]));
    const aliases = extractTableAliases(value);

    // 1. Check `table_or_alias.col_prefix` completion
    const dotMatch = prefix.match(/([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z0-9_]*)$/);
    if (dotMatch) {
      const qual = dotMatch[1].toLowerCase();
      const colPrefix = dotMatch[2].toLowerCase();
      const realTblName = aliases[qual] || qual;
      const tbl = tableByLow.get(realTblName);
      if (tbl) {
        const ranked = tbl.columns
          .map((c) => ({ c, score: colPrefix ? rankMatch(c.name, colPrefix) : 3 }))
          .filter((x) => x.score > 0)
          .sort((a, b) => b.score - a.score || a.c.name.localeCompare(b.c.name))
          .slice(0, 20);
        const items: SuggestItem[] = ranked.map(({ c }) => ({
          label: c.name,
          insertText: c.name,
          kind: 'column',
          meta: `${c.data_type}${c.primary_key ? ' [PK]' : c.indexed ? ' [IDX]' : ''}`,
        }));
        return { suggestions: items, replaceTokenLen: dotMatch[2].length };
      }
    }

    // 2. Context-aware & word completion
    const wordMatch = prefix.match(/([A-Za-z_][A-Za-z0-9_]*)$/);
    const word = wordMatch ? wordMatch[1].toLowerCase() : '';
    const afterTableClause = /\b(?:FROM|JOIN|UPDATE|INTO)\s+[A-Za-z0-9_]*$/i.test(prefix);
    const afterColumnClause = /(?:\b(?:SELECT|WHERE|AND|OR|ON|SET|BY|HAVING)\s+|,\s*)[A-Za-z0-9_]*$/i.test(prefix);

    if (!wordMatch && !afterTableClause && !afterColumnClause && !manualTrigger) {
      return { suggestions: [], replaceTokenLen: 0 };
    }

    // After FROM / JOIN / UPDATE / INTO -> prioritize tables
    if (afterTableClause) {
      const rankedTables = tables
        .map((t) => ({ t, score: word ? rankMatch(t.name, word) : 3 }))
        .filter((x) => x.score > 0)
        .sort((a, b) => b.score - a.score || a.t.name.localeCompare(b.t.name))
        .slice(0, 15);
      return {
        suggestions: rankedTables.map(({ t }) => ({
          label: t.name,
          insertText: t.name,
          kind: 'table',
          meta: `${t.columns.length}列${t.row_count != null ? ` · ${t.row_count}行` : ''}`,
        })),
        replaceTokenLen: word.length,
      };
    }

    const items: Array<{ item: SuggestItem; score: number }> = [];
    const seen = new Set<string>();
    const pushUnique = (item: SuggestItem, score: number) => {
      const key = `${item.kind}:${item.label.toLowerCase()}`;
      if (seen.has(key)) return;
      seen.add(key);
      items.push({ item, score });
    };

    // Columns from tables referenced in this SQL
    const activeTables = Array.from(new Set(Object.values(aliases)));
    for (const tn of activeTables) {
      const tbl = tableByLow.get(tn);
      if (!tbl) continue;
      for (const c of tbl.columns) {
        const s = word ? rankMatch(c.name, word) : afterColumnClause || manualTrigger ? 3 : 0;
        if (s > 0) {
          pushUnique(
            {
              label: c.name,
              insertText: c.name,
              kind: 'column',
              meta: `${tbl.name}.${c.data_type}${c.primary_key ? ' [PK]' : c.indexed ? ' [IDX]' : ''}`,
            },
            s + 2 // boost active table columns
          );
        }
      }
    }

    // Matching tables (prefix + substring)
    for (const t of tables) {
      const s = word ? rankMatch(t.name, word) : manualTrigger ? 2 : 0;
      if (s > 0) {
        pushUnique(
          {
            label: t.name,
            insertText: t.name,
            kind: 'table',
            meta: `表 · ${t.columns.length}列${t.row_count != null ? ` · ${t.row_count}行` : ''}`,
          },
          s + 1
        );
      }
    }

    // Matching SQL keywords
    for (const kw of SQL_KEYWORDS) {
      const s = word ? rankMatch(kw, word) : manualTrigger ? 1 : 0;
      if (s > 0) {
        pushUnique({ label: kw, insertText: kw, kind: 'keyword', meta: 'SQL' }, s);
      }
    }

    items.sort((a, b) => b.score - a.score || a.item.label.localeCompare(b.item.label));
    return {
      suggestions: items.slice(0, 15).map((x) => x.item),
      replaceTokenLen: word.length,
    };
  }, [value, cursorPos, autocompleteMeta, manualTrigger]);

  useEffect(() => {
    if (selectedIdx >= suggestions.length && suggestions.length > 0) {
      setSelectedIdx(0);
    }
  }, [suggestions.length, selectedIdx]);

  useEffect(() => {
    if (!showSuggest || !listRef.current) return;
    const container = listRef.current;
    const activeBtn = container.querySelector(`[data-suggest-idx="${selectedIdx}"]`) as HTMLElement | null;
    if (activeBtn) {
      const top = activeBtn.offsetTop;
      const bottom = top + activeBtn.offsetHeight;
      if (top < container.scrollTop) container.scrollTop = top;
      else if (bottom > container.scrollTop + container.clientHeight) container.scrollTop = bottom - container.clientHeight;
    }
  }, [selectedIdx, showSuggest]);

  const applySuggestion = (item: SuggestItem) => {
    const el = textareaRef.current;
    if (!el) return;
    const pos = el.selectionStart;
    const start = pos - replaceTokenLen;
    const nextVal = value.slice(0, start) + item.insertText + value.slice(pos);
    onChange(nextVal);
    setShowSuggest(false);
    setManualTrigger(false);
    setSelectedIdx(0);
    const nextPos = start + item.insertText.length;
    setCursorPos(nextPos);
    requestAnimationFrame(() => {
      el.focus();
      el.selectionStart = el.selectionEnd = nextPos;
    });
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      setShowSuggest(false);
      setManualTrigger(false);
      if (!onRun) return;
      const el = textareaRef.current;
      const selected = el && el.selectionStart !== el.selectionEnd ? value.slice(el.selectionStart, el.selectionEnd) : value;
      onRun(selected.trim() || value.trim());
      return;
    }

    // Manual autocomplete trigger: Ctrl+Space or Alt+Space
    if ((e.ctrlKey || e.altKey) && e.code === 'Space') {
      e.preventDefault();
      const el = textareaRef.current;
      if (el) setCursorPos(el.selectionStart);
      setManualTrigger(true);
      setShowSuggest(true);
      setSelectedIdx(0);
      return;
    }

    if (showSuggest && suggestions.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIdx((i) => (i + 1) % suggestions.length);
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIdx((i) => (i - 1 + suggestions.length) % suggestions.length);
        return;
      }
      if (e.key === 'Tab' || e.key === 'Enter') {
        e.preventDefault();
        applySuggestion(suggestions[Math.min(selectedIdx, suggestions.length - 1)]);
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setShowSuggest(false);
        setManualTrigger(false);
        return;
      }
    }

    if (e.key === 'Tab') {
      e.preventDefault();
      const el = textareaRef.current;
      if (!el) return;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      onChange(value.slice(0, start) + '  ' + value.slice(end));
      requestAnimationFrame(() => {
        el.selectionStart = el.selectionEnd = start + 2;
        setCursorPos(start + 2);
      });
    }
  };

  const syncScroll = () => {
    if (preRef.current && textareaRef.current) {
      preRef.current.scrollTop = textareaRef.current.scrollTop;
      preRef.current.scrollLeft = textareaRef.current.scrollLeft;
    }
  };

  return (
    <div className="relative">
      <div
        className="relative flex bg-slate-950 border border-slate-800 rounded-md overflow-hidden font-mono text-[13px] leading-[1.6]"
        style={{ height }}
      >
        {/* Line numbers */}
        <div className="select-none bg-slate-900/70 text-slate-600 text-right px-2.5 py-2.5 border-r border-slate-800 min-w-[40px] overflow-hidden">
          {lines.map((_, i) => (
            <div key={i}>{i + 1}</div>
          ))}
        </div>

        {/* Layered syntax highlight + transparent textarea */}
        <div className="relative flex-1 overflow-hidden">
          <pre
            ref={preRef}
            aria-hidden="true"
            className="absolute inset-0 m-0 p-2.5 pointer-events-none whitespace-pre overflow-auto text-slate-200"
          >
            {lines.map((line, i) => (
              <div key={i}>{line ? highlightSqlLine(line) : '\u00A0'}</div>
            ))}
          </pre>
          <textarea
            ref={textareaRef}
            value={value}
            onChange={(e) => {
              onChange(e.target.value);
              setCursorPos(e.target.selectionStart);
              setSelectedIdx(0);
              setManualTrigger(false);
              setShowSuggest(true);
            }}
            onClick={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart)}
            onKeyUp={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart)}
            onScroll={syncScroll}
            onKeyDown={handleKeyDown}
            onBlur={() =>
              setTimeout(() => {
                setShowSuggest(false);
                setManualTrigger(false);
              }, 200)
            }
            spellCheck={false}
            className="relative w-full h-full m-0 p-2.5 bg-transparent text-transparent caret-sky-400 resize-none outline-none whitespace-pre overflow-auto"
            placeholder="输入 SQL / JSON / Redis 脚本（支持关键字、表名、表别名.字段 智能补全，Ctrl+Space 手动唤起，Cmd/Ctrl+Enter 执行）..."
          />
        </div>
      </div>

      {/* Floating Autocomplete Dropdown anchored cleanly below editor so it never clips or obscures typed SQL */}
      {showSuggest && suggestions.length > 0 && (
        <div
          ref={listRef}
          className="absolute top-full left-10 mt-1 z-50 w-[390px] max-h-[240px] overflow-y-auto bg-slate-900 border border-sky-500/40 rounded-md p-1 shadow-2xl"
        >
          <div className="px-2 py-1 text-[10px] text-slate-400 border-b border-slate-800 flex justify-between sticky top-0 bg-slate-900">
            <span>智能补全 (↑↓ 选择 · Tab/Enter 采纳 · Esc 关闭)</span>
            <span className="text-sky-400">{suggestions.length} 项</span>
          </div>
          {suggestions.map((s, idx) => (
            <button
              key={`${s.kind}-${s.label}-${idx}`}
              data-suggest-idx={idx}
              type="button"
              onMouseDown={(e) => {
                e.preventDefault();
                applySuggestion(s);
              }}
              className={`w-full flex items-center justify-between gap-2 px-2 py-1.5 text-left rounded text-[11px] transition ${
                idx === selectedIdx ? 'bg-sky-600 text-white' : 'text-slate-200 hover:bg-slate-800'
              }`}
            >
              <div className="flex items-center gap-1.5 min-w-0">
                <span
                  className={`px-1 rounded text-[9px] font-semibold shrink-0 ${
                    s.kind === 'column'
                      ? 'bg-emerald-500/20 text-emerald-300'
                      : s.kind === 'table'
                      ? 'bg-amber-500/20 text-amber-300'
                      : 'bg-sky-500/20 text-sky-300'
                  }`}
                >
                  {s.kind === 'column' ? '列' : s.kind === 'table' ? '表' : 'KW'}
                </span>
                <span className="truncate font-mono">{s.label}</span>
              </div>
              {s.meta && (
                <span className={`text-[10px] truncate shrink-0 max-w-[160px] ${idx === selectedIdx ? 'text-sky-100' : 'text-slate-500'}`}>
                  {s.meta}
                </span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
