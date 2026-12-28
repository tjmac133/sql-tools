import React, { useEffect, useState } from 'react';
import { AlertTriangle, Check, Copy, Database, Download, Eraser, GitCommitHorizontal, Lightbulb, Pin, Play, Plus, RefreshCw, ShieldAlert, TreePine, X } from 'lucide-react';
import { api } from '../lib/api';
import { modKeyLabel } from '../lib/desktopBridge';
import { downloadTextFile } from '../lib/fileUtils';
import type { AutocompleteMeta, ConnectionRecord, MutationProposal, QueryResult, SqlHintItem } from '../lib/types';
import { EnvBadge } from './BadgeHelpers';
import { IconButton } from './IconButton';
import { SqlCodeEditor } from './SqlCodeEditor';

export interface QueryTabState {
  id: string;
  title: string;
  connectionId: string;
  database: string;
  sql: string;
  result: QueryResult | null;
  pinnedResults: Array<{ label: string; sql: string; data: QueryResult }>;
  activeResTab: 'current' | 'explain' | number;
  error: string;
  running: boolean;
}

interface Props {
  connections: ConnectionRecord[];
  databasesByConn: Record<string, string[]>;
  defaultConnId: string;
  defaultDatabase: string;
  incomingTab?: { sql: string; connectionId: string; title?: string; nonce: number } | null;
  onSyncActiveContext?: (connId: string, database: string) => void;
  onProposalCreated: (prop: MutationProposal) => void;
}

export const SqlEditorTab: React.FC<Props> = ({
  connections,
  databasesByConn,
  defaultConnId,
  defaultDatabase,
  incomingTab,
  onSyncActiveContext,
  onProposalCreated,
}) => {
  const [tabCounter, setTabCounter] = useState(2);
  const [tabs, setTabs] = useState<QueryTabState[]>([
    {
      id: 'qtab_1',
      title: '查询 1',
      connectionId: defaultConnId,
      database: defaultDatabase,
      sql: '',
      result: null,
      pinnedResults: [],
      activeResTab: 'current',
      error: '',
      running: false,
    },
  ]);
  const [activeTabId, setActiveTabId] = useState('qtab_1');
  const [metaCache, setMetaCache] = useState<Record<string, AutocompleteMeta>>({});
  const [metaLoading, setMetaLoading] = useState(false);
  const [metaError, setMetaError] = useState('');
  const [liveHints, setLiveHints] = useState<SqlHintItem[]>([]);
  const [editorHeight, setEditorHeight] = useState<number>(() => {
    const v = Number(localStorage.getItem('sql_tools_editor_h'));
    return v >= 120 && v <= 520 ? v : 220;
  });
  const [renamingTabId, setRenamingTabId] = useState<string | null>(null);
  const [copiedSql, setCopiedSql] = useState(false);
  const [copiedCellNotice, setCopiedCellNotice] = useState('');

  const startResizeEditor = (e: React.MouseEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const startH = editorHeight;
    document.body.style.cursor = 'row-resize';
    document.body.style.userSelect = 'none';
    const onMove = (ev: MouseEvent) => {
      const next = Math.max(120, Math.min(520, startH + (ev.clientY - startY)));
      setEditorHeight(next);
      localStorage.setItem('sql_tools_editor_h', String(next));
    };
    const onUp = () => {
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const handleCopySql = () => {
    if (!activeTab?.sql.trim()) return;
    navigator.clipboard?.writeText(activeTab.sql).catch(() => {});
    setCopiedSql(true);
    setTimeout(() => setCopiedSql(false), 1400);
  };

  const handleExportResultCsv = () => {
    if (!displayedResult || displayedResult.columns.length === 0) return;
    const esc = (val: unknown) => {
      if (val === null || val === undefined) return '';
      const s = String(val);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const lines = [
      displayedResult.columns.map(esc).join(','),
      ...displayedResult.rows.map((r) => displayedResult.columns.map((c) => esc(r[c])).join(',')),
    ];
    downloadTextFile(`${activeTab.title || 'query_result'}.csv`, lines.join('\n'), 'text/csv;charset=utf-8');
  };

  const handleCopyCell = (val: unknown) => {
    const txt = val === null || val === undefined ? 'NULL' : String(val);
    navigator.clipboard?.writeText(txt).catch(() => {});
    setCopiedCellNotice(`已复制: ${txt.slice(0, 24)}${txt.length > 24 ? '…' : ''}`);
    setTimeout(() => setCopiedCellNotice(''), 1500);
  };

  // Keep active SQL tab synchronized whenever Sidebar Tree switches connection or database
  useEffect(() => {
    if (!defaultConnId) return;
    setTabs((prev) =>
      prev.map((t) => {
        if (t.id === activeTabId) {
          if (t.connectionId === defaultConnId && t.database === defaultDatabase) return t;
          return { ...t, connectionId: defaultConnId, database: defaultDatabase, error: '' };
        }
        return t.connectionId
          ? t.database
            ? t
            : { ...t, database: defaultDatabase }
          : { ...t, connectionId: defaultConnId, database: defaultDatabase };
      })
    );
  }, [defaultConnId, defaultDatabase]);

  useEffect(() => {
    if (!incomingTab) return;
    const newId = `qtab_${Date.now()}`;
    const num = tabCounter;
    setTabCounter((n) => n + 1);
    const created: QueryTabState = {
      id: newId,
      title: incomingTab.title || `AI 查询 ${num}`,
      connectionId: incomingTab.connectionId || defaultConnId,
      database: defaultDatabase,
      sql: incomingTab.sql,
      result: null,
      pinnedResults: [],
      activeResTab: 'current',
      error: '',
      running: false,
    };
    setTabs((prev) => [...prev, created]);
    setActiveTabId(newId);
  }, [incomingTab?.nonce]);

  const activeTab = tabs.find((t) => t.id === activeTabId) || tabs[0];
  const activeConnId = activeTab?.connectionId || defaultConnId;
  const activeDbName = activeTab?.database || defaultDatabase;
  const activeConn = connections.find((c) => c.id === activeConnId);
  const activeConnDbs = databasesByConn[activeConnId] || (activeConn?.database_name ? [activeConn.database_name] : []);
  const metaKey = `${activeConnId}::${activeDbName}`;

  const fetchMeta = (connId: string, dbName: string, forceRefresh = false) => {
    if (!connId) return;
    const key = `${connId}::${dbName}`;
    setMetaLoading(true);
    setMetaError('');
    api
      .getAutocompleteMeta(connId, dbName || undefined, forceRefresh)
      .then((meta) => {
        setMetaCache((prev) => ({ ...prev, [key]: meta }));
        setMetaLoading(false);
      })
      .catch((err) => {
        setMetaError((err as Error).message || '元数据加载失败');
        setMetaLoading(false);
      });
  };

  // Load rich table+column+index metadata for smart autocomplete
  useEffect(() => {
    if (!activeConnId) return;
    const cached = metaCache[metaKey];
    if (cached && cached.tables.length > 0) return;
    fetchMeta(activeConnId, activeDbName, false);
  }, [activeConnId, activeDbName, metaKey]);

  // Debounced live SQL authoring hints
  useEffect(() => {
    if (!activeConnId || !activeTab?.sql?.trim()) {
      setLiveHints([]);
      return;
    }
    const timer = setTimeout(() => {
      api
        .getSqlHints(activeConnId, activeTab.sql, activeDbName || undefined)
        .then((res) => setLiveHints(res.hints || []))
        .catch(() => setLiveHints([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [activeConnId, activeDbName, activeTab?.sql]);

  const patchTab = (tabId: string, patch: Partial<QueryTabState>) => {
    setTabs((prev) => prev.map((t) => (t.id === tabId ? { ...t, ...patch } : t)));
  };

  const addNewTab = () => {
    const newId = `qtab_${Date.now()}`;
    const num = tabCounter;
    setTabCounter((n) => n + 1);
    setTabs((prev) => [
      ...prev,
      {
        id: newId,
        title: `查询 ${num}`,
        connectionId: activeConnId || defaultConnId,
        database: activeDbName || defaultDatabase,
        sql: '',
        result: null,
        pinnedResults: [],
        activeResTab: 'current',
        error: '',
        running: false,
      },
    ]);
    setActiveTabId(newId);
  };

  const closeTab = (tabId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    if (tabs.length <= 1) return;
    const idx = tabs.findIndex((t) => t.id === tabId);
    const nextTabs = tabs.filter((t) => t.id !== tabId);
    setTabs(nextTabs);
    if (activeTabId === tabId) {
      setActiveTabId(nextTabs[Math.max(0, idx - 1)].id);
    }
  };

  const runQuery = async (targetSql?: string) => {
    if (!activeTab) return;
    const stmt = (targetSql ?? activeTab.sql).trim();
    const cid = activeTab.connectionId || defaultConnId;
    if (!stmt || !cid) return;
    const tid = activeTab.id;
    patchTab(tid, { running: true, error: '' });
    try {
      const res = await api.executeQuery(cid, stmt, 'HUMAN_READ', true, activeTab.database || defaultDatabase || undefined);
      patchTab(tid, { result: res, activeResTab: 'current', running: false });
    } catch (e) {
      patchTab(tid, { error: (e as Error).message, result: null, running: false });
    }
  };

  const proposeMutation = async () => {
    if (!activeTab) return;
    const stmt = activeTab.sql.trim();
    const cid = activeTab.connectionId || defaultConnId;
    if (!stmt || !cid) return;
    const tid = activeTab.id;
    patchTab(tid, { running: true, error: '' });
    try {
      const prop = await api.proposeReview({
        connection_id: cid,
        database: activeTab.database || defaultDatabase || undefined,
        statement: stmt,
        source: 'HUMAN_PROPOSED',
        business_intent: `通过 SQL 工作台 [${activeTab.title}] 发起变更预演与人工审核`,
      });
      patchTab(tid, { running: false });
      onProposalCreated(prop);
    } catch (e) {
      patchTab(tid, { error: (e as Error).message, running: false });
    }
  };

  const pinCurrent = () => {
    if (!activeTab || !activeTab.result) return;
    const nextPinned = [
      ...activeTab.pinnedResults,
      {
        label: `Pin #${activeTab.pinnedResults.length + 1} (${activeTab.result.row_count}行)`,
        sql: activeTab.sql,
        data: activeTab.result,
      },
    ];
    patchTab(activeTab.id, { pinnedResults: nextPinned });
  };

  const appendSnippet = (snippet: string) => {
    const cur = activeTab.sql.trimEnd();
    const cleaned = cur.endsWith(';') ? cur.slice(0, -1) : cur;
    patchTab(activeTab.id, { sql: `${cleaned}\n${snippet};` });
  };

  const displayedResult =
    typeof activeTab.activeResTab === 'number'
      ? activeTab.pinnedResults[activeTab.activeResTab]?.data || null
      : activeTab.result;

  return (
    <div className="h-full flex flex-col bg-slate-950 overflow-hidden">
      {/* Multi-Query Tab Bar */}
      <div className="flex items-center gap-1 px-2 pt-1.5 bg-slate-900 border-b border-slate-800 overflow-x-auto">
        {tabs.map((t) => {
          const isAct = t.id === activeTab.id;
          const tConn = connections.find((c) => c.id === t.connectionId);
          return (
            <div
              key={t.id}
              onClick={() => {
                setActiveTabId(t.id);
                if (t.connectionId) {
                  onSyncActiveContext?.(t.connectionId, t.database || '');
                }
              }}
              className={`group flex items-center gap-1.5 px-3 py-1.5 rounded-t-md border-t border-x text-xs cursor-pointer transition select-none shrink-0 ${
                isAct
                  ? 'bg-slate-950 border-slate-700 text-white font-medium'
                  : 'bg-slate-900/60 border-transparent text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  tConn?.env_tag === 'PROD'
                    ? 'bg-red-500'
                    : tConn?.env_tag === 'STAGING'
                    ? 'bg-amber-400'
                    : 'bg-emerald-400'
                }`}
              />
              {renamingTabId === t.id ? (
                <input
                  autoFocus
                  defaultValue={t.title}
                  onClick={(e) => e.stopPropagation()}
                  onBlur={(e) => {
                    const next = e.target.value.trim();
                    if (next) patchTab(t.id, { title: next });
                    setRenamingTabId(null);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
                    if (e.key === 'Escape') setRenamingTabId(null);
                  }}
                  className="bg-slate-800 text-white text-xs px-1 py-0 rounded outline-none w-24"
                />
              ) : (
                <span
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    setRenamingTabId(t.id);
                  }}
                  title="双击重命名标签"
                >
                  {t.title}
                </span>
              )}
              {tConn && <span className="text-[10px] text-slate-500 max-w-[90px] truncate">· {tConn.name}</span>}
              {tabs.length > 1 && (
                <button
                  onClick={(e) => closeTab(t.id, e)}
                  className="ml-0.5 p-0.5 rounded hover:bg-slate-700 text-slate-500 hover:text-white"
                  title="关闭查询标签"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          );
        })}
        <IconButton
          tooltip="新建 SQL 查询窗口"
          onClick={addNewTab}
          className="p-1.5 mb-1 rounded bg-sky-600/20 hover:bg-sky-600/35 text-sky-300 shrink-0"
        >
          <Plus className="w-3.5 h-3.5" />
        </IconButton>
      </div>

      {/* Main Editor Body */}
      <div className="flex-1 flex flex-col p-3 gap-2.5 overflow-hidden min-h-0">
        {/* Per-Tab Toolbar with Database Connection Switcher */}
        <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-900 border border-slate-800 rounded-md px-3 py-2">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-700 rounded px-2 py-1">
              <Database className="w-3.5 h-3.5 text-sky-400 shrink-0" />
              <select
                value={activeConnId}
                onChange={(e) => {
                  const nextCid = e.target.value;
                  const nextDbs = databasesByConn[nextCid] || [];
                  const nextDb = nextDbs[0] || '';
                  patchTab(activeTab.id, { connectionId: nextCid, database: nextDb, error: '' });
                  onSyncActiveContext?.(nextCid, nextDb);
                }}
                className="bg-transparent text-xs text-white outline-none max-w-[180px]"
                title="切换当前查询页使用的数据库连接"
              >
                {connections.length === 0 && <option value="">请先新建连接</option>}
                {connections.map((c) => (
                  <option key={c.id} value={c.id} className="bg-slate-900">
                    [{c.env_tag}] {c.name} ({c.db_type})
                  </option>
                ))}
              </select>
              {activeConn && <EnvBadge env={activeConn.env_tag} />}
            </div>

            {activeConnDbs.length > 0 && (
              <div className="flex items-center gap-1 bg-slate-950 border border-slate-700 rounded px-2 py-1">
                <span className="text-[10px] text-slate-500">库:</span>
                <select
                  value={activeDbName}
                  onChange={(e) => {
                    const nextDb = e.target.value;
                    patchTab(activeTab.id, { database: nextDb, error: '' });
                    onSyncActiveContext?.(activeConnId, nextDb);
                  }}
                  className="bg-transparent text-xs font-mono text-emerald-300 outline-none max-w-[150px]"
                  title="切换该连接下的目标数据库"
                >
                  {activeConnDbs.map((db) => (
                    <option key={db} value={db} className="bg-slate-900 text-white">
                      {db}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <IconButton
              tooltip={`运行 SQL (${modKeyLabel()}+Enter)`}
              onClick={() => runQuery()}
              disabled={activeTab.running || !activeConnId}
              className="p-2 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white"
            >
              <Play className="w-3.5 h-3.5" />
            </IconButton>
            <IconButton
              tooltip="提交变更预演与人工审批（写操作安全通道）"
              onClick={proposeMutation}
              disabled={activeTab.running || !activeConnId}
              className="p-2 rounded bg-amber-600/90 hover:bg-amber-500 disabled:opacity-40 text-white"
            >
              <GitCommitHorizontal className="w-3.5 h-3.5" />
            </IconButton>
            <IconButton
              tooltip="固定当前结果集以便对比"
              onClick={pinCurrent}
              disabled={!activeTab.result}
              className="p-2 rounded border border-slate-700 hover:bg-slate-800 disabled:opacity-40 text-slate-200"
            >
              <Pin className="w-3.5 h-3.5" />
            </IconButton>
            <IconButton
              tooltip={copiedSql ? '已复制 SQL' : '复制 SQL'}
              onClick={handleCopySql}
              disabled={!activeTab.sql.trim()}
              className="p-2 rounded border border-slate-700 hover:bg-slate-800 disabled:opacity-40 text-slate-200"
            >
              {copiedSql ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
            </IconButton>
            <IconButton
              tooltip="清空编辑器"
              onClick={() => patchTab(activeTab.id, { sql: '', error: '' })}
              disabled={!activeTab.sql}
              className="p-2 rounded border border-slate-700 hover:bg-slate-800 disabled:opacity-40 text-slate-300"
            >
              <Eraser className="w-3.5 h-3.5" />
            </IconButton>
          </div>

          <div className="flex items-center gap-2 text-[11px] text-slate-400">
            {metaLoading ? (
              <span className="text-sky-400 flex items-center gap-1">
                <RefreshCw className="w-3 h-3 animate-spin" /> 加载表字段提示中...
              </span>
            ) : metaError ? (
              <span className="text-amber-400 truncate max-w-[220px]" title={metaError}>
                元数据提示暂不可用
              </span>
            ) : metaCache[metaKey] ? (
              <span className="text-emerald-400/90">
                智能补全: {metaCache[metaKey].tables.length} 表 ·{' '}
                {metaCache[metaKey].tables.reduce((acc, t) => acc + t.columns.length, 0)} 列
              </span>
            ) : null}
            {activeConnId && (
              <IconButton
                tooltip="刷新当前数据库的表/字段补全缓存"
                tooltipAlign="right"
                onClick={() => fetchMeta(activeConnId, activeDbName, true)}
                disabled={metaLoading}
                className="p-1.5 rounded border border-slate-700 hover:bg-slate-800 text-slate-300 disabled:opacity-40"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${metaLoading ? 'animate-spin' : ''}`} />
              </IconButton>
            )}
            <span className="hidden xl:inline text-slate-500">
              <code className="text-sky-300">Ctrl+Space</code> 唤起补全
            </span>
          </div>
        </div>

        <SqlCodeEditor
          value={activeTab.sql}
          onChange={(v) => patchTab(activeTab.id, { sql: v })}
          onRun={runQuery}
          autocompleteMeta={metaCache[metaKey] || null}
          height={`${editorHeight}px`}
        />

        {/* Drag handle to resize SQL editor height */}
        <div
          onMouseDown={startResizeEditor}
          title="上下拖拽调节 SQL 编辑器高度"
          className="h-1.5 -my-1.5 cursor-row-resize flex items-center justify-center group"
        >
          <div className="w-12 h-1 rounded-full bg-slate-800 group-hover:bg-sky-500/80 transition-colors" />
        </div>

        {/* Real-Time SQL Authoring Hints (Syntax / Schema / Safety / Index / JOIN / SAG2) */}
        {liveHints.length > 0 && (
          <div className="bg-slate-900/80 border border-slate-800 rounded-md px-3 py-2 space-y-1.5 max-h-[125px] overflow-y-auto">
            {liveHints.map((h, i) => (
              <div key={i} className="flex items-start justify-between gap-2 text-[11px]">
                <div className="flex items-start gap-1.5 min-w-0">
                  {h.severity === 'error' ? (
                    <ShieldAlert className="w-3.5 h-3.5 text-rose-400 shrink-0 mt-0.5" />
                  ) : h.severity === 'warning' ? (
                    <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                  ) : (
                    <Lightbulb className="w-3.5 h-3.5 text-sky-400 shrink-0 mt-0.5" />
                  )}
                  <div className="min-w-0">
                    <span
                      className={`font-semibold mr-1.5 ${
                        h.severity === 'error' ? 'text-rose-300' : h.severity === 'warning' ? 'text-amber-300' : 'text-sky-300'
                      }`}
                    >
                      {h.title}
                    </span>
                    <span className="text-slate-300">{h.detail}</span>
                  </div>
                </div>
                {h.suggested_snippet && (
                  <button
                    onClick={() => appendSnippet(h.suggested_snippet!)}
                    className="px-2 py-0.5 rounded bg-sky-600/20 hover:bg-sky-600/40 text-sky-200 text-[10px] shrink-0"
                  >
                    + 插入
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {activeTab.error && (
          <div className="flex items-start gap-2 px-3 py-2 rounded border border-rose-500/40 bg-rose-500/10 text-xs text-rose-200">
            <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
            <span>{activeTab.error}</span>
          </div>
        )}

        {/* Results & Pinned tabs */}
        <div className="flex-1 flex flex-col bg-slate-900/40 border border-slate-800 rounded-md overflow-hidden min-h-0">
          <div className="flex items-center justify-between px-3 py-1.5 bg-slate-900 border-b border-slate-800 text-[11px]">
            <div className="flex items-center gap-1 overflow-x-auto">
              <button
                onClick={() => patchTab(activeTab.id, { activeResTab: 'current' })}
                className={`px-2.5 py-1 rounded ${
                  activeTab.activeResTab === 'current' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                当前结果 {activeTab.result ? `(${activeTab.result.row_count} 行 · ${activeTab.result.latency_ms}ms)` : ''}
              </button>
              <button
                onClick={() => patchTab(activeTab.id, { activeResTab: 'explain' })}
                className={`flex items-center gap-1 px-2.5 py-1 rounded ${
                  activeTab.activeResTab === 'explain' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                <TreePine className="w-3 h-3" /> 执行计划 (Explain)
              </button>
              {activeTab.pinnedResults.map((pr, idx) => (
                <button
                  key={idx}
                  onClick={() => patchTab(activeTab.id, { activeResTab: idx })}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded ${
                    activeTab.activeResTab === idx ? 'bg-indigo-600 text-white' : 'text-indigo-300 bg-indigo-500/10'
                  }`}
                >
                  <Pin className="w-3 h-3" /> {pr.label}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {copiedCellNotice && <span className="text-[10px] text-emerald-400">{copiedCellNotice}</span>}
              {displayedResult && displayedResult.rows.length > 0 && (
                <IconButton
                  tooltip="导出当前结果为 CSV"
                  tooltipAlign="right"
                  onClick={handleExportResultCsv}
                  className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
                >
                  <Download className="w-3.5 h-3.5" />
                </IconButton>
              )}
            </div>
          </div>

          <div className="flex-1 overflow-auto">
            {activeTab.activeResTab === 'explain' ? (
              <div className="p-4 space-y-2.5 text-xs">
                {activeTab.result?.explain ? (
                  <>
                    <div
                      className={`px-3 py-2 rounded border ${
                        activeTab.result.explain.uses_full_scan
                          ? 'bg-amber-500/10 border-amber-500/40 text-amber-200'
                          : 'bg-emerald-500/10 border-emerald-500/40 text-emerald-200'
                      }`}
                    >
                      {activeTab.result.explain.summary}
                    </div>
                    <div className="space-y-1.5 font-mono">
                      {activeTab.result.explain.nodes.map((n) => (
                        <div
                          key={n.id}
                          className={`p-2 rounded border ${
                            n.is_full_scan
                              ? 'border-amber-500/40 bg-amber-500/5 text-amber-200'
                              : 'border-slate-800 bg-slate-950 text-slate-200'
                          }`}
                        >
                          <span className="text-slate-500 mr-2">#{n.id}</span>
                          {n.detail}
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <div className="text-slate-500">运行一条查询后查看可视化执行计划。</div>
                )}
              </div>
            ) : displayedResult ? (
              <table className="w-full text-left border-collapse text-xs font-mono">
                <thead className="sticky top-0 bg-slate-900 border-b border-slate-800">
                  <tr>
                    {displayedResult.columns.map((c) => (
                      <th key={c} className="px-3 py-2 text-[11px] font-semibold text-sky-300 border-r border-slate-800 whitespace-nowrap">
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {displayedResult.rows.map((r, i) => (
                    <tr key={i} className="border-b border-slate-800/70 hover:bg-slate-800/40">
                      {displayedResult.columns.map((c) => (
                        <td
                          key={c}
                          onClick={() => handleCopyCell(r[c])}
                          title="点击复制单元格值"
                          className="px-3 py-1.5 border-r border-slate-800/70 whitespace-nowrap text-slate-200 cursor-copy hover:bg-sky-500/10"
                        >
                          {r[c] === null ? <span className="text-slate-600 italic">NULL</span> : String(r[c])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="h-full flex items-center justify-center text-slate-500 text-xs">暂无查询结果</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
