import React, { useMemo, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Database,
  Eye,
  FolderKey,
  FunctionSquare,
  HardDrive,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Table2,
  Trash2,
  Zap,
} from 'lucide-react';
import type { ConnectionRecord, ObjectSummary } from '../lib/types';
import { AccessBadge, EnvBadge } from './BadgeHelpers';
import { ContextMenu, type ContextMenuItem } from './ContextMenu';

interface Props {
  connections: ConnectionRecord[];
  activeConnId: string;
  databasesByConn: Record<string, string[]>;
  activeDatabase: string;
  objects: ObjectSummary[];
  activeObjectName: string;
  onSelectConnection: (id: string) => void;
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
  connections,
  activeConnId,
  databasesByConn,
  activeDatabase,
  objects,
  activeObjectName,
  onSelectConnection,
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
  const [menu, setMenu] = useState<{ x: number; y: number; items: ContextMenuItem[] } | null>(null);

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
    <aside className="w-[290px] shrink-0 bg-slate-900 border-r border-slate-800 flex flex-col select-none">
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
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="过滤表 / 视图 / 函数 / 触发器..."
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
                onClick={() => toggleConn(c)}
                onContextMenu={(e) => openConnMenu(e, c)}
                className={`group flex items-center justify-between gap-1 px-2 py-1.5 rounded-md border-l-2 cursor-pointer transition ${borderColor} ${
                  isActiveConn ? 'bg-slate-800 text-white' : 'hover:bg-slate-800/60 text-slate-300'
                }`}
              >
                <div className="flex items-center gap-1 min-w-0">
                  {expanded ? <ChevronDown className="w-3.5 h-3.5 text-slate-400 shrink-0" /> : <ChevronRight className="w-3.5 h-3.5 text-slate-500 shrink-0" />}
                  <HardDrive className="w-3.5 h-3.5 text-sky-400 shrink-0" />
                  <span className="text-xs font-medium truncate">{c.name}</span>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <EnvBadge env={c.env_tag} />
                  <button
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

                                  {/* Level 4: Objects */}
                                  {catOpen && items.length > 0 && (
                                    <div className="pl-3 space-y-0.5 mt-0.5">
                                      {items.map((obj) => {
                                        const selected = obj.name === activeObjectName;
                                        const showShield = ['table', 'view', 'collection', 'key_prefix'].includes(obj.object_type);
                                        return (
                                          <button
                                            key={`${obj.object_type}-${obj.name}`}
                                            onClick={() => onSelectObject(obj.name, obj.object_type)}
                                            onDoubleClick={() => onDoubleClickObject?.(obj.name, obj.object_type)}
                                            onContextMenu={(e) => openTableMenu(e, c, dbName, obj)}
                                            title="双击打开表数据 · 右击查看操作菜单"
                                            className={`w-full flex items-center justify-between gap-1 px-2 py-1 rounded text-left transition ${
                                              selected ? 'bg-sky-600/30 text-sky-100' : 'text-slate-300 hover:bg-slate-800/70'
                                            }`}
                                          >
                                            <span className="text-[11px] font-mono truncate">{obj.name}</span>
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
                                          </button>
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
