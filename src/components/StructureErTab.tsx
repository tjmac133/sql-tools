import React, { useEffect, useState } from 'react';
import { AlertTriangle, KeyRound, Link2, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import type { ObjectSchema, VirtualRelation } from '../lib/types';
import { AccessBadge } from './BadgeHelpers';
import { IconButton } from './IconButton';

interface Props {
  connId: string;
  database?: string;
  objectName: string;
  objectNames: string[];
}

export const StructureErTab: React.FC<Props> = ({ connId, database, objectName, objectNames }) => {
  const [schema, setSchema] = useState<ObjectSchema | null>(null);
  const [relations, setRelations] = useState<VirtualRelation[]>([]);
  const [srcCol, setSrcCol] = useState('');
  const [tgtTbl, setTgtTbl] = useState('');
  const [tgtCol, setTgtCol] = useState('id');
  const [desc, setDesc] = useState('');

  const load = async () => {
    if (!connId) return;
    const rels = await api.listRelations(connId);
    setRelations(rels);
    if (objectName) {
      const sc = await api.getObjectSchema(connId, objectName, database);
      setSchema(sc);
      if (sc.columns.length > 0) setSrcCol(sc.columns[0].name);
    }
  };

  useEffect(() => {
    load();
  }, [connId, database, objectName]);

  const handleAddRelation = async () => {
    if (!objectName || !tgtTbl || !srcCol || !tgtCol) return;
    await api.addRelation(connId, {
      source_table: objectName,
      source_column: srcCol,
      target_table: tgtTbl,
      target_column: tgtCol,
      relation_type: 'N:1',
      description: desc || '人工补充逻辑外键关系',
    });
    setDesc('');
    load();
  };

  const handleDeleteRel = async (id: string) => {
    await api.deleteRelation(id);
    load();
  };

  return (
    <div className="h-full overflow-auto p-4 space-y-4 bg-slate-950">
      {schema ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-900 border border-slate-800 rounded-lg px-4 py-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="font-mono text-sm font-semibold text-white">{schema.name}</span>
              <span className="text-xs text-slate-400">{schema.object_type}</span>
              {schema.schema && (
                <span className="px-1.5 py-0.5 rounded bg-slate-800 text-[10px] font-mono text-sky-300">
                  schema: {schema.schema}
                </span>
              )}
              {schema.tablespace && (
                <span className="px-1.5 py-0.5 rounded bg-indigo-500/15 border border-indigo-500/30 text-[10px] font-mono text-indigo-300">
                  表空间: {schema.tablespace}
                </span>
              )}
              <AccessBadge level={schema.access_level} />
              {schema.comment && (
                <span className="text-xs text-emerald-300/90">— {schema.comment}</span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-400">列数: {schema.columns.length} · 索引: {schema.indexes.length} · 外键: {schema.foreign_keys.length}</span>
              <IconButton
                tooltip="刷新表结构与注释"
                tooltipAlign="right"
                onClick={load}
                className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </IconButton>
            </div>
          </div>

          {(() => {
            const hasZh = (s?: string) => Boolean(s && /[\u4e00-\u9fff]/.test(s));
            const noTblCmt = !hasZh(schema.comment);
            const noColCmtCnt = schema.columns.filter((c) => !hasZh(c.comment)).length;
            if (!noTblCmt && noColCmtCnt === 0) return null;
            return (
              <div className="flex items-start gap-2 px-3.5 py-2.5 rounded-lg border border-amber-500/35 bg-amber-500/10 text-xs text-amber-200">
                <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                <span>
                  <strong>中文注释缺失提示：</strong>
                  {noTblCmt ? '该表缺少中文表注释' : ''}
                  {noTblCmt && noColCmtCnt > 0 ? '，且 ' : ''}
                  {noColCmtCnt > 0 ? `有 ${noColCmtCnt}/${schema.columns.length} 个字段缺少中文注释` : ''}
                  。补充数据库注释或在「本地知识库」录入业务口径，可显著提升 AI 生成 SQL 的准确率。
                </span>
              </div>
            );
          })()}

          {/* Columns */}
          <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
            <div className="px-4 py-2 border-b border-slate-800 text-xs font-semibold text-slate-200">字段结构定义</div>
            <table className="w-full text-left border-collapse text-xs font-mono">
              <thead className="bg-slate-950/60 border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-3 py-2">字段名</th>
                  <th className="px-3 py-2">类型</th>
                  <th className="px-3 py-2">注释</th>
                  <th className="px-3 py-2">可空</th>
                  <th className="px-3 py-2">默认值</th>
                  <th className="px-3 py-2">AI 列策略</th>
                </tr>
              </thead>
              <tbody>
                {schema.columns.map((c) => {
                  const pol = schema.column_policies?.[c.name.toLowerCase()];
                  return (
                    <tr key={c.name} className="border-b border-slate-800/60">
                      <td className="px-3 py-2 text-sky-300 flex items-center gap-1.5">
                        {c.primary_key && <KeyRound className="w-3 h-3 text-amber-400" />}
                        {c.name}
                      </td>
                      <td className="px-3 py-2 text-slate-200">{c.data_type}</td>
                      <td className="px-3 py-2 font-sans text-[11px]">
                        {c.comment ? (
                          <span className="text-slate-300">{c.comment}</span>
                        ) : (
                          <span className="text-amber-400/70 italic">无注释</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-slate-400">{c.nullable ? 'YES' : 'NO'}</td>
                      <td className="px-3 py-2 text-slate-400">{c.default_value ?? '-'}</td>
                      <td className="px-3 py-2">
                        {pol?.policy === 'BLOCK' ? (
                          <span className="px-1.5 py-0.5 rounded text-[10px] bg-rose-500/20 text-rose-300 border border-rose-500/40">
                            BLOCK 禁止读取
                          </span>
                        ) : pol?.policy === 'MASK' ? (
                          <span className="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/20 text-amber-300 border border-amber-500/40">
                            MASK ({pol.mask_type})
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">PLAIN 明文</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* DDL */}
          <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
            <div className="px-4 py-2 border-b border-slate-800 text-xs font-semibold text-slate-200">原生 DDL 定义</div>
            <pre className="p-3 text-xs font-mono text-emerald-300 overflow-x-auto whitespace-pre-wrap">{schema.ddl || '-- 无 DDL'}</pre>
          </div>
        </>
      ) : (
        <div className="text-xs text-slate-500">请在左侧选择对象查看结构定义。</div>
      )}

      {/* Virtual foreign keys synced to SAG2 */}
      <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
        <div className="px-4 py-2.5 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-semibold text-white">
            <Link2 className="w-3.5 h-3.5 text-sky-400" />
            逻辑外键 / ER 关系图谱（自动同步给多跳检索引擎）
          </div>
        </div>
        <div className="p-4 space-y-3">
          {relations.map((r) => (
            <div key={r.id} className="flex items-center justify-between bg-slate-950 border border-slate-800 rounded px-3 py-2 text-xs">
              <div className="flex items-center gap-2 font-mono">
                <span className="text-sky-300">
                  {r.source_table}.{r.source_column}
                </span>
                <span className="text-slate-500">──({r.relation_type})──▶</span>
                <span className="text-emerald-300">
                  {r.target_table}.{r.target_column}
                </span>
                <span className="text-slate-400 font-sans ml-2">{r.description}</span>
              </div>
              <button onClick={() => handleDeleteRel(r.id)} className="text-slate-500 hover:text-rose-400">
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}

          {objectName && (
            <div className="grid grid-cols-1 md:grid-cols-5 gap-2 pt-2 border-t border-slate-800 text-xs">
              <input
                value={srcCol}
                onChange={(e) => setSrcCol(e.target.value)}
                placeholder={`${objectName} 字段`}
                className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 font-mono"
              />
              <select
                value={tgtTbl}
                onChange={(e) => setTgtTbl(e.target.value)}
                className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 font-mono"
              >
                {objectNames.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <input
                value={tgtCol}
                onChange={(e) => setTgtCol(e.target.value)}
                placeholder="目标字段 (id)"
                className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 font-mono"
              />
              <input
                value={desc}
                onChange={(e) => setDesc(e.target.value)}
                placeholder="关系语义描述"
                className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5"
              />
              <button
                onClick={handleAddRelation}
                className="flex items-center justify-center gap-1 bg-sky-600 hover:bg-sky-500 text-white rounded px-3 py-1.5"
              >
                <Plus className="w-3.5 h-3.5" /> 添加逻辑外键
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
