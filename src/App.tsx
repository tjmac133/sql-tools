import React, { useEffect, useState } from 'react';
import {
  Bot,
  Cloud,
  Code2,
  GitPullRequest,
  Layers,
  Network,
  PanelLeft,
  Settings,
  ShieldCheck,
  Table2,
} from 'lucide-react';
import { api } from './lib/api';
import { devLaunchCommand } from './lib/desktopBridge';
import { downloadTextFile, pickSqlFile, quoteSqlIdent } from './lib/fileUtils';
import { applyTheme, getSavedTheme, type ThemeId } from './lib/themes';
import type { ConnectionRecord, MutationProposal, ObjectSummary } from './lib/types';
import { AiCopilotDrawer } from './components/AiCopilotDrawer';
import { AppLogo } from './components/AppLogo';
import { EnvBadge } from './components/BadgeHelpers';
import { ConnectionModal } from './components/ConnectionModal';
import { DataViewerTab } from './components/DataViewerTab';
import { IconButton } from './components/IconButton';
import { LlmSettingsModal } from './components/LlmSettingsModal';
import { PermissionsMatrixTab } from './components/PermissionsMatrixTab';
import { ReviewAuditCenterTab } from './components/ReviewAuditCenterTab';
import { Sag2KnowledgeTab } from './components/Sag2KnowledgeTab';
import { SidebarTree } from './components/SidebarTree';
import { SqlEditorTab } from './components/SqlEditorTab';
import { StructureErTab } from './components/StructureErTab';
import { SyncSettingsModal } from './components/SyncSettingsModal';
import { ThemePicker } from './components/ThemePicker';

type MainTab = 'data' | 'sql' | 'structure' | 'permissions' | 'sag2' | 'reviews';

export function App() {
  const [connections, setConnections] = useState<ConnectionRecord[]>([]);
  const [activeConnId, setActiveConnId] = useState('');
  const [databasesByConn, setDatabasesByConn] = useState<Record<string, string[]>>({});
  const [activeDatabase, setActiveDatabase] = useState('');
  const [objects, setObjects] = useState<ObjectSummary[]>([]);
  const [activeObjectName, setActiveObjectName] = useState('');
  const [activeTab, setActiveTab] = useState<MainTab>('sql');
  const [pendingCount, setPendingCount] = useState(0);
  const [knowledgeRefreshNonce, setKnowledgeRefreshNonce] = useState(0);
  const [selectedProposalId, setSelectedProposalId] = useState<string | null>(null);
  const [incomingSqlTab, setIncomingSqlTab] = useState<{ sql: string; connectionId: string; title?: string; nonce: number } | null>(null);
  const [showSidebar, setShowSidebar] = useState(true);
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    const v = Number(localStorage.getItem('sql_tools_sidebar_w'));
    return v >= 200 && v <= 480 ? v : 285;
  });
  const [copilotWidth, setCopilotWidth] = useState<number>(() => {
    const v = Number(localStorage.getItem('sql_tools_copilot_w'));
    return v >= 300 && v <= 620 ? v : 400;
  });
  const [showCopilot, setShowCopilot] = useState(true);
  const [showNewConn, setShowNewConn] = useState(false);
  const [editingConn, setEditingConn] = useState<ConnectionRecord | null>(null);
  const [showLlmModal, setShowLlmModal] = useState(false);
  const [showSyncModal, setShowSyncModal] = useState(false);
  const [themeId, setThemeId] = useState<ThemeId>(() => getSavedTheme());
  const [engineOk, setEngineOk] = useState<boolean | null>(null);
  const [toastMsg, setToastMsg] = useState('');

  useEffect(() => {
    applyTheme(themeId);
  }, [themeId]);

  const notify = (msg: string) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg((cur) => (cur === msg ? '' : cur)), 4500);
  };

  const refreshHealth = async () => {
    try {
      const h = await api.health();
      setEngineOk(h.ok);
      setPendingCount(h.pending_reviews);
    } catch {
      setEngineOk(false);
    }
  };

  const loadConnections = async () => {
    const list = await api.listConnections();
    setConnections(list);
    if (!activeConnId && list.length > 0) {
      setActiveConnId(list[0].id);
    } else if (activeConnId && !list.some((c) => c.id === activeConnId)) {
      setActiveConnId(list[0]?.id || '');
      setActiveDatabase('');
      setObjects([]);
      setActiveObjectName('');
    }
  };

  const loadDatabasesForConn = async (connId: string) => {
    if (!connId) return;
    try {
      const res = await api.listDatabases(connId);
      const dbs = res.databases || [];
      setDatabasesByConn((prev) => ({ ...prev, [connId]: dbs }));
      const conn = connections.find((c) => c.id === connId);
      const preferred = conn?.database_name && dbs.includes(conn.database_name) ? conn.database_name : dbs[0] || '';
      setActiveDatabase((prev) => (prev && dbs.includes(prev) ? prev : preferred));
    } catch {
      const conn = connections.find((c) => c.id === connId);
      const fallback = conn?.database_name ? [conn.database_name] : [];
      setDatabasesByConn((prev) => ({ ...prev, [connId]: fallback }));
      setActiveDatabase(fallback[0] || '');
    }
  };

  const loadObjects = async (connId: string, dbName?: string) => {
    if (!connId) return;
    try {
      const list = await api.listObjects(connId, dbName || undefined);
      setObjects(list);
      if (list.length > 0 && !list.some((o) => o.name === activeObjectName)) {
        const firstTbl = list.find((o) => o.object_type === 'table') || list[0];
        setActiveObjectName(firstTbl.name);
      } else if (list.length === 0) {
        setActiveObjectName('');
      }
    } catch {
      setObjects([]);
      setActiveObjectName('');
    }
  };

  const handleRenameConnection = async (conn: ConnectionRecord, newName: string) => {
    const trimmed = newName.trim();
    if (!trimmed || trimmed === conn.name) return;
    try {
      const updated = await api.renameConnection(conn.id, trimmed);
      setConnections((prev) => prev.map((c) => (c.id === conn.id ? updated : c)));
      notify(`已将连接重命名为「${updated.name}」`);
    } catch (e) {
      notify(`重命名失败：${(e as Error).message}`);
    }
  };

  const handleDuplicateConnection = async (conn: ConnectionRecord) => {
    try {
      const created = await api.duplicateConnection(conn.id);
      setConnections((prev) => [...prev, created]);
      refreshHealth();
      notify(`已复制连接为「${created.name}」`);
    } catch (e) {
      notify(`复制连接失败：${(e as Error).message}`);
    }
  };

  const handleDeleteConnection = async (conn: ConnectionRecord) => {
    const ok = window.confirm(`确定删除连接「${conn.name}」吗？\n该连接对应的本地知识库、权限策略与审批记录也将一并删除。`);
    if (!ok) return;
    await api.deleteConnection(conn.id);
    setDatabasesByConn((prev) => {
      const copy = { ...prev };
      delete copy[conn.id];
      return copy;
    });
    const list = await api.listConnections();
    setConnections(list);
    if (activeConnId === conn.id) {
      const next = list[0]?.id || '';
      setActiveConnId(next);
      setActiveDatabase('');
      setObjects([]);
      setActiveObjectName('');
    }
    refreshHealth();
  };

  // Fast boot handshake: poll every 350ms until engine is online, then load connections immediately
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const bootPoll = async () => {
      try {
        const h = await api.health();
        if (cancelled) return;
        setEngineOk(h.ok);
        setPendingCount(h.pending_reviews);
        if (h.ok) {
          await loadConnections();
          // Best-effort auto pull from configured sync directory on startup
          api
            .getSyncSettings()
            .then(async (cfg) => {
              if (!cancelled && cfg.enabled && cfg.auto_sync_on_start && cfg.sync_dir) {
                const res = await api.syncPull();
                if (!cancelled && res.found) {
                  await loadConnections();
                  setKnowledgeRefreshNonce((n) => n + 1);
                  notify(`启动同步完成：${res.message}`);
                }
              }
            })
            .catch(() => {
              // ignore silent startup sync errors; user can inspect inside SyncSettingsModal
            });
          return;
        }
      } catch {
        if (!cancelled) setEngineOk(false);
      }
      if (!cancelled) {
        timer = setTimeout(bootPoll, 350);
      }
    };
    bootPoll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  // Global IDE keyboard shortcuts (Cmd/Ctrl + K / B / J / 1..6)
  useEffect(() => {
    const tabOrder: MainTab[] = ['data', 'sql', 'structure', 'permissions', 'sag2', 'reviews'];
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      const k = e.key.toLowerCase();
      if (k === 'k') {
        e.preventDefault();
        setShowSidebar(true);
        requestAnimationFrame(() => {
          const el = document.getElementById('sidebar-filter-input') as HTMLInputElement | null;
          el?.focus();
          el?.select();
        });
      } else if (k === 'b') {
        e.preventDefault();
        setShowSidebar((v) => !v);
      } else if (k === 'j') {
        e.preventDefault();
        setShowCopilot((v) => !v);
      } else if (/^[1-6]$/.test(k)) {
        e.preventDefault();
        setActiveTab(tabOrder[Number(k) - 1]);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Adapt sidebar & copilot widths automatically when window resizes so main workspace never gets squeezed
  useEffect(() => {
    const clampPanes = () => {
      const vw = window.innerWidth;
      const minMain = 420;
      const availForPanels = Math.max(0, vw - minMain);
      if (showSidebar && showCopilot && sidebarWidth + copilotWidth > availForPanels) {
        const ratio = availForPanels / (sidebarWidth + copilotWidth);
        setSidebarWidth(Math.max(190, Math.floor(sidebarWidth * ratio)));
        setCopilotWidth(Math.max(260, Math.floor(copilotWidth * ratio)));
      } else if (showSidebar && !showCopilot && sidebarWidth > availForPanels) {
        setSidebarWidth(Math.max(190, availForPanels));
      } else if (!showSidebar && showCopilot && copilotWidth > availForPanels) {
        setCopilotWidth(Math.max(260, availForPanels));
      }
    };
    clampPanes();
    window.addEventListener('resize', clampPanes);
    return () => window.removeEventListener('resize', clampPanes);
  }, [showSidebar, showCopilot]);

  const startResize = (side: 'sidebar' | 'copilot', e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = side === 'sidebar' ? sidebarWidth : copilotWidth;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';

    const onMove = (ev: MouseEvent) => {
      const dx = ev.clientX - startX;
      const vw = window.innerWidth;
      if (side === 'sidebar') {
        const maxAllowed = Math.min(480, Math.max(200, vw - (showCopilot ? copilotWidth : 0) - 400));
        const next = Math.max(190, Math.min(maxAllowed, startW + dx));
        setSidebarWidth(next);
        localStorage.setItem('sql_tools_sidebar_w', String(next));
      } else {
        const maxAllowed = Math.min(620, Math.max(260, vw - (showSidebar ? sidebarWidth : 0) - 400));
        const next = Math.max(260, Math.min(maxAllowed, startW - dx));
        setCopilotWidth(next);
        localStorage.setItem('sql_tools_copilot_w', String(next));
      }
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

  useEffect(() => {
    if (activeConnId) {
      loadDatabasesForConn(activeConnId);
    }
  }, [activeConnId]);

  useEffect(() => {
    if (activeConnId) {
      loadObjects(activeConnId, activeDatabase);
    }
  }, [activeConnId, activeDatabase]);

  const activeConn = connections.find((c) => c.id === activeConnId);

  const openProposalInReview = (prop: MutationProposal) => {
    setSelectedProposalId(prop.id);
    setActiveTab('reviews');
    refreshHealth();
  };

  const openSqlInNewTab = (sql: string, connectionId: string, title?: string) => {
    setIncomingSqlTab({ sql, connectionId, title, nonce: Date.now() });
    setActiveTab('sql');
  };

  const handleTreeAction = async (action: {
    type:
      | 'new_query'
      | 'export_sql_full'
      | 'export_sql_schema'
      | 'export_csv'
      | 'export_json'
      | 'import_sql'
      | 'backup_db'
      | 'build_sag2'
      | 'open_structure'
      | 'truncate_table'
      | 'drop_table';
    conn: ConnectionRecord;
    database?: string;
    objectName?: string;
  }) => {
    const { type, conn, database, objectName } = action;
    const db = database || activeDatabase || conn.database_name || undefined;
    try {
      if (type === 'new_query') {
        setActiveConnId(conn.id);
        if (db) setActiveDatabase(db);
        openSqlInNewTab('', conn.id, db ? `查询 · ${db}` : `查询 · ${conn.name}`);
      } else if (type === 'open_structure' && objectName) {
        setActiveConnId(conn.id);
        if (db) setActiveDatabase(db);
        setActiveObjectName(objectName);
        setActiveTab('structure');
      } else if (type === 'export_sql_full' || type === 'export_sql_schema') {
        const res = await api.exportSql(conn.id, { database: db, table: objectName, include_data: type === 'export_sql_full' });
        downloadTextFile(res.filename, res.sql, 'application/sql;charset=utf-8');
        notify(`已导出 ${res.filename}（${res.table_count} 张表，${res.row_count} 行）`);
      } else if ((type === 'export_csv' || type === 'export_json') && objectName) {
        const res = await api.exportTableData(conn.id, objectName, type === 'export_csv' ? 'csv' : 'json', db);
        downloadTextFile(res.filename, res.content, res.mime_type);
        notify(`已导出 ${res.filename}（${res.row_count} 行）`);
      } else if (type === 'import_sql') {
        const picked = await pickSqlFile();
        if (!picked) return;
        const res = await api.importSql(conn.id, { sql: picked.content, database: db, filename: picked.filename });
        notify(`已导入 ${res.filename}（影响 ${res.affected_rows} 行，耗时 ${res.latency_ms}ms）`);
        loadObjects(conn.id, db);
      } else if (type === 'backup_db') {
        const res = await api.backupDatabase(conn.id, db);
        downloadTextFile(res.filename, res.sql, 'application/sql;charset=utf-8');
        notify(`备份完成：${res.filename}（${res.table_count} 张表，${res.row_count} 行）`);
      } else if (type === 'build_sag2') {
        setActiveConnId(conn.id);
        if (db) setActiveDatabase(db);
        setActiveTab('sag2');
        notify(`正在为 [${db || conn.name}] 构建本地知识库...`);
        const res = await api.buildKnowledgeFromDB(conn.id, db);
        setKnowledgeRefreshNonce((n) => n + 1);
        notify(`已为 [${db || conn.name}] 建立本地知识库（分析 ${res.learned_tables.length} 张表）`);
      } else if ((type === 'truncate_table' || type === 'drop_table') && objectName) {
        const qn = quoteSqlIdent(objectName, conn.db_type);
        const sql = type === 'truncate_table' ? `TRUNCATE TABLE ${qn};` : `DROP TABLE ${qn};`;
        const prop = await api.proposeReview({
          connection_id: conn.id,
          database: db,
          statement: sql,
          title: type === 'truncate_table' ? `清空表 ${objectName}` : `删除表 ${objectName}`,
          business_intent: '通过左侧对象树右击发起高危 DDL 操作（必须人工二次确认）',
          source: 'HUMAN_PROPOSED',
        });
        openProposalInReview(prop);
      }
    } catch (e) {
      notify(`操作失败：${(e as Error).message}`);
    }
  };

  const envRibbon =
    activeConn?.env_tag === 'PROD'
      ? 'border-b-red-500/70'
      : activeConn?.env_tag === 'STAGING'
      ? 'border-b-amber-500/70'
      : 'border-b-emerald-500/50';

  return (
    <div className="h-screen w-screen flex flex-col bg-slate-950 text-slate-100 [overflow:clip]">
      {/* Top Toolbar */}
      <header className={`min-h-[48px] py-1.5 shrink-0 relative z-20 bg-slate-900 border-b-2 ${envRibbon} px-3 flex items-center justify-between gap-2`}>
        <div className="flex items-center gap-2 min-w-0 shrink">
          <IconButton
            tooltip={showSidebar ? '收起连接导航 (⌘/Ctrl+B)' : '展开连接导航 (⌘/Ctrl+B)'}
            tooltipAlign="left"
            onClick={() => setShowSidebar((v) => !v)}
            className={`p-1.5 rounded-md border shrink-0 ${
              showSidebar
                ? 'border-slate-700 bg-slate-800/70 text-slate-200'
                : 'border-slate-800 text-slate-400 hover:text-white hover:bg-slate-800'
            }`}
          >
            <PanelLeft className="w-4 h-4" />
          </IconButton>
          <div className="flex items-center gap-2 font-bold text-sm text-white shrink-0" title="sql-tools — AI 数据库安全工作台">
            <AppLogo size={24} />
            <div className="hidden sm:flex flex-col leading-none">
              <span className="tracking-tight">sql-tools</span>
              <span className="text-[9px] font-normal text-sky-400/90 mt-0.5">AI DB Workbench</span>
            </div>
          </div>
          {activeConn && (
            <div className="hidden lg:flex items-center gap-1.5 text-xs text-slate-300 border-l border-slate-700 pl-2 min-w-0">
              <EnvBadge env={activeConn.env_tag} />
              <span className="truncate max-w-[130px]">{activeConn.name}</span>
            </div>
          )}
          <span
            title={engineOk ? '本地引擎在线' : engineOk === false ? `引擎未连接 (请运行 ${devLaunchCommand()})` : '连接引擎中...'}
            className={`w-2 h-2 rounded-full shrink-0 ${
              engineOk ? 'bg-emerald-400' : engineOk === false ? 'bg-rose-500' : 'bg-slate-500 animate-pulse'
            }`}
          />
        </div>

        {/* Center Main Navigation Tabs (Icon-only with hover tooltips) */}
        <nav className="flex items-center gap-1 shrink-0">
          {[
            { id: 'data', label: '数据与剖析', icon: Table2 },
            { id: 'sql', label: 'SQL 工作台', icon: Code2 },
            { id: 'structure', label: '结构与关系', icon: Layers },
            { id: 'permissions', label: '授权脱敏', icon: ShieldCheck },
            { id: 'sag2', label: '本地知识库', icon: Network },
            { id: 'reviews', label: '变更审核中心', icon: GitPullRequest, badge: pendingCount },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <IconButton
                key={tab.id}
                tooltip={tab.label}
                badge={tab.badge}
                onClick={() => setActiveTab(tab.id as MainTab)}
                className={`p-2 rounded-md ${
                  active ? 'bg-sky-600 text-white shadow-sm' : 'text-slate-400 hover:text-white hover:bg-slate-800'
                }`}
              >
                <Icon className="w-4 h-4" />
              </IconButton>
            );
          })}
        </nav>

        <div className="flex items-center gap-1.5">
          <ThemePicker
            themeId={themeId}
            onChangeTheme={(nextId) => {
              const def = applyTheme(nextId);
              setThemeId(def.id);
            }}
          />
          <IconButton
            tooltip="网盘目录同步（连接配置 + 知识库）"
            tooltipAlign="right"
            onClick={() => setShowSyncModal(true)}
            className="p-2 rounded-md border border-slate-700 hover:bg-slate-800 text-slate-300 hover:text-white"
          >
            <Cloud className="w-4 h-4" />
          </IconButton>
          <IconButton
            tooltip="模型供应商配置"
            tooltipAlign="right"
            onClick={() => setShowLlmModal(true)}
            className="p-2 rounded-md border border-slate-700 hover:bg-slate-800 text-slate-300 hover:text-white"
          >
            <Settings className="w-4 h-4" />
          </IconButton>
          <IconButton
            tooltip={showCopilot ? '收起 AI 助手' : '展开 AI 助手'}
            tooltipAlign="right"
            onClick={() => setShowCopilot(!showCopilot)}
            className={`p-2 rounded-md border ${
              showCopilot
                ? 'bg-sky-600/25 border-sky-500/50 text-sky-200'
                : 'border-slate-700 hover:bg-slate-800 text-slate-300 hover:text-white'
            }`}
          >
            <Bot className="w-4 h-4" />
          </IconButton>
        </div>
      </header>

      {/* Main 3-column resizable desktop workspace */}
      <div className="flex-1 flex min-h-0 [overflow:clip]">
        {showSidebar && (
          <>
            <SidebarTree
              width={sidebarWidth}
              connections={connections}
              activeConnId={activeConnId}
              databasesByConn={databasesByConn}
              activeDatabase={activeDatabase}
              objects={objects}
              activeObjectName={activeObjectName}
              onSelectConnection={(id) => {
                setActiveConnId(id);
                setActiveDatabase('');
              }}
              onEditConnection={(conn) => setEditingConn(conn)}
              onRenameConnection={handleRenameConnection}
              onDuplicateConnection={handleDuplicateConnection}
              onDeleteConnection={handleDeleteConnection}
              onSelectDatabase={(connId, dbName) => {
                setActiveConnId(connId);
                setActiveDatabase(dbName);
              }}
              onSelectObject={(name, objType) => {
                setActiveObjectName(name);
                if (objType === 'function' || objType === 'procedure' || objType === 'trigger') {
                  setActiveTab('structure');
                } else if (activeTab === 'reviews' || activeTab === 'sag2' || activeTab === 'permissions') {
                  setActiveTab('data');
                }
              }}
              onDoubleClickObject={(name, objType) => {
                setActiveObjectName(name);
                if (objType === 'function' || objType === 'procedure' || objType === 'trigger') {
                  setActiveTab('structure');
                } else {
                  setActiveTab('data');
                }
              }}
              onOpenNewConn={() => setShowNewConn(true)}
              onRefresh={() => {
                if (activeConnId) {
                  loadDatabasesForConn(activeConnId);
                  loadObjects(activeConnId, activeDatabase);
                }
              }}
              onTreeAction={handleTreeAction}
            />
            <div
              onMouseDown={(e) => startResize('sidebar', e)}
              title="拖拽调节导航栏宽度"
              className="w-1 shrink-0 cursor-col-resize bg-slate-800/70 hover:bg-sky-500/80 active:bg-sky-400 transition-colors"
            />
          </>
        )}

        <main className="flex-1 min-w-0 overflow-hidden relative">
          {toastMsg && (
            <div className="absolute top-3 right-4 z-40 max-w-md px-3.5 py-2 rounded-lg bg-slate-900 border border-sky-500/50 shadow-2xl text-xs text-sky-200">
              {toastMsg}
            </div>
          )}
          {activeTab === 'data' && (
            <DataViewerTab
              connId={activeConnId}
              dbType={activeConn?.db_type}
              database={activeDatabase}
              objectName={activeObjectName}
              onProposalCreated={openProposalInReview}
              onNotify={notify}
            />
          )}
          <div className={activeTab === 'sql' ? 'h-full' : 'hidden'}>
            <SqlEditorTab
              connections={connections}
              databasesByConn={databasesByConn}
              defaultConnId={activeConnId}
              defaultDatabase={activeDatabase}
              incomingTab={incomingSqlTab}
              onSyncActiveContext={(connId, db) => {
                if (connId && connId !== activeConnId) setActiveConnId(connId);
                if (db !== activeDatabase) setActiveDatabase(db);
              }}
              onProposalCreated={openProposalInReview}
            />
          </div>
          {activeTab === 'structure' && (
            <StructureErTab
              connId={activeConnId}
              database={activeDatabase}
              objectName={activeObjectName}
              objectNames={objects.map((o) => o.name)}
            />
          )}
          {activeTab === 'permissions' && (
            <PermissionsMatrixTab connId={activeConnId} database={activeDatabase} onSaved={() => loadObjects(activeConnId, activeDatabase)} />
          )}
          {activeTab === 'sag2' && (
            <Sag2KnowledgeTab
              connId={activeConnId}
              database={activeDatabase}
              refreshNonce={knowledgeRefreshNonce}
            />
          )}
          {activeTab === 'reviews' && (
            <ReviewAuditCenterTab
              connId={activeConnId}
              selectedProposalId={selectedProposalId}
              onProposalsChanged={refreshHealth}
            />
          )}
        </main>

        {showCopilot && (
          <>
            <div
              onMouseDown={(e) => startResize('copilot', e)}
              title="拖拽调节 AI 助手宽度"
              className="w-1 shrink-0 cursor-col-resize bg-slate-800/70 hover:bg-sky-500/80 active:bg-sky-400 transition-colors"
            />
            <AiCopilotDrawer
              width={copilotWidth}
              connId={activeConnId}
              database={activeDatabase}
              onInspectProposal={openProposalInReview}
              onProposalCreated={refreshHealth}
              onKnowledgeUpdated={() => setKnowledgeRefreshNonce((n) => n + 1)}
              onOpenSqlInNewTab={openSqlInNewTab}
            />
          </>
        )}
      </div>

      {(showNewConn || editingConn) && (
        <ConnectionModal
          key={editingConn?.id || 'new'}
          initialConn={editingConn}
          onClose={() => {
            setShowNewConn(false);
            setEditingConn(null);
          }}
          onSaved={(conn) => {
            const wasEdit = Boolean(editingConn);
            setShowNewConn(false);
            setEditingConn(null);
            loadConnections();
            if (wasEdit) {
              notify(`已更新连接「${conn.name}」配置`);
              if (conn.id === activeConnId) {
                loadDatabasesForConn(conn.id);
                loadObjects(conn.id, activeDatabase);
              }
            } else {
              setActiveConnId(conn.id);
            }
          }}
        />
      )}

      {showLlmModal && (
        <LlmSettingsModal
          onClose={() => setShowLlmModal(false)}
          onSaved={() => refreshHealth()}
        />
      )}

      {showSyncModal && (
        <SyncSettingsModal
          onClose={() => setShowSyncModal(false)}
          onNotify={notify}
          onSynced={() => {
            loadConnections();
            refreshHealth();
            setKnowledgeRefreshNonce((n) => n + 1);
          }}
        />
      )}
    </div>
  );
}

export default App;
