import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  BookOpen,
  BrainCircuit,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  FileText,
  GitFork,
  Layers,
  Network,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Tag,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import type { KnowledgeDoc, SAG2SearchResult } from '../lib/types';
import { IconButton } from './IconButton';

interface Props {
  connId: string;
  database?: string;
  refreshNonce?: number;
}

const DOC_TYPE_META: Record<string, { label: string; badgeClass: string }> = {
  data_profile: {
    label: '表结构知识',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  },
  business_rule: {
    label: '业务口径',
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  },
  approved_sql: {
    label: '历史 SQL',
    badgeClass: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
  },
  schema: {
    label: '表结构',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  },
};

function getDocTypeMeta(docType: string) {
  return (
    DOC_TYPE_META[docType] || {
      label: docType,
      badgeClass: 'bg-slate-800 text-slate-300 border-slate-700',
    }
  );
}

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}

function stripMarkdownPreview(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, '[代码块]')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.*?)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*[-*]\s+/gm, '• ')
    .replace(/\n{2,}/g, '  ·  ')
    .replace(/\n/g, ' ')
    .trim();
}

function renderInlineMarkdown(text: string): React.ReactNode[] {
  const tokens = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return tokens.map((tok, i) => {
    if (!tok) return null;
    if (tok.startsWith('**') && tok.endsWith('**')) {
      return (
        <strong key={i} className="font-semibold text-white">
          {tok.slice(2, -2)}
        </strong>
      );
    }
    if (tok.startsWith('`') && tok.endsWith('`')) {
      return (
        <code key={i} className="px-1.5 py-0.5 mx-0.5 rounded bg-slate-800 text-sky-300 font-mono text-[11px]">
          {tok.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={i}>{tok}</React.Fragment>;
  });
}

const MarkdownContent: React.FC<{ content: string }> = ({ content }) => {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);

  const blocks = useMemo(() => {
    const res: Array<{ type: 'code' | 'text'; lang?: string; body: string }> = [];
    const fenceRe = /```(\w*)\n([\s\S]*?)```/g;
    let last = 0;
    let m: RegExpExecArray | null;
    while ((m = fenceRe.exec(content)) !== null) {
      if (m.index > last) {
        res.push({ type: 'text', body: content.slice(last, m.index) });
      }
      res.push({ type: 'code', lang: m[1] || 'sql', body: m[2].trimEnd() });
      last = m.index + m[0].length;
    }
    if (last < content.length) {
      res.push({ type: 'text', body: content.slice(last) });
    }
    return res;
  }, [content]);

  const copyCode = (code: string, idx: number) => {
    navigator.clipboard?.writeText(code).catch(() => {});
    setCopiedIdx(idx);
    setTimeout(() => setCopiedIdx(null), 1500);
  };

  return (
    <div className="space-y-2.5 text-xs text-slate-300 leading-relaxed">
      {blocks.map((blk, bIdx) => {
        if (blk.type === 'code') {
          return (
            <div key={bIdx} className="rounded-md border border-slate-800 bg-slate-950 overflow-hidden">
              <div className="flex items-center justify-between px-3 py-1 bg-slate-900/80 border-b border-slate-800 text-[10px] text-slate-400">
                <span className="uppercase font-mono">{blk.lang || 'code'}</span>
                <button
                  type="button"
                  onClick={() => copyCode(blk.body, bIdx)}
                  className="flex items-center gap-1 text-slate-400 hover:text-white transition"
                >
                  {copiedIdx === bIdx ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                  {copiedIdx === bIdx ? '已复制' : '复制'}
                </button>
              </div>
              <pre className="p-3 overflow-x-auto font-mono text-[11px] text-sky-200 whitespace-pre">{blk.body}</pre>
            </div>
          );
        }

        const lines = blk.body.split('\n');
        return (
          <div key={bIdx} className="space-y-1">
            {lines.map((line, lIdx) => {
              const trimmed = line.trim();
              if (!trimmed) return <div key={lIdx} className="h-1" />;
              if (trimmed.startsWith('### ')) {
                return (
                  <h4 key={lIdx} className="text-xs font-semibold text-sky-300 pt-1.5">
                    {renderInlineMarkdown(trimmed.slice(4))}
                  </h4>
                );
              }
              if (trimmed.startsWith('## ')) {
                return (
                  <h3 key={lIdx} className="text-[13px] font-semibold text-white pt-2 border-b border-slate-800/80 pb-1">
                    {renderInlineMarkdown(trimmed.slice(3))}
                  </h3>
                );
              }
              if (trimmed.startsWith('# ')) {
                return (
                  <h2 key={lIdx} className="text-sm font-semibold text-white pt-1">
                    {renderInlineMarkdown(trimmed.slice(2))}
                  </h2>
                );
              }
              if (/^[-*]\s+/.test(trimmed)) {
                return (
                  <div key={lIdx} className="flex items-start gap-2 pl-1">
                    <span className="text-emerald-400 mt-0.5">•</span>
                    <span className="flex-1">{renderInlineMarkdown(trimmed.replace(/^[-*]\s+/, ''))}</span>
                  </div>
                );
              }
              return <p key={lIdx}>{renderInlineMarkdown(trimmed)}</p>;
            })}
          </div>
        );
      })}
    </div>
  );
};

export const Sag2KnowledgeTab: React.FC<Props> = ({ connId, database, refreshNonce = 0 }) => {
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [stats, setStats] = useState<{
    backend_mode: string;
    index_file?: string;
    total_chunks: number;
    by_type: Record<string, number>;
    total_edges: number;
  } | null>(null);
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchRes, setSearchRes] = useState<SAG2SearchResult | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [learning, setLearning] = useState(false);
  const [banner, setBanner] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [newTitle, setNewTitle] = useState('');
  const [newContent, setNewContent] = useState('');
  const [newTags, setNewTags] = useState('');
  const [docFilter, setDocFilter] = useState<'all' | 'current_db' | 'data_profile' | 'business_rule' | 'approved_sql'>(
    database ? 'current_db' : 'all'
  );
  const [docKeyword, setDocKeyword] = useState('');
  const [expandedDocId, setExpandedDocId] = useState<string | null>(null);

  const load = async () => {
    if (!connId) return;
    const [d, s] = await Promise.all([api.listKnowledgeDocs(connId), api.getKnowledgeStats(connId, database)]);
    setDocs(d);
    setStats(s);
  };

  useEffect(() => {
    load();
  }, [connId, database, refreshNonce]);

  const handleSync = async () => {
    setSyncing(true);
    setBanner(null);
    try {
      await api.syncKnowledge(connId, database);
      await load();
      setBanner({
        kind: 'success',
        text: `已重建当前数据库${database ? ` [${database}]` : ''} 的知识库索引。`,
      });
    } catch (e) {
      setBanner({ kind: 'error', text: `重建索引失败: ${(e as Error).message}` });
    } finally {
      setSyncing(false);
    }
  };

  const handleBuildDataKnowledge = async () => {
    setLearning(true);
    setBanner(null);
    try {
      const res = await api.buildKnowledgeFromDB(connId, database);
      const llmNote = res.llm_used
        ? `，已由大模型 (${res.llm_used}) 增强业务语义与查询模板`
        : '（未启用外部大模型，已使用本地统计模式构建）';
      setBanner({
        kind: 'success',
        text: `已为数据库${database ? ` [${database}]` : ''} 建立本地知识库：分析 ${res.learned_tables.length} 张表${llmNote}（耗时 ${formatDuration(res.latency_ms)}）`,
      });
      setDocKeyword('');
      if (res.doc?.id) {
        setExpandedDocId(res.doc.id);
      }
      await load();
    } catch (e) {
      setBanner({ kind: 'error', text: `构建失败: ${(e as Error).message}` });
    } finally {
      setLearning(false);
    }
  };

  const handleSearch = async () => {
    if (!query.trim()) return;
    setSearching(true);
    try {
      const res = await api.searchKnowledge(connId, query.trim(), 2, database);
      setSearchRes(res);
    } finally {
      setSearching(false);
    }
  };

  const handleCreateDoc = async () => {
    if (!newTitle.trim() || !newContent.trim()) return;
    const userTags = newTags
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);
    if (database && !userTags.some((t) => t.toLowerCase() === `db:${database.toLowerCase()}`)) {
      userTags.push(`db:${database}`);
    }
    await api.createKnowledgeDoc({
      connection_id: connId,
      title: newTitle.trim(),
      doc_type: 'business_rule',
      content: newContent.trim(),
      tags: userTags,
    });
    setNewTitle('');
    setNewContent('');
    setNewTags('');
    setShowAdd(false);
    setBanner({ kind: 'success', text: '已保存业务口径文档并自动纳入知识库索引。' });
    load();
  };

  const handleDeleteDoc = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    await api.deleteKnowledgeDoc(id);
    if (expandedDocId === id) setExpandedDocId(null);
    load();
  };

  const filteredDocs = useMemo(() => {
    const kw = docKeyword.trim().toLowerCase();
    return docs.filter((d) => {
      if (docFilter === 'current_db' && database) {
        const dbLow = database.toLowerCase();
        const dbTag = `db:${dbLow}`;
        const matchDb =
          d.title.toLowerCase().includes(dbLow) ||
          d.tags.some((t) => {
            const tl = t.toLowerCase();
            return tl === dbLow || tl === dbTag;
          }) ||
          d.content.toLowerCase().includes(`/ ${dbLow}`);
        if (!matchDb) return false;
      } else if (docFilter !== 'all' && docFilter !== 'current_db') {
        if (d.doc_type !== docFilter) return false;
      }
      if (kw) {
        return (
          d.title.toLowerCase().includes(kw) ||
          d.content.toLowerCase().includes(kw) ||
          d.tags.some((t) => t.toLowerCase().includes(kw))
        );
      }
      return true;
    });
  }, [docs, docFilter, docKeyword, database]);

  const indexFileName = stats?.index_file ? stats.index_file.split(/[\\/]/).pop() : `sag2_${database || 'default'}.db`;

  return (
    <div className="h-full overflow-auto bg-slate-950">
      <div className="max-w-6xl mx-auto p-5 space-y-5">
        {/* Top Header + Primary Actions */}
        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-5 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2.5 flex-wrap">
                <div className="w-8 h-8 rounded-lg bg-sky-500/15 border border-sky-500/30 flex items-center justify-center">
                  <Network className="w-4 h-4 text-sky-400" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-base font-semibold text-white tracking-tight">本地数据知识库</h2>
                    {database && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                        <Database className="w-3 h-3" />
                        {database}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-slate-400 mt-0.5">
                    仅采集表结构、字段、索引与表关系（不含表内行数据；表数据在查询时按需单独获取），自动排除已禁用表与阻断列
                  </p>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <IconButton
                tooltip={learning ? '正在构建知识库...' : '用大模型构建当前库表结构知识库'}
                tooltipAlign="right"
                onClick={handleBuildDataKnowledge}
                disabled={learning || !connId}
                className="p-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm shadow-emerald-950/50 disabled:opacity-50"
              >
                <BrainCircuit className={`w-4 h-4 ${learning ? 'animate-pulse' : ''}`} />
              </IconButton>
              <IconButton
                tooltip="新增业务口径文档"
                tooltipAlign="right"
                onClick={() => setShowAdd(!showAdd)}
                className="p-2 rounded-lg border border-slate-700 bg-slate-800/60 hover:bg-slate-800 text-slate-200"
              >
                <Plus className="w-4 h-4" />
              </IconButton>
              <IconButton
                tooltip="重建当前库知识索引"
                tooltipAlign="right"
                onClick={handleSync}
                disabled={syncing || !connId}
                className="p-2 rounded-lg border border-sky-500/30 bg-sky-500/10 hover:bg-sky-500/20 text-sky-300 disabled:opacity-50"
              >
                <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
              </IconButton>
            </div>
          </div>

          {/* KPI Metric Tiles */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 pt-1">
            <div className="bg-slate-950/70 border border-slate-800/90 rounded-lg px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <Layers className="w-3.5 h-3.5 text-sky-400" />
                知识节点 (Chunks)
              </div>
              <div className="mt-1 text-lg font-semibold text-white font-mono">{stats?.total_chunks ?? 0}</div>
            </div>
            <div className="bg-slate-950/70 border border-slate-800/90 rounded-lg px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <GitFork className="w-3.5 h-3.5 text-indigo-400" />
                实体关系边 (Edges)
              </div>
              <div className="mt-1 text-lg font-semibold text-white font-mono">{stats?.total_edges ?? 0}</div>
            </div>
            <div className="bg-slate-950/70 border border-slate-800/90 rounded-lg px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <FileText className="w-3.5 h-3.5 text-amber-400" />
                已挂载知识文档
              </div>
              <div className="mt-1 text-lg font-semibold text-white font-mono">{docs.length}</div>
            </div>
            <div className="bg-slate-950/70 border border-slate-800/90 rounded-lg px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
                本地索引文件
              </div>
              <div
                className="mt-1.5 text-xs font-mono text-emerald-300 truncate"
                title={stats?.index_file || indexFileName}
              >
                {indexFileName}
              </div>
            </div>
          </div>

          {/* Context Limit Policy Bar */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-3.5 py-2 rounded-lg bg-slate-950/60 border border-slate-800/80 text-[11px] text-slate-400">
            <span className="font-medium text-sky-300">上下文限制策略：</span>
            <span>单次构建 ≤ <strong className="text-slate-200">80</strong> 张表</span>
            <span>· 每表 ≤ <strong className="text-slate-200">40</strong> 列</span>
            <span>· 知识上下文 ≤ <strong className="text-slate-200">10,000</strong> 字符</span>
            <span>· 按需查数返回 ≤ <strong className="text-slate-200">20</strong> 行（不写入知识库）</span>
          </div>
        </div>

        {/* Dismissible Status Banner */}
        {banner && (
          <div
            className={`flex items-center justify-between gap-3 px-4 py-2.5 rounded-lg border text-xs ${
              banner.kind === 'error'
                ? 'border-rose-500/40 bg-rose-500/10 text-rose-200'
                : 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              {banner.kind === 'error' ? (
                <AlertCircle className="w-4 h-4 text-rose-400 shrink-0" />
              ) : (
                <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
              )}
              <span className="leading-relaxed">{banner.text}</span>
            </div>
            <button
              type="button"
              onClick={() => setBanner(null)}
              className="text-slate-400 hover:text-white p-0.5 rounded shrink-0"
              title="关闭提示"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Add Business Rule Form */}
        {showAdd && (
          <div className="bg-slate-900 border border-sky-500/40 rounded-xl p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-white flex items-center gap-1.5">
                <Plus className="w-3.5 h-3.5 text-sky-400" /> 新增业务口径文档
              </span>
              <button onClick={() => setShowAdd(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-slate-400">文档标题</label>
              <input
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="例如：订单 GMV 与退款口径说明"
                className="w-full bg-slate-950 border border-slate-700 focus:border-sky-500 rounded-lg px-3 py-2 text-white outline-none"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-slate-400">正文内容（支持 Markdown 与 SQL 代码块）</label>
              <textarea
                value={newContent}
                onChange={(e) => setNewContent(e.target.value)}
                placeholder="输入业务规则、状态枚举含义、常用关联条件..."
                rows={4}
                className="w-full bg-slate-950 border border-slate-700 focus:border-sky-500 rounded-lg px-3 py-2 text-white font-mono outline-none"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={newTags}
                onChange={(e) => setNewTags(e.target.value)}
                placeholder="标签（逗号分隔），如 GMV,orders,口径"
                className="flex-1 min-w-[200px] bg-slate-950 border border-slate-700 focus:border-sky-500 rounded-lg px-3 py-2 text-white outline-none"
              />
              <button
                onClick={() => setShowAdd(false)}
                className="px-3.5 py-2 rounded-lg border border-slate-700 hover:bg-slate-800 text-slate-300"
              >
                取消
              </button>
              <button
                onClick={handleCreateDoc}
                disabled={!newTitle.trim() || !newContent.trim()}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-medium"
              >
                保存并自动索引
              </button>
            </div>
          </div>
        )}

        {/* Interactive Multi-Hop Retrieval Playground */}
        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-4 space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-white flex items-center gap-2">
              <Search className="w-4 h-4 text-emerald-400" />
              多跳检索实验台
              <span className="text-[11px] font-normal text-slate-400">
                BM25 Hop-1 → 激活实体 → 外键/关系图 Hop-2
              </span>
            </div>
            {searchRes && (
              <span className="text-[11px] text-slate-400">
                命中 <strong className="text-white">{searchRes.evidence_chunks.length}</strong> 条证据 · 耗时{' '}
                <span className="text-emerald-300 font-mono">{searchRes.latency_ms}ms</span>
              </span>
            )}
          </div>

          <div className="flex gap-2">
            <div className="relative flex-1">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
                placeholder="输入业务问题、表名或字段关键词，测试多跳检索..."
                className="w-full bg-slate-950 border border-slate-700 focus:border-emerald-500/60 rounded-lg pl-9 pr-8 py-2 text-xs text-white outline-none transition"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => {
                    setQuery('');
                    setSearchRes(null);
                  }}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-200"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <button
              onClick={handleSearch}
              disabled={searching || !query.trim()}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-xs font-medium text-white shrink-0 transition"
            >
              {searching ? '检索中...' : '执行多跳检索'}
            </button>
          </div>

          {searchRes && (
            <div className="space-y-3 pt-1">
              {searchRes.activated_entities.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                  <span className="shrink-0">激活实体:</span>
                  {searchRes.activated_entities.slice(0, 14).map((e) => (
                    <span
                      key={e}
                      className="px-2 py-0.5 rounded-md bg-sky-500/10 border border-sky-500/25 text-sky-300 font-mono text-[10px]"
                    >
                      {e}
                    </span>
                  ))}
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {searchRes.hops.map((h) => (
                  <div key={h.hop} className="bg-slate-950/80 border border-slate-800 rounded-lg p-3 text-xs space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-sky-300">Hop {h.hop}</span>
                      <span className="text-[10px] text-slate-500">{h.query_terms.length} 词项</span>
                    </div>
                    <div className="text-[11px] text-slate-300">{h.note}</div>
                    <div className="text-[10px] font-mono text-slate-500 truncate" title={h.query_terms.join(', ')}>
                      {h.query_terms.join(', ')}
                    </div>
                  </div>
                ))}
              </div>

              {searchRes.evidence_chunks.length === 0 ? (
                <div className="text-center py-6 text-xs text-slate-500 bg-slate-950/50 rounded-lg border border-slate-800/80">
                  未检索到相关证据，请先点击上方「用大模型构建知识库」或更换关键词。
                </div>
              ) : (
                <div className="space-y-2">
                  {searchRes.evidence_chunks.map((c) => {
                    const meta = getDocTypeMeta(c.source_type);
                    return (
                      <div key={c.chunk_id} className="bg-slate-950/80 border border-slate-800 rounded-lg p-3.5 space-y-2">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-500/20 text-indigo-300 shrink-0">
                              Hop {c.hop}
                            </span>
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] shrink-0 ${meta.badgeClass}`}>
                              {meta.label}
                            </span>
                            <span className="font-semibold text-white truncate">{c.title}</span>
                          </div>
                          <span className="text-[11px] font-mono text-emerald-300 shrink-0">score {c.score}</span>
                        </div>
                        <p className="text-[11px] text-slate-300 leading-relaxed line-clamp-3">
                          {stripMarkdownPreview(c.content)}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Knowledge Docs Library */}
        <div className="bg-slate-900/90 border border-slate-800 rounded-xl overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs font-semibold text-white">
              <BookOpen className="w-4 h-4 text-amber-400" />
              知识文档库
              <span className="px-1.5 py-0.5 rounded-full bg-slate-800 text-slate-300 text-[10px] font-mono">
                {filteredDocs.length} / {docs.length}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center bg-slate-950 border border-slate-800 rounded-lg p-0.5 text-[11px]">
                {[
                  { id: 'all', label: '全部' },
                  ...(database ? [{ id: 'current_db', label: `当前库 (${database})` }] : []),
                  { id: 'data_profile', label: '表结构知识' },
                  { id: 'business_rule', label: '业务口径' },
                  { id: 'approved_sql', label: '历史 SQL' },
                ].map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setDocFilter(tab.id as typeof docFilter)}
                    className={`px-2.5 py-1 rounded-md transition ${
                      docFilter === tab.id
                        ? 'bg-sky-600 text-white font-medium'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="relative">
                <Search className="w-3 h-3 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  value={docKeyword}
                  onChange={(e) => setDocKeyword(e.target.value)}
                  placeholder="筛选文档..."
                  className="w-[150px] bg-slate-950 border border-slate-800 focus:border-sky-500/60 rounded-lg pl-7 pr-2.5 py-1 text-[11px] text-white outline-none"
                />
              </div>
            </div>
          </div>

          {filteredDocs.length === 0 ? (
            <div className="py-10 text-center space-y-2">
              <BookOpen className="w-7 h-7 text-slate-700 mx-auto" />
              <div className="text-xs text-slate-400">
                {docs.length === 0
                  ? '暂无知识文档，点击上方「用大模型构建知识库」或「新增业务口径」开始建立知识库。'
                  : '当前筛选条件下没有匹配的文档。'}
              </div>
            </div>
          ) : (
            <div className="divide-y divide-slate-800/80">
              {filteredDocs.map((d) => {
                const isExpanded = expandedDocId === d.id;
                const typeMeta = getDocTypeMeta(d.doc_type);
                const preview = stripMarkdownPreview(d.content);

                return (
                  <div key={d.id} className="transition hover:bg-slate-800/30">
                    <div
                      onClick={() => setExpandedDocId(isExpanded ? null : d.id)}
                      className="px-4 py-3.5 flex items-start justify-between gap-3 cursor-pointer select-none"
                    >
                      <div className="flex items-start gap-2.5 min-w-0 flex-1">
                        <span className="mt-0.5 text-slate-500 shrink-0">
                          {isExpanded ? <ChevronDown className="w-4 h-4 text-sky-400" /> : <ChevronRight className="w-4 h-4" />}
                        </span>
                        <div className="space-y-1.5 min-w-0 flex-1">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className={`px-2 py-0.5 rounded border text-[10px] font-medium shrink-0 ${typeMeta.badgeClass}`}>
                              {typeMeta.label}
                            </span>
                            <span className="text-xs font-semibold text-white truncate">
                              {d.title.replace(/\[本地\s*SAG2\s*数据知识\]/gi, '[数据知识]')}
                            </span>
                            {d.updated_at && (
                              <span className="text-[10px] text-slate-500 font-mono">
                                {d.updated_at.replace('T', ' ').slice(0, 16)}
                              </span>
                            )}
                          </div>

                          {!isExpanded && (
                            <p className="text-[11px] text-slate-400 line-clamp-2 leading-relaxed">{preview}</p>
                          )}

                          {d.tags && d.tags.length > 0 && (
                            <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                              <Tag className="w-3 h-3 text-slate-600 shrink-0" />
                              {d.tags.slice(0, 8).map((tag) => (
                                <span
                                  key={tag}
                                  className="px-1.5 py-0.5 rounded bg-slate-800/90 text-slate-400 text-[10px] font-mono"
                                >
                                  {tag}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="text-[10px] text-slate-500 hidden sm:inline">
                          {isExpanded ? '收起' : '展开详情'}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => handleDeleteDoc(d.id, e)}
                          className="p-1.5 rounded-md text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 transition"
                          title="删除文档"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="px-10 pb-4 pt-1">
                        <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-4 max-h-[420px] overflow-y-auto">
                          <MarkdownContent content={d.content} />
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
