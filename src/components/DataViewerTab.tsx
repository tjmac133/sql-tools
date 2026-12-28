import React, { useEffect, useState } from 'react';
import { BarChart3, Download, FileJson, Filter, HardDriveDownload, LayoutList, Plus, RefreshCw, Table, Upload, X } from 'lucide-react';
import { api } from '../lib/api';
import { downloadTextFile, pickSqlFile, quoteSqlIdent, sqlLiteral } from '../lib/fileUtils';
import type { ColumnProfile, MutationProposal, ObjectSchema } from '../lib/types';
import { ContextMenu, type ContextMenuItem } from './ContextMenu';

interface Props {
  connId: string;
  dbType?: string;
  database?: string;
  objectName: string;
  onProposalCreated: (prop: MutationProposal) => void;
  onNotify: (msg: string) => void;
}

export const DataViewerTab: React.FC<Props> = ({
  connId,
  dbType,
  database,
  objectName,
  onProposalCreated,
  onNotify,
}) => {
  const [viewMode, setViewMode] = useState<'grid' | 'form' | 'json' | 'profile'>('grid');
  const [columns, setColumns] = useState<string[]>([]);
  const [rows, setRows] = useState<Array<Record<string, unknown>>>([]);
  const [schema, setSchema] = useState<ObjectSchema | null>(null);
  const [totalCount, setTotalCount] = useState(0);
  const [whereInput, setWhereInput] = useState('');
  const [activeRowIdx, setActiveRowIdx] = useState(0);
  const [profiles, setProfiles] = useState<ColumnProfile[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const [menu, setMenu] = useState<{ x: number; y: number; items: ContextMenuItem[] } | null>(null);
  const [editModal, setEditModal] = useState<{ mode: 'edit' | 'insert'; original?: Record<string, unknown>; draft: Record<string, string> } | null>(null);

  const loadData = async () => {
    if (!connId || !objectName) return;
    setLoading(true);
    setError('');
    try {
      const [res, sc] = await Promise.all([
        api.browseData(connId, objectName, {
          limit: 100,
          offset: 0,
          where: whereInput.trim() || undefined,
          database,
        }),
        api.getObjectSchema(connId, objectName, database).catch(() => null),
      ]);
      setColumns(res.columns);
      setRows(res.rows);
      setTotalCount(res.total_count);
      setSchema(sc);
      setActiveRowIdx(0);
    } catch (e) {
      setError((e as Error).message);
      setColumns([]);
      setRows([]);
    } finally {
      setLoading(false);
    }
  };

  const loadProfile = async () => {
    if (!connId || !objectName) return;
    setLoading(true);
    setError('');
    try {
      const res = await api.profileObject(connId, objectName, database);
      setProfiles(res);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (viewMode === 'profile') loadProfile();
    else loadData();
  }, [connId, database, objectName, viewMode]);

  const pkCols = (schema?.columns || []).filter((c) => c.primary_key).map((c) => c.name);
  const q = (ident: string) => quoteSqlIdent(ident, dbType);

  const buildWhereForRow = (row: Record<string, unknown>): string => {
    const keys = pkCols.length > 0 ? pkCols : columns.slice(0, 3);
    return keys
      .map((k) => {
        const v = row[k];
        return v === null || v === undefined ? `${q(k)} IS NULL` : `${q(k)} = ${sqlLiteral(v)}`;
      })
      .join(' AND ');
  };

  const buildInsertSql = (row: Record<string, unknown>): string => {
    const colsSql = columns.map(q).join(', ');
    const valsSql = columns.map((c) => sqlLiteral(row[c])).join(', ');
    return `INSERT INTO ${q(objectName)} (${colsSql}) VALUES (${valsSql});`;
  };

  const buildUpdateSql = (original: Record<string, unknown>, updated: Record<string, unknown>): string => {
    const changed = columns.filter((c) => String(original[c] ?? '') !== String(updated[c] ?? ''));
    const targets = changed.length > 0 ? changed : columns.filter((c) => !pkCols.includes(c)).slice(0, 1);
    const setSql = targets.map((c) => `${q(c)} = ${sqlLiteral(updated[c])}`).join(', ');
    return `UPDATE ${q(objectName)} SET ${setSql} WHERE ${buildWhereForRow(original)};`;
  };

  const buildDeleteSql = (row: Record<string, unknown>): string => {
    return `DELETE FROM ${q(objectName)} WHERE ${buildWhereForRow(row)};`;
  };

  const submitProposal = async (sql: string, title: string, intent: string) => {
    try {
      const prop = await api.proposeReview({
        connection_id: connId,
        database,
        statement: sql,
        title,
        business_intent: intent,
        source: 'HUMAN_PROPOSED',
      });
      onProposalCreated(prop);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const openEditRow = (row: Record<string, unknown>) => {
    const draft: Record<string, string> = {};
    for (const c of columns) {
      draft[c] = row[c] === null || row[c] === undefined ? '' : String(row[c]);
    }
    setEditModal({ mode: 'edit', original: row, draft });
  };

  const openInsertRow = () => {
    const draft: Record<string, string> = {};
    for (const c of columns) draft[c] = '';
    setEditModal({ mode: 'insert', draft });
  };

  const handleSaveModal = async () => {
    if (!editModal) return;
    if (editModal.mode === 'edit' && editModal.original) {
      const updated: Record<string, unknown> = {};
      for (const c of columns) {
        const raw = editModal.draft[c];
        const orig = editModal.original[c];
        if (raw === '' && orig === null) updated[c] = null;
        else if (typeof orig === 'number' && raw !== '' && !Number.isNaN(Number(raw))) updated[c] = Number(raw);
        else updated[c] = raw;
      }
      const sql = buildUpdateSql(editModal.original, updated);
      setEditModal(null);
      await submitProposal(sql, `修改表 ${objectName} 单行数据`, '通过数据网格右击菜单发起行级修改（需审核确认）');
    } else {
      const colsToInsert = columns.filter((c) => editModal.draft[c] !== '');
      const colsSql = colsToInsert.map(q).join(', ');
      const valsSql = colsToInsert.map((c) => sqlLiteral(editModal.draft[c])).join(', ');
      const sql = `INSERT INTO ${q(objectName)} (${colsSql}) VALUES (${valsSql});`;
      setEditModal(null);
      await submitProposal(sql, `向表 ${objectName} 新增一行数据`, '通过数据网格新增记录（需审核确认）');
    }
  };

  const handleExportSql = async (includeData: boolean) => {
    try {
      const res = await api.exportSql(connId, { database, table: objectName, include_data: includeData });
      downloadTextFile(res.filename, res.sql, 'application/sql;charset=utf-8');
      onNotify(`已导出 ${res.filename}（${res.row_count} 行）`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleExportFormat = async (fmt: 'csv' | 'json') => {
    try {
      const res = await api.exportTableData(connId, objectName, fmt, database);
      downloadTextFile(res.filename, res.content, res.mime_type);
      onNotify(`已导出 ${res.filename}（${res.row_count} 行）`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleImportSql = async () => {
    const picked = await pickSqlFile();
    if (!picked) return;
    try {
      const res = await api.importSql(connId, { sql: picked.content, database, filename: picked.filename });
      onNotify(`导入 ${res.filename} 成功（影响 ${res.affected_rows} 行，耗时 ${res.latency_ms}ms）`);
      loadData();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleBackup = async () => {
    try {
      const res = await api.backupDatabase(connId, database);
      downloadTextFile(res.filename, res.sql, 'application/sql;charset=utf-8');
      onNotify(`备份完成：${res.filename}（${res.table_count} 张表，${res.row_count} 行，已同步保存至本地 backups 目录）`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const openRowContextMenu = (e: React.MouseEvent, row: Record<string, unknown>, rowIdx: number) => {
    e.preventDefault();
    setActiveRowIdx(rowIdx);
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: '修改当前行数据 (需审核)', onClick: () => openEditRow(row) },
        { label: '新增一行数据 (需审核)', onClick: () => openInsertRow() },
        {
          label: '删除当前行数据 (需审核)',
          danger: true,
          onClick: () =>
            submitProposal(
              buildDeleteSql(row),
              `删除表 ${objectName} 单行数据`,
              '通过数据网格右击菜单删除选中记录（需审核确认）'
            ),
        },
        { divider: true },
        {
          label: '复制为 INSERT SQL',
          onClick: () => {
            navigator.clipboard?.writeText(buildInsertSql(row));
            onNotify('已复制当前行为 INSERT SQL');
          },
        },
        {
          label: '复制为 UPDATE SQL',
          onClick: () => {
            navigator.clipboard?.writeText(buildUpdateSql(row, row));
            onNotify('已复制当前行为 UPDATE SQL');
          },
        },
        {
          label: '复制为 JSON',
          onClick: () => {
            navigator.clipboard?.writeText(JSON.stringify(row, null, 2));
            onNotify('已复制当前行为 JSON');
          },
        },
        { divider: true },
        { label: '导出当前表 SQL (结构+数据)', onClick: () => handleExportSql(true) },
        { label: '导出当前表 SQL (仅结构)', onClick: () => handleExportSql(false) },
        { label: '导出为 CSV', onClick: () => handleExportFormat('csv') },
        { label: '导出为 JSON', onClick: () => handleExportFormat('json') },
        { divider: true },
        { label: '导入 SQL 文件...', onClick: () => handleImportSql() },
        { label: '备份当前数据库', onClick: () => handleBackup() },
      ],
    });
  };

  if (!objectName) {
    return <div className="h-full flex items-center justify-center text-slate-500 text-sm">请在左侧选择一张表 / 集合查看数据</div>;
  }

  return (
    <div className="h-full flex flex-col bg-slate-950">
      {/* Toolbar */}
      <div className="px-4 py-2 border-b border-slate-800 bg-slate-900/60 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs font-semibold text-white">{objectName}</span>
          <span className="text-[11px] text-slate-400">共 {totalCount} 条</span>
          <div className="flex bg-slate-950 border border-slate-800 rounded overflow-hidden ml-2">
            {[
              { id: 'grid', label: '网格', icon: Table },
              { id: 'form', label: '表单', icon: LayoutList },
              { id: 'json', label: 'JSON', icon: FileJson },
              { id: 'profile', label: '数据剖析', icon: BarChart3 },
            ].map((tab) => {
              const Icon = tab.icon;
              const active = viewMode === tab.id;
              return (
                <button
                  key={tab.id}
                  onClick={() => setViewMode(tab.id as typeof viewMode)}
                  className={`flex items-center gap-1 px-2.5 py-1 text-[11px] transition ${
                    active ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Icon className="w-3 h-3" /> {tab.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {viewMode !== 'profile' && (
            <>
              <div className="relative">
                <Filter className="w-3 h-3 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
                <input
                  value={whereInput}
                  onChange={(e) => setWhereInput(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && loadData()}
                  placeholder="WHERE 条件过滤..."
                  className="bg-slate-950 border border-slate-800 rounded pl-6 pr-2 py-1 text-[11px] font-mono text-slate-200 w-44 outline-none focus:border-sky-500"
                />
              </div>
              <button
                onClick={openInsertRow}
                className="flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] text-emerald-300"
                title="新增一行数据"
              >
                <Plus className="w-3 h-3" /> 新增
              </button>
              <button
                onClick={() => handleExportSql(true)}
                className="flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200"
                title="导出当前表 SQL"
              >
                <Download className="w-3 h-3" /> 导出SQL
              </button>
              <button
                onClick={handleImportSql}
                className="flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200"
                title="导入 SQL 文件"
              >
                <Upload className="w-3 h-3" /> 导入SQL
              </button>
              <button
                onClick={handleBackup}
                className="flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] text-sky-300"
                title="备份当前数据库"
              >
                <HardDriveDownload className="w-3 h-3" /> 备份
              </button>
            </>
          )}
          <button
            onClick={() => (viewMode === 'profile' ? loadProfile() : loadData())}
            className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
            title="刷新"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="m-4 p-3 rounded border border-rose-500/40 bg-rose-500/10 text-xs text-rose-200">{error}</div>
      )}

      {/* Body */}
      <div className="flex-1 overflow-auto p-0">
        {viewMode === 'grid' && !error && (
          <table className="w-full text-left border-collapse text-xs font-mono">
            <thead className="sticky top-0 bg-slate-900 z-10 border-b border-slate-800">
              <tr>
                <th className="px-2.5 py-2 text-[10px] text-slate-500 border-r border-slate-800 w-10">#</th>
                {columns.map((c) => (
                  <th key={c} className="px-3 py-2 text-[11px] font-semibold text-sky-300 border-r border-slate-800 whitespace-nowrap">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr
                  key={ri}
                  onClick={() => setActiveRowIdx(ri)}
                  onContextMenu={(e) => openRowContextMenu(e, r, ri)}
                  className={`border-b border-slate-800/70 cursor-pointer ${
                    ri === activeRowIdx ? 'bg-sky-500/15' : ri % 2 === 1 ? 'bg-slate-900/30 hover:bg-slate-800/40' : 'hover:bg-slate-800/40'
                  }`}
                >
                  <td className="px-2.5 py-1.5 text-[10px] text-slate-500 border-r border-slate-800/70">{ri + 1}</td>
                  {columns.map((c) => {
                    const v = r[c];
                    return (
                      <td
                        key={c}
                        className={`px-3 py-1.5 border-r border-slate-800/70 whitespace-nowrap max-w-[260px] truncate ${
                          v === null ? 'text-slate-600 italic' : 'text-slate-200'
                        }`}
                        title={v === null ? 'NULL' : String(v)}
                      >
                        {v === null ? 'NULL' : String(v)}
                      </td>
                    );
                  })}
                </tr>
              ))}
              {rows.length === 0 && (
                <tr>
                  <td colSpan={Math.max(1, columns.length + 1)} className="text-center py-8 text-slate-500 font-sans">
                    当前表暂无数据（可点击上方「新增」或右击导入 SQL）
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}

        {viewMode === 'form' && !error && rows[activeRowIdx] && (
          <div className="p-4 max-w-2xl space-y-2">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs text-slate-400">
                记录 {activeRowIdx + 1} / {rows.length}
              </span>
              <div className="flex gap-2">
                <button
                  disabled={activeRowIdx <= 0}
                  onClick={() => setActiveRowIdx((i) => Math.max(0, i - 1))}
                  className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-xs"
                >
                  上一条
                </button>
                <button
                  disabled={activeRowIdx >= rows.length - 1}
                  onClick={() => setActiveRowIdx((i) => Math.min(rows.length - 1, i + 1))}
                  className="px-2.5 py-1 rounded bg-slate-800 disabled:opacity-40 text-xs"
                >
                  下一条
                </button>
              </div>
            </div>
            {columns.map((c) => (
              <div key={c} className="grid grid-cols-3 border border-slate-800 rounded overflow-hidden">
                <div className="px-3 py-2 bg-slate-900 text-xs font-mono text-sky-300 border-r border-slate-800">{c}</div>
                <div className="col-span-2 px-3 py-2 bg-slate-950 text-xs font-mono text-slate-200 break-all">
                  {rows[activeRowIdx][c] === null ? <span className="text-slate-600 italic">NULL</span> : String(rows[activeRowIdx][c])}
                </div>
              </div>
            ))}
          </div>
        )}

        {viewMode === 'json' && !error && (
          <pre className="p-4 text-xs font-mono text-emerald-300 leading-relaxed whitespace-pre-wrap">
            {JSON.stringify(rows, null, 2)}
          </pre>
        )}

        {viewMode === 'profile' && !error && (
          <div className="p-4 grid grid-cols-1 md:grid-cols-2 gap-3">
            {profiles.map((p) => (
              <div key={p.column} className="bg-slate-900 border border-slate-800 rounded-lg p-3.5 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-semibold text-white">{p.column}</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 font-mono">{p.data_type}</span>
                </div>
                <div className="grid grid-cols-3 gap-2 text-[11px]">
                  <div className="bg-slate-950 rounded p-2">
                    <div className="text-slate-500">空值占比</div>
                    <div className={`font-semibold ${p.null_pct > 20 ? 'text-amber-300' : 'text-emerald-300'}`}>
                      {p.null_pct}% ({p.null_count})
                    </div>
                  </div>
                  <div className="bg-slate-950 rounded p-2">
                    <div className="text-slate-500">唯一值基数</div>
                    <div className="font-semibold text-sky-300">{p.distinct_count}</div>
                  </div>
                  <div className="bg-slate-950 rounded p-2">
                    <div className="text-slate-500">总行数</div>
                    <div className="font-semibold text-slate-200">{p.total_count}</div>
                  </div>
                </div>
                {p.top_values.length > 0 && (
                  <div className="space-y-1 pt-1">
                    <div className="text-[10px] text-slate-500">高频值分布 Top 5</div>
                    {p.top_values.map((tv, idx) => (
                      <div key={idx} className="flex items-center gap-2 text-[11px]">
                        <span className="w-28 truncate font-mono text-slate-300" title={tv.value}>
                          {tv.value}
                        </span>
                        <div className="flex-1 h-2 bg-slate-950 rounded overflow-hidden">
                          <div className="h-full bg-sky-500/80" style={{ width: `${Math.max(4, tv.pct)}%` }} />
                        </div>
                        <span className="w-12 text-right text-slate-400">{tv.pct}%</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Footer tip */}
      {viewMode === 'grid' && (
        <div className="px-4 py-1.5 border-t border-slate-800 bg-slate-900/50 text-[10px] text-slate-500">
          提示：在任意数据行上点击鼠标右键，可修改数据、删除数据、复制 SQL/JSON、导出或备份。
        </div>
      )}

      {menu && <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} />}

      {/* Edit / Insert Row Modal */}
      {editModal && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="w-full max-w-xl max-h-[85vh] flex flex-col bg-slate-900 border border-slate-700 rounded-xl shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between px-5 py-3 border-b border-slate-800">
              <span className="text-sm font-semibold text-white">
                {editModal.mode === 'edit' ? `修改行数据 · ${objectName}` : `新增行数据 · ${objectName}`}
              </span>
              <button onClick={() => setEditModal(null)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-2.5 text-xs">
              {columns.map((c) => (
                <div key={c} className="grid grid-cols-3 items-center gap-2">
                  <label className="font-mono text-sky-300 truncate" title={c}>
                    {c} {pkCols.includes(c) ? '[PK]' : ''}
                  </label>
                  <input
                    value={editModal.draft[c] ?? ''}
                    onChange={(e) =>
                      setEditModal((m) => (m ? { ...m, draft: { ...m.draft, [c]: e.target.value } } : null))
                    }
                    className="col-span-2 bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 font-mono text-white"
                  />
                </div>
              ))}
            </div>
            <div className="flex items-center justify-between px-5 py-3 bg-slate-950/60 border-t border-slate-800">
              <span className="text-[11px] text-amber-300">提交后将生成预演 Diff 与效果说明，经人工审核执行</span>
              <div className="flex gap-2">
                <button onClick={() => setEditModal(null)} className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-white">
                  取消
                </button>
                <button
                  onClick={handleSaveModal}
                  className="px-4 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-xs font-medium text-white"
                >
                  生成变更并进入审核
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
