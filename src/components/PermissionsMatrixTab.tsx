import React, { useEffect, useState } from 'react';
import { ChevronDown, ChevronRight, Save, ShieldCheck, Wand2 } from 'lucide-react';
import { api } from '../lib/api';
import type { AccessLevel, ColumnPolicyMode, MaskType, PermissionTable } from '../lib/types';

interface Props {
  connId: string;
  database?: string;
  onSaved: () => void;
}

export const PermissionsMatrixTab: React.FC<Props> = ({ connId, database, onSaved }) => {
  const [tables, setTables] = useState<PermissionTable[]>([]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');

  const load = async () => {
    if (!connId) return;
    const res = await api.getPermissions(connId, database);
    setTables(res.tables);
  };

  useEffect(() => {
    load();
  }, [connId, database]);

  const updateAccess = (tname: string, level: AccessLevel) => {
    setTables((prev) => prev.map((t) => (t.object_name === tname ? { ...t, access_level: level } : t)));
  };

  const updateCol = (tname: string, cname: string, patch: { policy?: ColumnPolicyMode; mask_type?: MaskType }) => {
    setTables((prev) =>
      prev.map((t) =>
        t.object_name !== tname
          ? t
          : {
              ...t,
              columns: t.columns.map((c) => (c.column_name === cname ? { ...c, ...patch } : c)),
            }
      )
    );
  };

  const handleAutoDetect = async () => {
    const res = await api.autoDetectPermissions(connId);
    const recMap = new Map(res.recommendations.map((r) => [r.object_name, r.columns]));
    setTables((prev) =>
      prev.map((t) => {
        const recs = recMap.get(t.object_name);
        if (!recs) return t;
        const rByCol = new Map(recs.map((c) => [c.column_name, c]));
        return {
          ...t,
          columns: t.columns.map((c) => {
            const hit = rByCol.get(c.column_name);
            if (hit && hit.policy !== 'PLAIN') {
              return { ...c, policy: hit.policy, mask_type: hit.mask_type, reason: hit.reason };
            }
            return c;
          }),
        };
      })
    );
    setMessage(`智能识别完成：已标记 ${res.recommendations.length} 张表中的敏感列，请点击「保存并重建知识索引」生效`);
  };

  const handleSave = async () => {
    setSaving(true);
    setMessage('');
    try {
      const res = await api.savePermissions(connId, tables);
      const sync = res.sag2_sync as { indexed_schemas?: number; excluded_none_tables?: number };
      setMessage(
        `权限策略已保存！知识索引已同步更新（已索引 ${sync.indexed_schemas ?? 0} 张表，物理排除 ${sync.excluded_none_tables ?? 0} 张 NONE 表）`
      );
      onSaved();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="h-full overflow-auto p-4 space-y-4 bg-slate-950">
      <div className="flex flex-wrap items-center justify-between gap-3 bg-slate-900 border border-slate-800 rounded-lg px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-emerald-400" />
            细粒度访问授权与敏感字段脱敏矩阵
          </h2>
          <p className="text-[11px] text-slate-400 mt-0.5">
            `NONE` 表既不会进入知识索引，也会在 SQLGuard AST 网关被物理拦截；`BLOCK` 字段严禁 AI 读取；`MASK` 字段本地脱敏后再传给模型。
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={handleAutoDetect}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded border border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20 text-xs text-amber-200"
          >
            <Wand2 className="w-3.5 h-3.5" /> 一键识别敏感列
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white"
          >
            <Save className="w-3.5 h-3.5" /> {saving ? '保存中...' : '保存并重建知识索引'}
          </button>
        </div>
      </div>

      {message && (
        <div className="px-4 py-2 rounded border border-emerald-500/40 bg-emerald-500/10 text-xs text-emerald-200">{message}</div>
      )}

      <div className="space-y-2">
        {tables.map((t) => {
          const isOpen = Boolean(expanded[t.object_name]);
          const sensitiveCount = t.columns.filter((c) => c.policy !== 'PLAIN').length;
          return (
            <div key={t.object_name} className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
              <div className="px-4 py-2.5 flex items-center justify-between gap-3">
                <button
                  onClick={() => setExpanded((e) => ({ ...e, [t.object_name]: !isOpen }))}
                  className="flex items-center gap-2 text-left min-w-0"
                >
                  {isOpen ? <ChevronDown className="w-4 h-4 text-slate-400" /> : <ChevronRight className="w-4 h-4 text-slate-400" />}
                  <span className="font-mono text-xs font-semibold text-white">{t.object_name}</span>
                  <span className="text-[11px] text-slate-500">
                    {t.columns.length} 列 · {t.row_count ?? '-'} 行
                  </span>
                  {sensitiveCount > 0 && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/15 text-amber-300 border border-amber-500/30">
                      {sensitiveCount} 个受控敏感列
                    </span>
                  )}
                </button>

                <div className="flex items-center gap-1.5">
                  {(
                    [
                      ['NONE', '禁止 AI'],
                      ['METADATA_ONLY', '仅元数据'],
                      ['READ_DATA', '只读脱敏'],
                      ['PROPOSE_WRITE', '可提变更(需审)'],
                    ] as Array<[AccessLevel, string]>
                  ).map(([lvl, label]) => {
                    const active = t.access_level === lvl;
                    const activeCls =
                      lvl === 'NONE'
                        ? 'bg-rose-600 text-white border-rose-500'
                        : lvl === 'PROPOSE_WRITE'
                        ? 'bg-amber-600 text-white border-amber-500'
                        : lvl === 'READ_DATA'
                        ? 'bg-sky-600 text-white border-sky-500'
                        : 'bg-slate-600 text-white border-slate-500';
                    return (
                      <button
                        key={lvl}
                        onClick={() => updateAccess(t.object_name, lvl)}
                        className={`px-2 py-1 text-[11px] rounded border transition ${
                          active ? activeCls : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-white'
                        }`}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {isOpen && (
                <div className="border-t border-slate-800 bg-slate-950/60 p-3">
                  <table className="w-full text-left border-collapse text-xs font-mono">
                    <thead className="text-[11px] text-slate-500 border-b border-slate-800">
                      <tr>
                        <th className="px-2 py-1.5">字段名</th>
                        <th className="px-2 py-1.5">类型</th>
                        <th className="px-2 py-1.5">访问策略</th>
                        <th className="px-2 py-1.5">脱敏规则</th>
                        <th className="px-2 py-1.5">说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {t.columns.map((c) => (
                        <tr key={c.column_name} className="border-b border-slate-800/50">
                          <td className="px-2 py-1.5 text-sky-300">{c.column_name}</td>
                          <td className="px-2 py-1.5 text-slate-400">{c.data_type}</td>
                          <td className="px-2 py-1.5">
                            <select
                              value={c.policy}
                              onChange={(e) => updateCol(t.object_name, c.column_name, { policy: e.target.value as ColumnPolicyMode })}
                              className="bg-slate-900 border border-slate-700 rounded px-2 py-0.5 text-[11px] text-white"
                            >
                              <option value="PLAIN">PLAIN (明文)</option>
                              <option value="MASK">MASK (本地脱敏)</option>
                              <option value="BLOCK">BLOCK (严禁读取)</option>
                            </select>
                          </td>
                          <td className="px-2 py-1.5">
                            <select
                              disabled={c.policy !== 'MASK'}
                              value={c.mask_type}
                              onChange={(e) => updateCol(t.object_name, c.column_name, { mask_type: e.target.value as MaskType })}
                              className="bg-slate-900 border border-slate-700 rounded px-2 py-0.5 text-[11px] text-white disabled:opacity-30"
                            >
                              <option value="PHONE">PHONE (138****5678)</option>
                              <option value="ID_CARD">ID_CARD (证件脱敏)</option>
                              <option value="EMAIL">EMAIL (邮箱脱敏)</option>
                              <option value="NAME">NAME (姓名脱敏)</option>
                              <option value="AMOUNT">AMOUNT (区间化)</option>
                              <option value="HASH">HASH (不可逆摘要)</option>
                              <option value="PARTIAL">PARTIAL (首尾保留)</option>
                            </select>
                          </td>
                          <td className="px-2 py-1.5 text-slate-400 font-sans text-[11px]">{c.reason || '-'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
