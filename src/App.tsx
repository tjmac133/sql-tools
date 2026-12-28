import React, { useEffect, useState } from 'react';
import {
  Bot,
  Code2,
  Database,
  GitPullRequest,
  Layers,
  Network,
  PanelRightClose,
  PanelRightOpen,
  Settings,
  ShieldCheck,
  Table2,
} from 'lucide-react';
import { api } from './lib/api';
import { devLaunchCommand } from './lib/desktopBridge';
import { downloadTextFile, pickSqlFile, quoteSqlIdent } from './lib/fileUtils';
import type { ConnectionRecord, MutationProposal, ObjectSummary } from './lib/types';
import { AiCopilotDrawer } from './components/AiCopilotDrawer';
import { EnvBadge } from './components/BadgeHelpers';
import { ConnectionModal } from './components/ConnectionModal';
import { DataViewerTab } from './components/DataViewerTab';
import { LlmSettingsModal } from './components/LlmSettingsModal';
import { PermissionsMatrixTab } from './components/PermissionsMatrixTab';
import { ReviewAuditCenterTab } from './components/ReviewAuditCenterTab';
import { Sag2KnowledgeTab } from './components/Sag2KnowledgeTab';
import { SidebarTree } from './components/SidebarTree';
import { SqlEditorTab } from './components/SqlEditorTab';
import { StructureErTab } from './components/StructureErTab';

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
  const [selectedProposalId, setSelectedProposalId] = useState<string | null>(null);
  const [incomingSqlTab, setIncomingSqlTab] = useState<{ sql: string; connectionId: string; title?: string; nonce: number } | null>(null);
  const [showCopilot, setShowCopilot] = useState(true);
  const [showNewConn, setShowNewConn] = useState(false);
  const [showLlmModal, setShowLlmModal] = useState(false);
  const [engineOk, setEngineOk] = useState<boolean | null>(null);
  const [toastMsg, setToastMsg] = useState('');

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

  useEffect(() => {
    refreshHealth();
    loadConnections();
  }, []);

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
        const res = await api.buildKnowledgeFromDB(conn.id, db);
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
    <div className="h-screen w-screen flex flex-col bg-slate-950 text-slate-100 overflow-hidden">
      {/* Top Toolbar */}
      <header className={`h-11 shrink-0 bg-slate-900 border-b-2 ${envRibbon} px-4 flex items-center justify-between gap-3`}>
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 font-bold text-sm text-white">
            <Database className="w-4 h-4 text-sky-400" />
            <span>sql-tools</span>
          </div>
          {activeConn && (
            <div className="hidden md:flex items-center gap-1.5 text-xs text-slate-300 border-l border-slate-700 pl-3">
              <EnvBadge env={activeConn.env_tag} />
              <span className="truncate">{activeConn.name}</span>
            </div>
          )}
          <span
            className={`text-[10px] px-2 py-0.5 rounded-full border ${
              engineOk
                ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                : engineOk === false
                ? 'bg-rose-500/15 text-rose-300 border-rose-500/40'
                : 'bg-slate-800 text-slate-400 border-slate-700'
            }`}
          >
            {engineOk ? '引擎在线' : engineOk === false ? `引擎未连接 (请运行 ${devLaunchCommand()})` : '连接引擎中...'}
          </span>
        </div>

        {/* Center Main Navigation Tabs */}
        <nav className="flex items-center gap-1">
          {[
            { id: 'data', label: '数据与剖析', icon: Table2 },
            { id: 'sql', label: 'SQL 工作台', icon: Code2 },
            { id: 'structure', label: '结构与关系', icon: Layers },
            { id: 'permissions', label: '授权脱敏', icon: ShieldCheck },
            { id: 'sag2', label: '知识库', icon: Network },
            { id: 'reviews', label: '审核中心', icon: GitPullRequest, badge: pendingCount },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id as MainTab)}
                className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs transition ${
                  active ? 'bg-sky-600 text-white font-medium' : 'text-slate-400 hover:text-white hover:bg-slate-800'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{tab.label}</span>
                {tab.badge && tab.badge > 0 ? (
                  <span className="ml-0.5 px-1.5 py-0 rounded-full text-[10px] bg-amber-500 text-slate-950 font-bold">
                    {tab.badge}
                  </span>
                ) : null}
              </button>
            );
          })}
        </nav>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowLlmModal(true)}
            className="flex items-center gap-1 px-2.5 py-1 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-300"
          >
            <Settings className="w-3.5 h-3.5" /> 模型
          </button>
          <button
            onClick={() => setShowCopilot(!showCopilot)}
            className="flex items-center gap-1 px-2.5 py-1 rounded bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/40 text-xs text-sky-200"
          >
            {showCopilot ? <PanelRightClose className="w-3.5 h-3.5" /> : <PanelRightOpen className="w-3.5 h-3.5" />}
            <Bot className="w-3.5 h-3.5" /> AI
          </button>
        </div>
      </header>

      {/* Main 3-column desktop workspace */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        <SidebarTree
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
          {activeTab === 'sag2' && <Sag2KnowledgeTab connId={activeConnId} database={activeDatabase} />}
          {activeTab === 'reviews' && (
            <ReviewAuditCenterTab
              connId={activeConnId}
              selectedProposalId={selectedProposalId}
              onProposalsChanged={refreshHealth}
            />
          )}
        </main>

        {showCopilot && (
          <AiCopilotDrawer
            connId={activeConnId}
            database={activeDatabase}
            onInspectProposal={openProposalInReview}
            onProposalCreated={refreshHealth}
            onOpenSqlInNewTab={openSqlInNewTab}
          />
        )}
      </div>

      {showNewConn && (
        <ConnectionModal
          onClose={() => setShowNewConn(false)}
          onSaved={(conn) => {
            setShowNewConn(false);
            loadConnections();
            setActiveConnId(conn.id);
          }}
        />
      )}

      {showLlmModal && (
        <LlmSettingsModal
          onClose={() => setShowLlmModal(false)}
          onSaved={() => refreshHealth()}
        />
      )}
    </div>
  );
}

export default App;
