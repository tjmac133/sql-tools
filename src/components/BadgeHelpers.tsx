import React from 'react';
import type { AccessLevel, EnvTag, ProposalStatus, RiskLevel } from '../lib/types';

export const EnvBadge: React.FC<{ env: EnvTag }> = ({ env }) => {
  const cls =
    env === 'PROD'
      ? 'bg-red-500/20 text-red-300 border-red-500/40'
      : env === 'STAGING'
      ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
      : 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  return <span className={`px-1.5 py-0.5 text-[10px] font-semibold rounded border ${cls}`}>{env}</span>;
};

export const AccessBadge: React.FC<{ level: AccessLevel }> = ({ level }) => {
  const map: Record<AccessLevel, { label: string; cls: string }> = {
    NONE: { label: '禁止AI', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/30' },
    METADATA_ONLY: { label: '仅元数据', cls: 'bg-slate-500/20 text-slate-300 border-slate-500/40' },
    READ_DATA: { label: '只读脱敏', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
    PROPOSE_WRITE: { label: '可提变更', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  };
  const info = map[level] || map.NONE;
  return <span className={`px-1.5 py-0.5 text-[10px] rounded border whitespace-nowrap ${info.cls}`}>{info.label}</span>;
};

export const RiskBadge: React.FC<{ risk: RiskLevel }> = ({ risk }) => {
  const cls =
    risk === 'CRITICAL'
      ? 'bg-red-600/25 text-red-200 border-red-500/60'
      : risk === 'HIGH'
      ? 'bg-orange-500/20 text-orange-200 border-orange-500/50'
      : risk === 'MEDIUM'
      ? 'bg-amber-500/20 text-amber-200 border-amber-500/40'
      : 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40';
  return <span className={`px-2 py-0.5 text-xs font-semibold rounded border ${cls}`}>{risk}</span>;
};

export const StatusBadge: React.FC<{ status: ProposalStatus }> = ({ status }) => {
  const map: Record<ProposalStatus, { label: string; cls: string }> = {
    PENDING_REVIEW: { label: '待人工审核', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/40' },
    APPROVED_EXECUTED: { label: '已批准执行', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40' },
    REJECTED: { label: '已驳回', cls: 'bg-slate-600/30 text-slate-300 border-slate-500/40' },
    DRIFT_ABORTED: { label: '漂移自动熔断', cls: 'bg-rose-600/25 text-rose-200 border-rose-500/60' },
    EXECUTION_FAILED: { label: '执行失败', cls: 'bg-red-600/25 text-red-200 border-red-500/60' },
    ROLLED_BACK: { label: '已一键回滚', cls: 'bg-indigo-500/20 text-indigo-200 border-indigo-500/40' },
  };
  const info = map[status] || map.PENDING_REVIEW;
  return <span className={`px-2 py-0.5 text-xs rounded border whitespace-nowrap ${info.cls}`}>{info.label}</span>;
};

export function renderSimpleMarkdown(md: string): React.ReactNode {
  const lines = md.split('\n');
  return (
    <div className="space-y-1 text-xs leading-relaxed text-slate-200">
      {lines.map((line, i) => {
        if (line.startsWith('### ')) {
          return (
            <h4 key={i} className="text-sky-300 font-semibold pt-2 text-[12px]">
              {line.slice(4)}
            </h4>
          );
        }
        if (line.startsWith('## ')) {
          return (
            <h3 key={i} className="text-sky-200 font-bold pt-2 text-[13px]">
              {line.slice(3)}
            </h3>
          );
        }
        if (line.startsWith('# ')) {
          return (
            <h2 key={i} className="text-white font-bold pt-1 text-[14px]">
              {line.slice(2)}
            </h2>
          );
        }
        if (line.startsWith('> ')) {
          return (
            <blockquote key={i} className="border-l-2 border-amber-500/60 pl-2 text-amber-200/90 italic">
              {line.slice(2)}
            </blockquote>
          );
        }
        const trimmed = line.trimStart();
        const isBullet = trimmed.startsWith('- ') || /^\d+\.\s/.test(trimmed);
        const content = trimmed.startsWith('- ') ? trimmed.slice(2) : trimmed;
        return (
          <div key={i} className={isBullet ? 'pl-3 flex gap-1.5' : ''}>
            {trimmed.startsWith('- ') && <span className="text-slate-500">•</span>}
            <span>{formatInline(content)}</span>
          </div>
        );
      })}
    </div>
  );
}

function formatInline(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((p, idx) => {
    if (p.startsWith('**') && p.endsWith('**')) {
      return (
        <strong key={idx} className="text-white font-semibold">
          {p.slice(2, -2)}
        </strong>
      );
    }
    if (p.startsWith('`') && p.endsWith('`')) {
      return (
        <code key={idx} className="px-1 py-0.5 rounded bg-slate-800 text-emerald-300 font-mono text-[11px]">
          {p.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{p}</React.Fragment>;
  });
}
