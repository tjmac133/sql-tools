import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Bot,
  BrainCircuit,
  Check,
  Code2,
  Copy,
  History,
  Loader2,
  MessageSquare,
  MessageSquarePlus,
  Network,
  Send,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { copyTextToClipboard } from '../lib/fileUtils';
import type { CopilotResponse, MutationProposal } from '../lib/types';
import { RiskBadge, StatusBadge, renderSimpleMarkdown } from './BadgeHelpers';
import { IconButton } from './IconButton';

interface MessageItem {
  role: 'user' | 'assistant';
  content: string;
  response?: CopilotResponse;
  ts?: number;
  feedback?: 'good' | 'bad';
  feedbackNote?: string;
}

interface ChatSession {
  id: string;
  title: string;
  connectionId: string;
  database?: string;
  updatedAt: number;
  messages: MessageItem[];
}

const STORAGE_KEY = 'sql_tools_ai_sessions_v1';
const MAX_SESSIONS = 50;

const WELCOME_MESSAGE: MessageItem = {
  role: 'assistant',
  content:
    '你好！我是 **sql-tools AI 助手**（已接入 **本地表结构知识库** 与 **强制人工审核护栏**）。\n\n- 知识库仅采集**表信息、字段、索引与表关系**（不含表内行数据），并受上下文长度限制保护；需要查具体数据时，我会按需发起只读查询。\n- 所有数据修改均不直接执行，必须经人工审核确认后才提交事务。',
};

function createNewSession(connId: string, database?: string): ChatSession {
  return {
    id: `chat_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    title: '新对话',
    connectionId: connId,
    database,
    updatedAt: Date.now(),
    messages: [{ ...WELCOME_MESSAGE, ts: Date.now() }],
  };
}

function loadSessionsFromStorage(connId: string, database?: string): ChatSession[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) {
        return parsed;
      }
    }
  } catch {
    // ignore corrupted storage
  }
  return [createNewSession(connId, database)];
}

function formatSessionTime(ts: number): string {
  const d = new Date(ts);
  const now = new Date();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  if (d.toDateString() === now.toDateString()) {
    return `${hh}:${mm}`;
  }
  return `${d.getMonth() + 1}-${d.getDate()} ${hh}:${mm}`;
}

interface Props {
  width?: number;
  connId: string;
  database?: string;
  onInspectProposal: (prop: MutationProposal) => void;
  onProposalCreated: () => void;
  onKnowledgeUpdated?: () => void;
  onOpenSqlInNewTab: (sql: string, connectionId: string, title?: string) => void;
}

export const AiCopilotDrawer: React.FC<Props> = ({
  width = 400,
  connId,
  database,
  onInspectProposal,
  onProposalCreated,
  onKnowledgeUpdated,
  onOpenSqlInNewTab,
}) => {
  const [sessions, setSessions] = useState<ChatSession[]>(() => loadSessionsFromStorage(connId, database));
  const [activeSessionId, setActiveSessionId] = useState<string>(() => {
    const initial = loadSessionsFromStorage(connId, database);
    return initial[0].id;
  });
  const [showHistory, setShowHistory] = useState(false);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [badFeedbackIdx, setBadFeedbackIdx] = useState<number | null>(null);
  const [correctionText, setCorrectionText] = useState('');
  const [submittingFbIdx, setSubmittingFbIdx] = useState<number | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const messagesListRef = useRef<HTMLDivElement>(null);

  const handleCopy = async (key: string, text: string) => {
    const ok = await copyTextToClipboard(text);
    if (ok) {
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1500);
    }
  };

  const formatQueryRowsAsTsv = (columns: string[], rows: Record<string, unknown>[]) => {
    const header = columns.join('\t');
    const body = rows.map((r) =>
      columns
        .map((c) => {
          const val = r[c];
          if (val === null || val === undefined) return 'NULL';
          return String(val).replace(/[\t\r\n]+/g, ' ');
        })
        .join('\t')
    );
    return [header, ...body].join('\n');
  };

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) || sessions[0],
    [sessions, activeSessionId]
  );

  // Persist sessions to localStorage
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(sessions.slice(0, MAX_SESSIONS)));
    } catch {
      // ignore quota errors
    }
  }, [sessions]);

  // Scroll ONLY the messages container (never use scrollIntoView, which scrolls overflow-hidden ancestors!)
  useEffect(() => {
    const el = messagesListRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [activeSession?.messages.length, loading, activeSessionId]);

  const handleNewChat = () => {
    const fresh = createNewSession(connId, database);
    setSessions((prev) => [fresh, ...prev].slice(0, MAX_SESSIONS));
    setActiveSessionId(fresh.id);
    setShowHistory(false);
    setInput('');
  };

  const handleSelectSession = (id: string) => {
    setActiveSessionId(id);
    setShowHistory(false);
  };

  const handleDeleteSession = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setSessions((prev) => {
      const remaining = prev.filter((s) => s.id !== id);
      if (remaining.length === 0) {
        const fresh = createNewSession(connId, database);
        setActiveSessionId(fresh.id);
        return [fresh];
      }
      if (activeSessionId === id) {
        setActiveSessionId(remaining[0].id);
      }
      return remaining;
    });
  };

  const handleClearAllHistory = () => {
    if (!window.confirm('确定清空所有历史对话吗？')) return;
    const fresh = createNewSession(connId, database);
    setSessions([fresh]);
    setActiveSessionId(fresh.id);
    setShowHistory(false);
  };

  const sendMessage = async (text: string) => {
    const msg = text.trim();
    if (!msg || !connId || loading || !activeSession) return;

    const targetSessionId = activeSession.id;
    const historyPayload = activeSession.messages.map((m) => ({ role: m.role, content: m.content }));
    const userMsg: MessageItem = { role: 'user', content: msg, ts: Date.now() };

    setSessions((prev) => {
      const updated = prev.map((s) => {
        if (s.id !== targetSessionId) return s;
        const isFirstUserMsg = !s.messages.some((m) => m.role === 'user');
        const nextTitle = isFirstUserMsg ? (msg.length > 22 ? `${msg.slice(0, 22)}...` : msg) : s.title;
        return {
          ...s,
          title: nextTitle,
          connectionId: connId,
          database: database || s.database,
          updatedAt: Date.now(),
          messages: [...s.messages, userMsg],
        };
      });
      // Move active session to top
      const target = updated.find((s) => s.id === targetSessionId);
      const others = updated.filter((s) => s.id !== targetSessionId);
      return target ? [target, ...others] : updated;
    });

    setInput('');
    setShowHistory(false);
    setLoading(true);
    try {
      const res = await api.copilotChat(connId, msg, historyPayload, database);
      const assistantMsg: MessageItem = { role: 'assistant', content: res.reply, response: res, ts: Date.now() };
      setSessions((prev) =>
        prev.map((s) =>
          s.id === targetSessionId
            ? { ...s, updatedAt: Date.now(), messages: [...s.messages, assistantMsg] }
            : s
        )
      );
      if (res.proposals && res.proposals.length > 0) {
        onProposalCreated();
      }
      if (msg.includes('知识') || msg.includes('学习')) {
        onKnowledgeUpdated?.();
      }
    } catch (e) {
      const errMsg: MessageItem = {
        role: 'assistant',
        content: `请求失败：${(e as Error).message}`,
        ts: Date.now(),
      };
      setSessions((prev) =>
        prev.map((s) =>
          s.id === targetSessionId ? { ...s, updatedAt: Date.now(), messages: [...s.messages, errMsg] } : s
        )
      );
    } finally {
      setLoading(false);
    }
  };

  const handleFeedback = async (msgIdx: number, rating: 'good' | 'bad', correctionNote?: string) => {
    if (!connId || !activeSession) return;
    const msg = activeSession.messages[msgIdx];
    if (!msg || msg.role !== 'assistant') return;
    // Find nearest preceding user prompt
    let userQuery = activeSession.title || '数据库查询';
    for (let i = msgIdx - 1; i >= 0; i--) {
      if (activeSession.messages[i].role === 'user') {
        userQuery = activeSession.messages[i].content;
        break;
      }
    }
    const primarySql =
      msg.response?.generated_scripts?.[0]?.script ||
      msg.response?.query_results?.[0]?.sql ||
      msg.response?.proposals?.[0]?.statement ||
      undefined;

    setSubmittingFbIdx(msgIdx);
    try {
      const res = await api.copilotFeedback({
        connection_id: connId,
        database: database || activeSession.database,
        rating,
        user_query: userQuery,
        assistant_reply: msg.content,
        sql: primarySql,
        correction_note: correctionNote?.trim() || undefined,
      });
      const targetSid = activeSession.id;
      setSessions((prev) =>
        prev.map((s) => {
          if (s.id !== targetSid) return s;
          return {
            ...s,
            messages: s.messages.map((m, i) =>
              i === msgIdx ? { ...m, feedback: rating, feedbackNote: res.message } : m
            ),
          };
        })
      );
      setBadFeedbackIdx(null);
      setCorrectionText('');
      onKnowledgeUpdated?.();
    } catch {
      // ignore transient error
    } finally {
      setSubmittingFbIdx(null);
    }
  };

  const messages = activeSession?.messages || [];

  return (
    <aside style={{ width }} className="shrink-0 bg-slate-900 border-l border-slate-800 flex flex-col relative">
      {/* Header */}
      <div className="px-3 py-2 border-b border-slate-800 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-white min-w-0">
            <Bot className="w-4 h-4 text-sky-400 shrink-0" />
            <span className="truncate">AI 助手</span>
            {database && (
              <span
                className="px-1.5 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/30 text-[10px] font-mono text-emerald-300 truncate max-w-[110px]"
                title={`当前知识库与查询作用域：${database}（不跨库）`}
              >
                {database}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <IconButton
              tooltip="同步当前库表结构与表关系知识（不含行数据）"
              tooltipAlign="right"
              onClick={() => sendMessage('分析当前数据库并建立表结构知识')}
              disabled={loading || !connId}
              className="p-1.5 rounded bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-emerald-200 disabled:opacity-40"
            >
              <BrainCircuit className="w-3.5 h-3.5" />
            </IconButton>
            <IconButton
              tooltip="开启新对话"
              tooltipAlign="right"
              onClick={handleNewChat}
              disabled={loading}
              className="p-1.5 rounded bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/35 text-sky-200 disabled:opacity-40"
            >
              <MessageSquarePlus className="w-3.5 h-3.5" />
            </IconButton>
            <IconButton
              tooltip={`历史对话 (${sessions.length})`}
              tooltipAlign="right"
              badge={sessions.length > 1 ? sessions.length : undefined}
              onClick={() => setShowHistory((v) => !v)}
              className={`p-1.5 rounded border ${
                showHistory
                  ? 'bg-slate-800 border-sky-500/50 text-sky-300'
                  : 'bg-slate-950/60 border-slate-700 hover:bg-slate-800 text-slate-300'
              }`}
            >
              <History className="w-3.5 h-3.5" />
            </IconButton>
          </div>
        </div>

        {/* Active session title */}
        <div className="flex items-center justify-between gap-2">
          <span
            className="text-[11px] text-slate-400 truncate flex-1"
            title={activeSession?.title || '新对话'}
          >
            当前：{activeSession?.title || '新对话'}
          </span>
        </div>
      </div>

      {/* Collapsible History Drawer Overlay */}
      {showHistory && (
        <div className="absolute inset-x-0 top-[76px] bottom-0 z-20 bg-slate-950/95 backdrop-blur-sm border-t border-slate-800 flex flex-col">
          <div className="px-3 py-2 border-b border-slate-800 flex items-center justify-between">
            <span className="text-xs font-semibold text-white flex items-center gap-1.5">
              <History className="w-3.5 h-3.5 text-sky-400" />
              历史对话 ({sessions.length})
            </span>
            <div className="flex items-center gap-2">
              {sessions.length > 1 && (
                <button
                  type="button"
                  onClick={handleClearAllHistory}
                  className="text-[10px] text-slate-400 hover:text-rose-400 transition"
                >
                  清空全部
                </button>
              )}
              <button
                type="button"
                onClick={() => setShowHistory(false)}
                className="text-slate-400 hover:text-white p-0.5 rounded"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-slate-800/70">
            {sessions.map((s) => {
              const isAct = s.id === activeSession?.id;
              const userTurns = s.messages.filter((m) => m.role === 'user').length;
              return (
                <div
                  key={s.id}
                  onClick={() => handleSelectSession(s.id)}
                  className={`px-3 py-2.5 flex items-start justify-between gap-2 cursor-pointer transition ${
                    isAct ? 'bg-sky-600/15 border-l-2 border-sky-400' : 'hover:bg-slate-900'
                  }`}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-1.5">
                      <MessageSquare className={`w-3 h-3 shrink-0 ${isAct ? 'text-sky-400' : 'text-slate-500'}`} />
                      <span className={`text-xs truncate ${isAct ? 'text-white font-medium' : 'text-slate-200'}`}>
                        {s.title}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-slate-500">
                      <span>{formatSessionTime(s.updatedAt)}</span>
                      <span>· {userTurns} 轮提问</span>
                      {s.database && (
                        <span className="px-1 rounded bg-slate-800 text-emerald-300/90 font-mono truncate max-w-[100px]">
                          {s.database}
                        </span>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => handleDeleteSession(s.id, e)}
                    className="p-1 rounded text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 shrink-0 transition"
                    title="删除该对话"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Messages */}
      <div ref={messagesListRef} className="flex-1 overflow-y-auto p-3 space-y-3">
        {messages.map((m, idx) => (
          <div key={idx} className={`group flex flex-col ${m.role === 'user' ? 'items-end' : 'items-start'}`}>
            <div
              className={`max-w-[96%] rounded-lg px-3 py-2 text-xs select-text ${
                m.role === 'user'
                  ? 'bg-sky-600 text-white whitespace-pre-wrap break-words'
                  : 'bg-slate-950 border border-slate-800 text-slate-200'
              }`}
            >
              {m.role === 'user'
                ? m.content
                : renderSimpleMarkdown(m.content, {
                    onOpenSql: (sql) => onOpenSqlInNewTab(sql, connId, 'AI 生成 SQL'),
                  })}

              {/* Knowledge trace pill */}
              {m.response?.sag2_trace && (
                <div className="mt-2 pt-2 border-t border-slate-800 flex flex-wrap items-center gap-1 text-[10px] text-slate-400">
                  <Network className="w-3 h-3 text-sky-400" />
                  <span>知识库命中 {m.response.sag2_trace.evidence_chunks.length} 条</span>
                  <span className="text-emerald-400">{m.response.sag2_trace.latency_ms}ms</span>
                </div>
              )}

              {/* Blocked events */}
              {m.response?.blocked_events?.map((be, bi) => (
                <div key={bi} className="mt-2 p-2 rounded bg-rose-500/10 border border-rose-500/40 text-[11px] text-rose-200 flex gap-1.5">
                  <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-0.5 text-rose-400" />
                  <span>{be.error}</span>
                </div>
              ))}

              {/* Inline Read Query Tables + Copy & Open in New SQL Tab */}
              {m.response?.query_results?.map((qr, qi) => (
                <div key={qi} className="mt-2 border border-slate-800 rounded overflow-hidden">
                  <div className="px-2 py-1 bg-slate-900 text-[10px] text-slate-400 flex flex-wrap items-center justify-between gap-1.5">
                    <span>
                      只读查询 · {qr.row_count} 行
                      {qr.masked_notes && qr.masked_notes.length > 0 ? ` · 已脱敏 ${qr.masked_notes.length} 列` : ''}
                    </span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() => handleCopy(`qr-sql-${idx}-${qi}`, qr.sql)}
                        className="flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white whitespace-nowrap transition"
                        title="复制查询 SQL"
                      >
                        {copiedKey === `qr-sql-${idx}-${qi}` ? (
                          <Check className="w-3 h-3 text-emerald-400" />
                        ) : (
                          <Copy className="w-3 h-3" />
                        )}
                        {copiedKey === `qr-sql-${idx}-${qi}` ? '已复制' : '复制 SQL'}
                      </button>
                      {qr.rows.length > 0 && (
                        <button
                          type="button"
                          onClick={() => handleCopy(`qr-tbl-${idx}-${qi}`, formatQueryRowsAsTsv(qr.columns, qr.rows))}
                          className="flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white whitespace-nowrap transition"
                          title="复制结果表格 (TSV，可直接粘贴到 Excel)"
                        >
                          {copiedKey === `qr-tbl-${idx}-${qi}` ? (
                            <Check className="w-3 h-3 text-emerald-400" />
                          ) : (
                            <Copy className="w-3 h-3" />
                          )}
                          {copiedKey === `qr-tbl-${idx}-${qi}` ? '已复制' : '复制表格'}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => onOpenSqlInNewTab(qr.sql, connId, 'AI 生成查询')}
                        className="flex items-center gap-0.5 text-sky-400 hover:text-sky-300 whitespace-nowrap"
                      >
                        <Code2 className="w-3 h-3" /> 新标签打开
                      </button>
                    </div>
                  </div>
                  <div className="overflow-x-auto max-h-40">
                    <table className="w-full text-[10px] font-mono text-left select-text">
                      <thead className="bg-slate-900/70">
                        <tr>
                          {qr.columns.map((c) => (
                            <th key={c} className="px-2 py-1 text-sky-300 whitespace-nowrap">
                              {c}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {qr.rows.slice(0, 6).map((r, ri) => (
                          <tr key={ri} className="border-t border-slate-800/70">
                            {qr.columns.map((c) => (
                              <td key={c} className="px-2 py-1 text-slate-200 whitespace-nowrap">
                                {r[c] === null ? 'NULL' : String(r[c])}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}

              {/* Generated Scripts */}
              {m.response?.generated_scripts && m.response.generated_scripts.length > 0 && (
                <div className="mt-2 space-y-2">
                  {m.response.generated_scripts.map((sc, si) => (
                    <div key={si} className="border border-sky-500/35 bg-sky-500/5 rounded-md overflow-hidden">
                      <div className="px-2.5 py-1.5 bg-slate-900/90 border-b border-slate-800 flex items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-sky-200 truncate">{sc.title}</span>
                        <span className="text-[9px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 shrink-0">
                          {sc.source === 'llm_with_sag2' ? '大模型+知识库' : '本地知识库'}
                        </span>
                      </div>
                      <pre className="p-2 text-[11px] font-mono text-emerald-300 overflow-x-auto whitespace-pre-wrap select-text">
                        {sc.script}
                      </pre>
                      <div className="px-2.5 py-1.5 bg-slate-900/60 border-t border-slate-800 flex items-center justify-between gap-2">
                        <span className="text-[10px] text-slate-400 truncate">{sc.explanation}</span>
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => handleCopy(`script-${idx}-${si}`, sc.script)}
                            className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10px] transition ${
                              copiedKey === `script-${idx}-${si}`
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : 'bg-slate-800 hover:bg-slate-700 text-slate-200'
                            }`}
                            title="复制 SQL"
                          >
                            {copiedKey === `script-${idx}-${si}` ? (
                              <Check className="w-3 h-3 text-emerald-400" />
                            ) : (
                              <Copy className="w-3 h-3" />
                            )}
                            <span>{copiedKey === `script-${idx}-${si}` ? '已复制' : '复制 SQL'}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => onOpenSqlInNewTab(sc.script, connId, sc.title.slice(0, 14))}
                            className="flex items-center gap-0.5 px-2 py-0.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-[10px]"
                          >
                            <Code2 className="w-3 h-3" /> 新标签打开
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Embedded Mutation Proposal Cards */}
              {m.response?.proposals?.map((prop) => (
                <div key={prop.id} className="mt-2.5 p-2.5 rounded-md bg-amber-500/10 border border-amber-500/40 space-y-1.5">
                  <div className="flex items-center justify-between gap-1">
                    <RiskBadge risk={prop.risk_level} />
                    <StatusBadge status={prop.status} />
                  </div>
                  <div className="font-semibold text-white text-[12px]">{prop.title}</div>
                  <div className="text-[11px] text-amber-100/90">
                    预演影响 <strong>{prop.expected_affected_count ?? '-'}</strong> 行 · 已生成 Before/After Diff 与效果说明
                  </div>
                  <div className="flex items-center gap-1.5">
                    {prop.statement && (
                      <button
                        type="button"
                        onClick={() => handleCopy(`prop-${prop.id}`, prop.statement)}
                        className="flex items-center justify-center gap-1 px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] shrink-0 transition"
                        title="复制变更 SQL"
                      >
                        {copiedKey === `prop-${prop.id}` ? (
                          <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                        <span>{copiedKey === `prop-${prop.id}` ? '已复制' : '复制 SQL'}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onInspectProposal(prop)}
                      className="flex-1 flex items-center justify-center gap-1 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[11px] font-medium"
                    >
                      前往审核中心查看 Diff 并审批 <ArrowUpRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}

              {/* Assistant Message Action Bar: Copy Full Reply + Human Feedback (👍 Good / 👎 Bad) */}
              {m.role === 'assistant' && (
                <div className="mt-2 pt-2 border-t border-slate-800/80 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <button
                        type="button"
                        onClick={() => handleCopy(`msg-${idx}`, m.content)}
                        className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10px] border transition ${
                          copiedKey === `msg-${idx}`
                            ? 'bg-emerald-500/20 border-emerald-500/50 text-emerald-300 font-medium'
                            : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-sky-300 hover:border-sky-500/40'
                        }`}
                        title="复制整条回复内容"
                      >
                        {copiedKey === `msg-${idx}` ? (
                          <Check className="w-3 h-3 text-emerald-400" />
                        ) : (
                          <Copy className="w-3 h-3" />
                        )}
                        {copiedKey === `msg-${idx}` ? '已复制' : '复制'}
                      </button>
                      {idx > 0 && (
                        <>
                          <button
                            type="button"
                            disabled={submittingFbIdx === idx}
                            onClick={() => handleFeedback(idx, 'good')}
                            className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10px] border transition ${
                              m.feedback === 'good'
                                ? 'bg-emerald-500/20 border-emerald-500/50 text-emerald-300 font-medium'
                                : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-emerald-300 hover:border-emerald-500/40'
                            }`}
                            title="标记为好：记入当前库知识库作为正例，后续优先参考"
                          >
                            <ThumbsUp className="w-3 h-3" /> {m.feedback === 'good' ? '好 · 已学习' : '好'}
                          </button>
                          <button
                            type="button"
                            disabled={submittingFbIdx === idx}
                            onClick={() => {
                              setBadFeedbackIdx(badFeedbackIdx === idx ? null : idx);
                              setCorrectionText('');
                            }}
                            className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10px] border transition ${
                              m.feedback === 'bad'
                                ? 'bg-rose-500/20 border-rose-500/50 text-rose-300 font-medium'
                                : 'bg-slate-900 border-slate-700 text-slate-400 hover:text-rose-300 hover:border-rose-500/40'
                            }`}
                            title="标记为差：记录纠偏规则到当前库知识库，避免再犯"
                          >
                            <ThumbsDown className="w-3 h-3" /> {m.feedback === 'bad' ? '差 · 已纠偏' : '差'}
                          </button>
                        </>
                      )}
                    </div>
                    {m.feedbackNote && (
                      <span className="text-[10px] text-slate-500 truncate" title={m.feedbackNote}>
                        已同步至当前库知识库
                      </span>
                    )}
                  </div>

                  {idx > 0 && badFeedbackIdx === idx && (
                    <div className="flex gap-1.5 pt-1">
                      <input
                        value={correctionText}
                        onChange={(e) => setCorrectionText(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && handleFeedback(idx, 'bad', correctionText)}
                        placeholder="可选：说明正确表/字段或业务口径，帮助 AI 纠偏..."
                        className="flex-1 bg-slate-900 border border-slate-700 focus:border-rose-500/60 rounded px-2 py-1 text-[10px] text-white outline-none"
                      />
                      <button
                        type="button"
                        disabled={submittingFbIdx === idx}
                        onClick={() => handleFeedback(idx, 'bad', correctionText)}
                        className="px-2 py-1 rounded bg-rose-600/80 hover:bg-rose-500 text-white text-[10px] shrink-0"
                      >
                        提交纠偏
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* User message quick copy action */}
            {m.role === 'user' && (
              <div className="mt-1 flex items-center justify-end opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                <button
                  type="button"
                  onClick={() => handleCopy(`user-${idx}`, m.content)}
                  className="flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] text-slate-400 hover:text-sky-300 hover:bg-slate-800/80 transition"
                  title="复制我的提问"
                >
                  {copiedKey === `user-${idx}` ? (
                    <Check className="w-3 h-3 text-emerald-400" />
                  ) : (
                    <Copy className="w-3 h-3" />
                  )}
                  <span>{copiedKey === `user-${idx}` ? '已复制' : '复制'}</span>
                </button>
              </div>
            )}
          </div>
        ))}
        {loading && (
          <div className="flex items-center gap-2 text-xs text-slate-400 px-2">
            <Loader2 className="w-3.5 h-3.5 animate-spin text-sky-400" /> 多跳检索与数据分析中...
          </div>
        )}
        {/* Quick-start prompt chips on a fresh conversation */}
        {messages.length === 1 && connId && !loading && (
          <div className="flex flex-wrap gap-1.5 pt-1">
            {[
              '梳理当前库核心表结构与关联关系',
              '帮我写一条按月汇总统计 SQL',
              '检查当前库哪些表缺少索引或注释',
            ].map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => sendMessage(q)}
                className="flex items-center gap-1 px-2.5 py-1 rounded-full bg-slate-950 border border-slate-800 hover:border-sky-500/50 text-[10px] text-slate-300 hover:text-sky-200 transition"
              >
                <Sparkles className="w-2.5 h-2.5 text-sky-400 shrink-0" />
                {q}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Multi-line Input (Enter to send, Shift+Enter for newline) */}
      <div className="p-2.5 border-t border-slate-800 flex items-end gap-2">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              sendMessage(input);
            }
          }}
          rows={2}
          placeholder="自然语言查库、帮写/优化 SQL（Enter 发送，Shift+Enter 换行）..."
          className="flex-1 bg-slate-950 border border-slate-700 rounded-md px-3 py-1.5 text-xs text-white outline-none focus:border-sky-500 resize-none leading-relaxed"
        />
        <IconButton
          tooltip="发送消息 (Enter)"
          tooltipAlign="right"
          onClick={() => sendMessage(input)}
          disabled={loading || !input.trim()}
          className="p-2.5 rounded-md bg-sky-600 hover:bg-sky-500 text-white disabled:opacity-40 shrink-0"
        >
          <Send className="w-3.5 h-3.5" />
        </IconButton>
      </div>
    </aside>
  );
};
