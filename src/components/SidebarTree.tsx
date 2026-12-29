import React, { useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Columns3,
  Copy,
  Database,
  Eye,
  FolderKey,
  FunctionSquare,
  HardDrive,
  KeyRound,
  Link2,
  ListTree,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Table2,
  Trash2,
  Zap,
} from 'lucide-react';
import { api } from '../lib/api';
import type { ConnectionRecord, ObjectSchema, ObjectSummary } from '../lib/types';
import { AccessBadge, EnvBadge } from './BadgeHelpers';
import { ContextMenu, type ContextMenuItem } from './ContextMenu';

interface Props {
  width?: number;
  connections: ConnectionRecord[];
  activeConnId: string;
  databasesByConn: Record<string, string[]>;
  activeDatabase: string;
  objects: ObjectSummary[];
  activeObjectName: string;
  onSelectConnection: (id: string) => void;
  onEditConnection: (conn: ConnectionRecord) => void;
  onRenameConnection: (conn: ConnectionRecord, newName: string) => Promise<void> | void;
  onDuplicateConnection: (conn: ConnectionRecord) => Promise<void> | void;
  onDeleteConnection: (conn: ConnectionRecord) => void;
  onSelectDatabase: (connId: string, dbName: string) => void;
  onSelectObject: (name: string, objectType: string) => void;
  onDoubleClickObject?: (name: string, objectType: string) => void;
  onOpenNewConn: () => void;
  onRefresh: () => void;
  onTreeAction: (action: {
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
  }) => void;
}

type CategoryKey = 'table' | 'view' | 'routine' | 'trigger' | 'collection' | 'key_prefix';

const CATEGORY_META: Array<{ key: CategoryKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'table', label: '表 (Tables)', icon: Table2 },
  { key: 'view', label: '视图 (Views)', icon: Eye },
  { key: 'routine', label: '函数 / 过程 (Functions)', icon: FunctionSquare },
  { key: 'trigger', label: '触发器 (Triggers)', icon: Zap },
  { key: 'collection', label: '集合 (Collections)', icon: Table2 },
  { key: 'key_prefix', label: 'Key 前缀', icon: FolderKey },
];

export const SidebarTree: React.FC<Props> = ({
  width = 285,
  connections,
  activeConnId,
  databasesByConn,
  activeDatabase,
  objects,
  activeObjectName,
  onSelectConnection,
  onEditConnection,
  onRenameConnection,
  onDuplicateConnection,
  onDeleteConnection,
  onSelectDatabase,
  onSelectObject,
  onDoubleClickObject,
  onOpenNewConn,
  onRefresh,
  onTreeAction,
}) => {
  const [filter, setFilter] = useState('');
  const [expandedConns, setExpandedConns] = useState<Record<string, boolean>>({});
  const [expandedDbs, setExpandedDbs] = useState<Record<string, boolean>>({});
  const [expandedCats, setExpandedCats] = useState<Record<string, boolean>>({
    table: true,
    view: true,
    routine: false,
    trigger: false,
    collection: true,
    key_prefix: true,
  });
  const [expandedTables, setExpandedTables] = useState<Record<string, boolean>>({});
  const [expandedSubgroups, setExpandedSubgroups] = useState<Record<string, boolean>>({});
  const [schemaCache, setSchemaCache] = useState<Record<string, ObjectSchema>>({});
  const [loadingSchema, setLoadingSchema] = useState<Record<string, boolean>>({});
  const [menu, setMenu] = useState<{ x: number; y: number; items: ContextMenuItem[] } | null>(null);
  const [renamingConnId, setRenamingConnId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState('');
  const renameDoneRef = useRef(false);

  const startRenameConn = (c: ConnectionRecord) => {
    renameDoneRef.current = false;
    setRenamingConnId(c.id);
    setRenameDraft(c.name);
  };

  const commitRenameConn = async (c: ConnectionRecord) => {
    if (renameDoneRef.current) return;
    renameDoneRef.current = true;
    const trimmed = renameDraft.trim();
    setRenamingConnId(null);
    if (!trimmed || trimmed === c.name) return;
    await onRenameConnection(c, trimmed);
  };

  const cancelRenameConn = () => {
    renameDoneRef.current = true;
    setRenamingConnId(null);
    setRenameDraft('');
  };

  const tableKey = (connId: string, dbName: string, objName: string) => `${connId}::${dbName}::${objName}`;

  const toggleTableExpand = async (connId: string, dbName: string, objName: string, e: React.MouseEvent) => {
    e.stopPropagation();
    const k = tableKey(connId, dbName, objName);
    const next = !expandedTables[k];
    setExpandedTables((prev) => ({ ...prev, [k]: next }));
    if (next && !schemaCache[k] && !loadingSchema[k]) {
      setLoadingSchema((prev) => ({ ...prev, [k]: true }));
      try {
        const sc = await api.getObjectSchema(connId, objName, dbName || undefined);
        setSchemaCache((prev) => ({ ...prev, [k]: sc }));
      } catch {
        // ignore fetch errors
      } finally {
        setLoadingSchema((prev) => ({ ...prev, [k]: false }));
      }
    }
  };

  const isSubgroupOpen = (k: string, defaultOpen = true) =>
    k in expandedSubgroups ? expandedSubgroups[k] : defaultOpen;

  const toggleSubgroup = (k: string, defaultOpen = true) => {
    setExpandedSubgroups((prev) => ({ ...prev, [k]: !isSubgroupOpen(k, defaultOpen) }));
  };

  const groupedObjects = useMemo(() => {
    const low = filter.trim().toLowerCase();
    const groups: Record<CategoryKey, ObjectSummary[]> = {
      table: [],
      view: [],
      routine: [],
      trigger: [],
      collection: [],
      key_prefix: [],
    };
    for (const o of objects) {
      if (low && !o.name.toLowerCase().includes(low)) continue;
      if (o.object_type === 'table') groups.table.push(o);
      else if (o.object_type === 'view') groups.view.push(o);
      else if (o.object_type === 'function' || o.object_type === 'procedure') groups.routine.push(o);
      else if (o.object_type === 'trigger') groups.trigger.push(o);
      else if (o.object_type === 'collection') groups.collection.push(o);
      else if (o.object_type === 'key_prefix') groups.key_prefix.push(o);
      else groups.table.push(o);
    }
    return groups;
  }, [objects, filter]);

  const isConnExpanded = (id: string) => expandedConns[id] ?? id === activeConnId;
  const dbKey = (connId: string, dbName: string) => `${connId}::${dbName}`;
  const isDbExpanded = (connId: string, dbName: string) => {
    const k = dbKey(connId, dbName);
    if (k in expandedDbs) return expandedDbs[k];
    return connId === activeConnId && dbName === activeDatabase;
  };

  const toggleConn = (c: ConnectionRecord) => {
    const next = !isConnExpanded(c.id);
    setExpandedConns((prev) => ({ ...prev, [c.id]: next }));
    if (next && c.id !== activeConnId) {
      onSelectConnection(c.id);
    }
  };

  const toggleDb = (connId: string, dbName: string) => {
    const k = dbKey(connId, dbName);
    const currentlyOpen = isDbExpanded(connId, dbName);
    if (currentlyOpen) {
      // Collapse this database node
      setExpandedDbs((prev) => ({ ...prev, [k]: false }));
    } else {
      // Expand and activate this database node
      setExpandedDbs((prev) => ({ ...prev, [k]: true }));
      onSelectDatabase(connId, dbName);
    }
  };

  const openConnMenu = (e: React.MouseEvent, c: ConnectionRecord) => {
    e.preventDefault();
    e.stopPropagation();
    const open = isConnExpanded(c.id);
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: open ? '折叠连接' : '展开连接', onClick: () => toggleConn(c) },
        { label: '新建 SQL 查询', onClick: () => onTreeAction({ type: 'new_query', conn: c }) },
        { divider: true },
        { label: '编辑连接配置...', onClick: () => onEditConnection(c) },
        { label: '重命名连接', onClick: () => startRenameConn(c) },
        { label: '复制连接', onClick: () => onDuplicateConnection(c) },
        { label: '刷新数据库列表', onClick: () => onRefresh() },
        { divider: true },
        { label: '删除连接 (含本地知识库)', danger: true, onClick: () => onDeleteConnection(c) },
      ],
    });
  };

  const openDbMenu = (e: React.MouseEvent, c: ConnectionRecord, dbName: string) => {
    e.preventDefault();
    e.stopPropagation();
    const open = isDbExpanded(c.id, dbName);
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: open ? '关闭/折叠数据库' : '打开/展开数据库', onClick: () => toggleDb(c.id, dbName) },
        { label: '新建 SQL 查询', onClick: () => onTreeAction({ type: 'new_query', conn: c, database: dbName }) },
        { divider: true },
        { label: '导出 SQL (结构 + 数据)', onClick: () => onTreeAction({ type: 'export_sql_full', conn: c, database: dbName }) },
        { label: '导出 SQL (仅表结构)', onClick: () => onTreeAction({ type: 'export_sql_schema', conn: c, database: dbName }) },
        { label: '导入 / 运行 SQL 文件...', onClick: () => onTreeAction({ type: 'import_sql', conn: c, database: dbName }) },
        { label: '一键备份当前数据库', onClick: () => onTreeAction({ type: 'backup_db', conn: c, database: dbName }) },
        { divider: true },
        { label: '用大模型构建本地知识库', onClick: () => onTreeAction({ type: 'build_sag2', conn: c, database: dbName }) },
      ],
    });
  };

  const openTableMenu = (e: React.MouseEvent, c: ConnectionRecord, dbName: string, obj: ObjectSummary) => {
    e.preventDefault();
    e.stopPropagation();
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: '打开表 (查看/编辑数据)', onClick: () => onSelectObject(obj.name, obj.object_type) },
        { label: '查看表结构 / DDL', onClick: () => onTreeAction({ type: 'open_structure', conn: c, database: dbName, objectName: obj.name }) },
        { divider: true },
        { label: '导出表 SQL (结构 + 数据)', onClick: () => onTreeAction({ type: 'export_sql_full', conn: c, database: dbName, objectName: obj.name }) },
        { label: '导出表 SQL (仅结构)', onClick: () => onTreeAction({ type: 'export_sql_schema', conn: c, database: dbName, objectName: obj.name }) },
        { label: '导出数据为 CSV', onClick: () => onTreeAction({ type: 'export_csv', conn: c, database: dbName, objectName: obj.name }) },
        { label: '导出数据为 JSON', onClick: () => onTreeAction({ type: 'export_json', conn: c, database: dbName, objectName: obj.name }) },
        { divider: true },
        { label: '清空表 TRUNCATE (需审核)', danger: true, onClick: () => onTreeAction({ type: 'truncate_table', conn: c, database: dbName, objectName: obj.name }) },
        { label: '删除表 DROP TABLE (需审核)', danger: true, onClick: () => onTreeAction({ type: 'drop_table', conn: c, database: dbName, objectName: obj.name }) },
      ],
    });
  };

  return (
    <aside
      style={{ width }}
      className="shrink-0 bg-slate-900 border-r border-slate-800 flex flex-col select-none"
    >
      {/* Header */}
      <div className="px-3 py-2.5 border-b border-slate-800 flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-300 uppercase tracking-wider">连接与对象导航</span>
        <div className="flex gap-1">
          <button onClick={onRefresh} title="刷新数据库与对象" className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white">
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
          <button
            onClick={onOpenNewConn}
            title="新建数据库连接"
            className="p-1 rounded bg-sky-600/20 hover:bg-sky-600/40 text-sky-300"
          >
            <Plus className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Filter */}
      <div className="px-2.5 py-2 border-b border-slate-800">
        <div className="relative">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
          <input
            id="sidebar-filter-input"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="过滤表 / 视图 / 函数 (⌘/Ctrl+K)..."
            className="w-full bg-slate-950 border border-slate-800 rounded pl-7 pr-2 py-1 text-xs text-slate-200 placeholder-slate-600 focus:border-sky-500 outline-none"
          />
        </div>
      </div>

      {/* Navicat-Style Collapsible Tree */}
      <div className="flex-1 overflow-y-auto px-1.5 py-2 space-y-1.5">
        {connections.length === 0 && (
          <button
            onClick={onOpenNewConn}
            className="w-full py-4 px-2 rounded-md border border-dashed border-slate-700 hover:border-sky-500 text-xs text-slate-400 hover:text-sky-300 text-center transition"
          >
            + 点击新建数据库连接
          </button>
        )}

        {connections.map((c) => {
          const isActiveConn = c.id === activeConnId;
          const expanded = isConnExpanded(c.id);
          const dbs = databasesByConn[c.id] || (c.database_name ? [c.database_name] : []);
          const borderColor =
            c.env_tag === 'PROD'
              ? 'border-l-red-500'
              : c.env_tag === 'STAGING'
              ? 'border-l-amber-500'
              : 'border-l-emerald-500';

          return (
            <div key={c.id} className="space-y-0.5">
              {/* Level 1: Connection Node */}
              <div
                onClick={() => {
                  if (renamingConnId !== c.id) toggleConn(c);
                }}
                onContextMenu={(e) => openConnMenu(e, c)}
                className={`group flex items-center justify-between gap-1 px-2 py-1.5 rounded-md border-l-2 cursor-pointer transition ${borderColor} ${
                  isActiveConn ? 'bg-slate-800 text-white' : 'hover:bg-slate-800/60 text-slate-300'
                }`}
              >
                <div className="flex items-center gap-1 min-w-0 flex-1">
                  {expanded ? <ChevronDown className="w-3.5 h-3.5 text-slate-400 shrink-0" /> : <ChevronRight className="w-3.5 h-3.5 text-slate-500 shrink-0" />}
                  <HardDrive className="w-3.5 h-3.5 text-sky-400 shrink-0" />
                  {renamingConnId === c.id ? (
                    <input
                      autoFocus
                      value={renameDraft}
                      onFocus={(e) => e.currentTarget.select()}
                      onChange={(e) => setRenameDraft(e.target.value)}
                      onClick={(e) => e.stopPropagation()}
                      onBlur={() => commitRenameConn(c)}
                      onKeyDown={(e) => {
                        e.stopPropagation();
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          commitRenameConn(c);
                        } else if (e.key === 'Escape') {
                          e.preventDefault();
                          cancelRenameConn();
                        }
                      }}
                      className="flex-1 min-w-0 bg-slate-950 border border-sky-500 rounded px-1.5 py-0.5 text-xs text-white outline-none select-text"
                    />
                  ) : (
                    <span className="text-xs font-medium truncate" title={c.name}>
                      {c.name}
                    </span>
                  )}
                </div>
                {renamingConnId !== c.id && (
                  <div className="flex items-center gap-1 shrink-0">
                    <EnvBadge env={c.env_tag} />
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onEditConnection(c);
                      }}
                      title="编辑连接配置"
                      className="p-0.5 rounded text-slate-500 hover:text-sky-300 hover:bg-sky-500/15 opacity-0 group-hover:opacity-100 transition-opacity"
                    >
                      <Settings2 className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        startRenameConn(c);
                      }}
                      title="重命名连接"
                      className="p-0.5 rounded text-slate-500 hover:text-sky-300 hover:bg-sky-500/15 opacity-0 group-hover:opacity-100 transition-opacity"
                    >
                      <Pencil className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDuplicateConnection(c);
                      }}
                      title="复制连接"
                      className="p-0.5 rounded text-slate-500 hover:text-emerald-300 hover:bg-emerald-500/15 opacity-0 group-hover:opacity-100 transition-opacity"
                    >
                      <Copy className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteConnection(c);
                      }}
                      title="删除连接及其本地知识库"
                      className="p-0.5 rounded text-slate-500 hover:text-rose-400 hover:bg-rose-500/15 opacity-70 group-hover:opacity-100"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                )}
              </div>

              {/* Level 2: Databases */}
              {expanded && (
                <div className="pl-3 space-y-0.5">
                  {dbs.map((dbName) => {
                    const isActiveDb = isActiveConn && activeDatabase === dbName;
                    const dbOpen = isDbExpanded(c.id, dbName);
                    return (
                      <div key={dbName} className="space-y-0.5">
                        <button
                          onClick={() => toggleDb(c.id, dbName)}
                          onContextMenu={(e) => openDbMenu(e, c, dbName)}
                          className={`w-full flex items-center gap-1.5 px-2 py-1 rounded text-left text-xs transition ${
                            isActiveDb ? 'bg-sky-600/20 text-sky-200 font-medium' : 'text-slate-300 hover:bg-slate-800/60'
                          }`}
                        >
                          {dbOpen ? (
                            <ChevronDown className="w-3 h-3 text-sky-400 shrink-0" />
                          ) : (
                            <ChevronRight className="w-3 h-3 text-slate-500 shrink-0" />
                          )}
                          <Database className={`w-3.5 h-3.5 shrink-0 ${dbOpen ? 'text-emerald-400' : 'text-slate-400'}`} />
                          <span className="font-mono truncate">{dbName}</span>
                        </button>

                        {/* Level 3: Object Categories */}
                        {dbOpen && isActiveDb && (
                          <div className="pl-3 space-y-0.5">
                            {CATEGORY_META.map((cat) => {
                              const items = groupedObjects[cat.key];
                              const isRelational = !['mongodb', 'redis'].includes(c.db_type);
                              if (isRelational && (cat.key === 'collection' || cat.key === 'key_prefix')) return null;
                              if (c.db_type === 'mongodb' && cat.key !== 'collection') return null;
                              if (c.db_type === 'redis' && cat.key !== 'key_prefix') return null;
                              const catOpen = Boolean(expandedCats[cat.key]);
                              const CatIcon = cat.icon;

                              return (
                                <div key={cat.key}>
                                  <button
                                    onClick={() => setExpandedCats((p) => ({ ...p, [cat.key]: !catOpen }))}
                                    className="w-full flex items-center justify-between px-1.5 py-1 rounded text-[11px] text-slate-400 hover:text-slate-200 hover:bg-slate-800/40"
                                  >
                                    <div className="flex items-center gap-1.5">
                                      {catOpen ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                                      <CatIcon className="w-3 h-3 text-slate-400" />
                                      <span>{cat.label}</span>
                                    </div>
                                    <span className="text-[10px] text-slate-500 font-mono">{items.length}</span>
                                  </button>

                                  {/* Level 4: Objects (Tables/Views are expandable to show Columns, Indexes & FKs) */}
                                  {catOpen && items.length > 0 && (
                                    <div className="pl-2 space-y-0.5 mt-0.5">
                                      {items.map((obj) => {
                                        const selected = obj.name === activeObjectName;
                                        const showShield = ['table', 'view', 'collection', 'key_prefix'].includes(obj.object_type);
                                        const isExpandableObj = ['table', 'view', 'collection'].includes(obj.object_type);
                                        const tKey = tableKey(c.id, dbName, obj.name);
                                        const tOpen = Boolean(expandedTables[tKey]);
                                        const tSchema = schemaCache[tKey];
                                        const tLoading = Boolean(loadingSchema[tKey]);
                                        const colsKey = `${tKey}::columns`;
                                        const idxKey = `${tKey}::indexes`;
                                        const fkKey = `${tKey}::fks`;

                                        return (
                                          <div key={`${obj.object_type}-${obj.name}`}>
                                            <div
                                              onClick={() => onSelectObject(obj.name, obj.object_type)}
                                              onDoubleClick={() => onDoubleClickObject?.(obj.name, obj.object_type)}
                                              onContextMenu={(e) => openTableMenu(e, c, dbName, obj)}
                                              title="点击左侧箭头展开字段与索引 · 双击打开表数据 · 右击查看操作菜单"
                                              className={`w-full flex items-center justify-between gap-1 px-1.5 py-1 rounded text-left cursor-pointer select-none transition ${
                                                selected ? 'bg-sky-600/30 text-sky-100' : 'text-slate-300 hover:bg-slate-800/70'
                                              }`}
                                            >
                                              <div className="flex items-center gap-1 min-w-0">
                                                {isExpandableObj ? (
                                                  <button
                                                    type="button"
                                                    onClick={(e) => toggleTableExpand(c.id, dbName, obj.name, e)}
                                                    onDoubleClick={(e) => e.stopPropagation()}
                                                    className="p-0.5 rounded hover:bg-slate-700/70 text-slate-400 hover:text-white shrink-0"
                                                    title={tOpen ? '折叠字段与索引' : '展开查看字段与索引'}
                                                  >
                                                    {tLoading ? (
                                                      <Loader2 className="w-3 h-3 animate-spin text-sky-400" />
                                                    ) : tOpen ? (
                                                      <ChevronDown className="w-3 h-3" />
                                                    ) : (
                                                      <ChevronRight className="w-3 h-3" />
                                                    )}
                                                  </button>
                                                ) : (
                                                  <span className="w-4 shrink-0" />
                                                )}
                                                <span className="text-[11px] font-mono truncate">{obj.name}</span>
                                              </div>
                                              {showShield && (
                                                <div className="flex items-center gap-1 shrink-0">
                                                  {obj.access_level === 'NONE' ? (
                                                    <ShieldAlert className="w-2.5 h-2.5 text-rose-400" />
                                                  ) : (
                                                    <ShieldCheck className="w-2.5 h-2.5 text-emerald-400" />
                                                  )}
                                                  <AccessBadge level={obj.access_level} />
                                                </div>
                                              )}
                                            </div>

                                            {/* Level 5 & 6: Columns, Indexes & Foreign Keys */}
                                            {isExpandableObj && tOpen && (
                                              <div className="pl-3 ml-2.5 border-l border-slate-800/90 my-0.5 space-y-0.5">
                                                {tLoading && !tSchema ? (
                                                  <div className="px-2 py-1 text-[10px] text-slate-500 flex items-center gap-1">
                                                    <Loader2 className="w-2.5 h-2.5 animate-spin" /> 加载结构中...
                                                  </div>
                                                ) : tSchema ? (
                                                  <>
                                                    {/* Columns */}
                                                    <div>
                                                      <button
                                                        type="button"
                                                        onClick={() => toggleSubgroup(colsKey, true)}
                                                        className="w-full flex items-center justify-between px-1.5 py-0.5 rounded text-[10px] text-slate-400 hover:text-slate-200 hover:bg-slate-800/40"
                                                      >
                                                        <span className="flex items-center gap-1">
                                                          {isSubgroupOpen(colsKey, true) ? (
                                                            <ChevronDown className="w-2.5 h-2.5" />
                                                          ) : (
                                                            <ChevronRight className="w-2.5 h-2.5" />
                                                          )}
                                                          <Columns3 className="w-2.5 h-2.5 text-sky-400" />
                                                          字段
                                                        </span>
                                                        <span className="font-mono text-slate-500">{tSchema.columns.length}</span>
                                                      </button>
                                                      {isSubgroupOpen(colsKey, true) && (
                                                        <div className="pl-3 space-y-0.5 mt-0.5">
                                                          {tSchema.columns.map((col) => (
                                                            <div
                                                              key={col.name}
                                                              className="flex items-center justify-between gap-1.5 px-1.5 py-0.5 rounded text-[10px] hover:bg-slate-800/40"
                                                              title={`${col.name} (${col.data_type})${col.primary_key ? ' [主键]' : ''}${col.nullable ? '' : ' [NOT NULL]'}`}
                                                            >
                                                              <span className="flex items-center gap-1 min-w-0 font-mono text-slate-300">
                                                                {col.primary_key ? (
                                                                  <KeyRound className="w-2.5 h-2.5 text-amber-400 shrink-0" />
                                                                ) : (
                                                                  <span className="w-1.5 h-1.5 rounded-full bg-slate-600 shrink-0 ml-0.5" />
                                                                )}
                                                                <span className="truncate">{col.name}</span>
                                                              </span>
                                                              <span className="text-[9px] font-mono text-slate-500 truncate max-w-[72px] shrink-0">
                                                                {col.data_type}
                                                              </span>
                                                            </div>
                                                          ))}
                                                        </div>
                                                      )}
                                                    </div>

                                                    {/* Indexes */}
                                                    <div>
                                                      <button
                                                        type="button"
                                                        onClick={() => toggleSubgroup(idxKey, true)}
                                                        className="w-full flex items-center justify-between px-1.5 py-0.5 rounded text-[10px] text-slate-400 hover:text-slate-200 hover:bg-slate-800/40"
                                                      >
                                                        <span className="flex items-center gap-1">
                                                          {isSubgroupOpen(idxKey, true) ? (
                                                            <ChevronDown className="w-2.5 h-2.5" />
                                                          ) : (
                                                            <ChevronRight className="w-2.5 h-2.5" />
                                                          )}
                                                          <ListTree className="w-2.5 h-2.5 text-indigo-400" />
                                                          索引
                                                        </span>
                                                        <span className="font-mono text-slate-500">{tSchema.indexes.length}</span>
                                                      </button>
                                                      {isSubgroupOpen(idxKey, true) && (
                                                        <div className="pl-3 space-y-0.5 mt-0.5">
                                                          {tSchema.indexes.length === 0 ? (
                                                            <div className="px-1.5 py-0.5 text-[10px] text-slate-600">暂无索引</div>
                                                          ) : (
                                                            tSchema.indexes.map((ix) => (
                                                              <div
                                                                key={ix.name}
                                                                className="flex items-center justify-between gap-1 px-1.5 py-0.5 rounded text-[10px] hover:bg-slate-800/40"
                                                                title={`${ix.name} (${ix.columns.join(', ')})${ix.unique ? ' [UNIQUE]' : ''}`}
                                                              >
                                                                <span className="truncate font-mono text-indigo-200/90">
                                                                  {ix.name}
                                                                </span>
                                                                <span className="text-[9px] font-mono text-slate-500 truncate max-w-[80px] shrink-0">
                                                                  ({ix.columns.join(',')})
                                                                </span>
                                                              </div>
                                                            ))
                                                          )}
                                                        </div>
                                                      )}
                                                    </div>

                                                    {/* Foreign Keys (if any) */}
                                                    {tSchema.foreign_keys.length > 0 && (
                                                      <div>
                                                        <button
                                                          type="button"
                                                          onClick={() => toggleSubgroup(fkKey, false)}
                                                          className="w-full flex items-center justify-between px-1.5 py-0.5 rounded text-[10px] text-slate-400 hover:text-slate-200 hover:bg-slate-800/40"
                                                        >
                                                          <span className="flex items-center gap-1">
                                                            {isSubgroupOpen(fkKey, false) ? (
                                                              <ChevronDown className="w-2.5 h-2.5" />
                                                            ) : (
                                                              <ChevronRight className="w-2.5 h-2.5" />
                                                            )}
                                                            <Link2 className="w-2.5 h-2.5 text-emerald-400" />
                                                            外键
                                                          </span>
                                                          <span className="font-mono text-slate-500">{tSchema.foreign_keys.length}</span>
                                                        </button>
                                                        {isSubgroupOpen(fkKey, false) && (
                                                          <div className="pl-3 space-y-0.5 mt-0.5">
                                                            {tSchema.foreign_keys.map((fk, fi) => (
                                                              <div
                                                                key={fi}
                                                                className="px-1.5 py-0.5 text-[10px] font-mono text-emerald-300/90 truncate"
                                                                title={`${fk.from_column} -> ${fk.to_table}.${fk.to_column}`}
                                                              >
                                                                {fk.from_column} → {fk.to_table}.{fk.to_column}
                                                              </div>
                                                            ))}
                                                          </div>
                                                        )}
                                                      </div>
                                                    )}
                                                  </>
                                                ) : (
                                                  <div className="px-2 py-1 text-[10px] text-slate-500">无法读取表结构</div>
                                                )}
                                              </div>
                                            )}
                                          </div>
                                        );
                                      })}
                                    </div>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {dbs.length === 0 && (
                    <div className="px-3 py-1.5 text-[11px] text-slate-500">暂无可展开数据库</div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer */}
      <div className="px-3 py-2 border-t border-slate-800 bg-slate-950/60 text-[10px] text-slate-500 leading-tight">
        双击表打开数据 · 单击节点展开/折叠 · 右击数据库或表执行导出/导入/备份。
      </div>

      {menu && <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} />}
    </aside>
  );
};
