import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, History, RotateCcw, ShieldCheck, XCircle } from 'lucide-react';
import { api } from '../lib/api';
import type { AuditLogItem, MutationProposal } from '../lib/types';
import { RiskBadge, StatusBadge, renderSimpleMarkdown } from './BadgeHelpers';

interface Props {
  connId: string;
  selectedProposalId?: string | null;
  onProposalsChanged: () => void;
}

export const ReviewAuditCenterTab: React.FC<Props> = ({ connId, selectedProposalId, onProposalsChanged }) => {
  const [subTab, setSubTab] = useState<'reviews' | 'audit'>('reviews');
  const [proposals, setProposals] = useState<MutationProposal[]>([]);
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [activeId, setActiveId] = useState<string>('');
  const [comment, setComment] = useState('');
  const [confirmToken, setConfirmToken] = useState('');
  const [actionMsg, setActionMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const [p, l] = await Promise.all([api.listReviews(connId), api.listAuditLogs(connId)]);
    setProposals(p);
    setLogs(l);
    if (selectedProposalId && p.some((x) => x.id === selectedProposalId)) {
      setActiveId(selectedProposalId);
    } else if (!activeId && p.length > 0) {
      setActiveId(p[0].id);
    }
    onProposalsChanged();
  };

  useEffect(() => {
    load();
  }, [connId, selectedProposalId]);

  const active = proposals.find((p) => p.id === activeId) || null;

  const handleApprove = async () => {
    if (!active) return;
    setBusy(true);
    setActionMsg(null);
    try {
      const updated = await api.approveReview(active.id, {
        reviewer: 'local_admin',
        reviewer_comment: comment,
        confirm_token: confirmToken || undefined,
      });
      if (updated.status === 'DRIFT_ABORTED') {
        setActionMsg({ ok: false, text: `已触发行数漂移熔断并自动回滚：${updated.error_message}` });
      } else if (updated.status === 'EXECUTION_FAILED') {
        setActionMsg({ ok: false, text: `执行失败：${updated.error_message}` });
      } else {
        setActionMsg({ ok: true, text: `审批通过并已提交事务：${updated.post_verify_note}` });
      }
      setConfirmToken('');
      setComment('');
      await load();
    } catch (e) {
      setActionMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!active) return;
    setBusy(true);
    setActionMsg(null);
    try {
      await api.rejectReview(active.id, { reviewer: 'local_admin', reviewer_comment: comment || '人工审核驳回' });
      setActionMsg({ ok: true, text: '已驳回该变更提案，数据库未被修改。' });
      setComment('');
      await load();
    } finally {
      setBusy(false);
    }
  };

  const handleRollback = async () => {
    if (!active) return;
    setBusy(true);
    setActionMsg(null);
    try {
      const updated = await api.rollbackReview(active.id, {
        reviewer: 'local_admin',
        reason: comment || '人工一键回滚恢复前置快照',
      });
      setActionMsg({ ok: true, text: updated.post_verify_note || '已回滚完成' });
      await load();
    } catch (e) {
      setActionMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="h-full flex flex-col bg-slate-950 overflow-hidden">
      <div className="px-4 py-2.5 border-b border-slate-800 bg-slate-900 flex items-center justify-between">
        <div className="flex gap-2">
          <button
            onClick={() => setSubTab('reviews')}
            className={`px-3 py-1 rounded text-xs font-medium ${
              subTab === 'reviews' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            人工审核与变更预演 ({proposals.filter((p) => p.status === 'PENDING_REVIEW').length} 待审)
          </button>
          <button
            onClick={() => setSubTab('audit')}
            className={`flex items-center gap-1 px-3 py-1 rounded text-xs font-medium ${
              subTab === 'audit' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            <History className="w-3.5 h-3.5" /> 安全审计日志 ({logs.length})
          </button>
        </div>
        <button onClick={load} className="text-xs text-sky-400 hover:text-sky-300">
          刷新
        </button>
      </div>

      {subTab === 'audit' ? (
        <div className="flex-1 overflow-auto p-4">
          <table className="w-full text-left border-collapse text-xs font-mono">
            <thead className="sticky top-0 bg-slate-900 border-b border-slate-800 text-slate-400">
              <tr>
                <th className="px-3 py-2">时间</th>
                <th className="px-3 py-2">主体</th>
                <th className="px-3 py-2">动作</th>
                <th className="px-3 py-2">目标</th>
                <th className="px-3 py-2">结果</th>
                <th className="px-3 py-2">详情</th>
              </tr>
            </thead>
            <tbody>
              {logs.map((l) => (
                <tr key={l.id} className="border-b border-slate-800/60 hover:bg-slate-900/60">
                  <td className="px-3 py-2 text-slate-500 whitespace-nowrap">{l.created_at.slice(0, 19).replace('T', ' ')}</td>
                  <td className="px-3 py-2 text-sky-300">{l.actor}</td>
                  <td className="px-3 py-2 text-white">{l.action}</td>
                  <td className="px-3 py-2 text-slate-300 max-w-[180px] truncate">{l.target}</td>
                  <td className="px-3 py-2">
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] ${
                        l.outcome === 'BLOCKED' || l.outcome === 'ROLLBACK' || l.outcome === 'ERROR'
                          ? 'bg-rose-500/20 text-rose-300'
                          : 'bg-emerald-500/15 text-emerald-300'
                      }`}
                    >
                      {l.outcome}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-slate-400 max-w-[320px] truncate" title={JSON.stringify(l.detail)}>
                    {JSON.stringify(l.detail)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="flex-1 flex min-h-0 overflow-hidden">
          {/* Left list */}
          <div className="w-[300px] shrink-0 border-r border-slate-800 overflow-y-auto divide-y divide-slate-800/70">
            {proposals.length === 0 && (
              <div className="p-6 text-center text-xs text-slate-500">
                暂无变更提案。<br />可在右侧 AI 助手发起数据修改，或在 SQL 编辑器点击「提交变更预演与审批」。
              </div>
            )}
            {proposals.map((p) => (
              <button
                key={p.id}
                onClick={() => {
                  setActiveId(p.id);
                  setActionMsg(null);
                  setConfirmToken('');
                }}
                className={`w-full text-left p-3.5 transition ${
                  p.id === activeId ? 'bg-slate-800/90' : 'hover:bg-slate-900/70'
                }`}
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <RiskBadge risk={p.risk_level} />
                  <StatusBadge status={p.status} />
                </div>
                <div className="text-xs font-semibold text-white truncate">{p.title}</div>
                <div className="text-[11px] text-slate-400 mt-1 font-mono">
                  {p.operation_subtype} · {p.target_objects.join(', ')} · 影响 {p.expected_affected_count ?? '-'} 行
                </div>
              </button>
            ))}
          </div>

          {/* Right detail panel */}
          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            {!active ? (
              <div className="h-full flex items-center justify-center text-slate-500 text-sm">请选择一条变更提案查看预演详情</div>
            ) : (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3 bg-slate-900 border border-slate-800 rounded-lg p-4">
                  <div>
                    <div className="flex items-center gap-2 mb-1.5">
                      <RiskBadge risk={active.risk_level} />
                      <StatusBadge status={active.status} />
                      <span className="text-[11px] font-mono text-slate-500">{active.id}</span>
                    </div>
                    <h2 className="text-base font-semibold text-white">{active.title}</h2>
                    {active.business_intent && <p className="text-xs text-slate-400 mt-1">{active.business_intent}</p>}
                  </div>
                  <div className="flex gap-2 text-center">
                    <div className="bg-slate-950 border border-slate-800 rounded px-3 py-2">
                      <div className="text-[10px] text-slate-500">预演影响行数</div>
                      <div className="text-sm font-bold text-amber-300 font-mono">{active.expected_affected_count ?? '-'}</div>
                    </div>
                    <div className="bg-slate-950 border border-slate-800 rounded px-3 py-2">
                      <div className="text-[10px] text-slate-500">表总行数</div>
                      <div className="text-sm font-bold text-slate-200 font-mono">{active.table_total_count ?? '-'}</div>
                    </div>
                    <div className="bg-slate-950 border border-slate-800 rounded px-3 py-2">
                      <div className="text-[10px] text-slate-500">前置快照</div>
                      <div className="text-sm font-bold text-emerald-300 font-mono">{active.snapshot_row_count}</div>
                    </div>
                  </div>
                </div>

                {actionMsg && (
                  <div
                    className={`flex items-center gap-2 px-4 py-2.5 rounded border text-xs ${
                      actionMsg.ok
                        ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-200'
                        : 'bg-rose-500/10 border-rose-500/40 text-rose-200'
                    }`}
                  >
                    {actionMsg.ok ? <CheckCircle2 className="w-4 h-4" /> : <XCircle className="w-4 h-4" />}
                    <span>{actionMsg.text}</span>
                  </div>
                )}

                {/* Post-modification business effect explanation */}
                <div className="bg-slate-900 border border-sky-500/30 rounded-lg p-4">
                  <div className="text-xs font-semibold text-sky-300 mb-2 flex items-center gap-1.5">
                    <ShieldCheck className="w-4 h-4" />
                    《修改后业务效果说明》（基于确定性预演计算）
                  </div>
                  {renderSimpleMarkdown(active.impact_explanation)}
                </div>

                {/* Before vs After Cell-Level Diff Table */}
                {active.diff_rows.length > 0 && (
                  <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden">
                    <div className="px-4 py-2 border-b border-slate-800 text-xs font-semibold text-white">
                      逐行数据变更预览 (Before → After Diff，最多展示 50 行)
                    </div>
                    <div className="overflow-x-auto max-h-[260px]">
                      <table className="w-full text-left border-collapse text-xs font-mono">
                        <thead className="sticky top-0 bg-slate-950 border-b border-slate-800 text-slate-400">
                          <tr>
                            <th className="px-3 py-2">主键</th>
                            <th className="px-3 py-2">变更字段</th>
                            <th className="px-3 py-2 text-rose-300">修改前 (Before)</th>
                            <th className="px-3 py-2 text-emerald-300">修改后 (After)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {active.diff_rows.map((dr, i) => (
                            <tr key={i} className="border-b border-slate-800/60">
                              <td className="px-3 py-2 text-slate-300 whitespace-nowrap">{dr.pk}</td>
                              <td className="px-3 py-2 text-sky-300 whitespace-nowrap">{dr.changed_fields.join(', ')}</td>
                              <td className="px-3 py-2 text-rose-200 bg-rose-500/5 max-w-[260px] break-all">
                                {dr.before
                                  ? dr.changed_fields.map((f) => `${f}=${JSON.stringify(dr.before![f])}`).join('; ')
                                  : '(无，新增记录)'}
                              </td>
                              <td className="px-3 py-2 text-emerald-200 bg-emerald-500/5 max-w-[260px] break-all">
                                {dr.after
                                  ? dr.changed_fields.map((f) => `${f}=${JSON.stringify(dr.after![f])}`).join('; ')
                                  : '(记录将被删除)'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* Native Statement + Rollback SQL */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                    <div className="text-[11px] font-semibold text-amber-300 mb-1.5">待执行原生脚本</div>
                    <pre className="text-xs font-mono text-slate-200 whitespace-pre-wrap break-all">{active.statement}</pre>
                  </div>
                  <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                    <div className="text-[11px] font-semibold text-indigo-300 mb-1.5">预生成逆向回滚脚本</div>
                    <pre className="text-xs font-mono text-slate-300 whitespace-pre-wrap break-all max-h-36 overflow-auto">
                      {active.rollback_sql || '-- 无自动逆向 SQL（请提前做好物理备份）'}
                    </pre>
                  </div>
                </div>

                {/* Human Approval Actions */}
                {active.status === 'PENDING_REVIEW' && (
                  <div className="bg-slate-900 border border-amber-500/40 rounded-lg p-4 space-y-3">
                    {active.confirm_token_required && (
                      <div className="flex items-center gap-2 text-xs text-amber-200 bg-amber-500/10 border border-amber-500/30 rounded px-3 py-2">
                        <AlertTriangle className="w-4 h-4 shrink-0" />
                        <span>
                          当前为高风险变更 ({active.risk_level})，二次确认请输入:{' '}
                          <code className="px-1.5 py-0.5 rounded bg-slate-950 text-white font-bold">
                            {active.confirm_token_required}
                          </code>
                        </span>
                      </div>
                    )}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                      <input
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        placeholder="审核备注 / 驳回原因（写入不可篡改审计日志）"
                        className="bg-slate-950 border border-slate-700 rounded px-3 py-2 text-xs text-white"
                      />
                      {active.confirm_token_required && (
                        <input
                          value={confirmToken}
                          onChange={(e) => setConfirmToken(e.target.value)}
                          placeholder={`输入确认码 ${active.confirm_token_required}`}
                          className="bg-slate-950 border border-amber-500/50 rounded px-3 py-2 text-xs font-mono text-white"
                        />
                      )}
                    </div>
                    <div className="flex items-center justify-end gap-2">
                      <button
                        disabled={busy}
                        onClick={handleReject}
                        className="flex items-center gap-1 px-4 py-2 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-200"
                      >
                        <XCircle className="w-3.5 h-3.5" /> 驳回提案
                      </button>
                      <button
                        disabled={busy}
                        onClick={handleApprove}
                        className="flex items-center gap-1.5 px-4 py-2 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" /> 批准并在事务内执行
                      </button>
                    </div>
                  </div>
                )}

                {active.status === 'APPROVED_EXECUTED' && active.rollback_sql && (
                  <div className="flex items-center justify-between bg-indigo-500/10 border border-indigo-500/40 rounded-lg px-4 py-3">
                    <div className="text-xs text-indigo-200">
                      执行结果：{active.post_verify_note}
                    </div>
                    <button
                      disabled={busy}
                      onClick={handleRollback}
                      className="flex items-center gap-1.5 px-3.5 py-1.5 rounded bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white"
                    >
                      <RotateCcw className="w-3.5 h-3.5" /> 一键回滚至修改前快照
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
