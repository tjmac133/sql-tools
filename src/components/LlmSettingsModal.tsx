import React, { useEffect, useState } from 'react';
import { Bot, Check, CheckCircle2, Loader2, Plus, Trash2, X, XCircle } from 'lucide-react';
import { api } from '../lib/api';
import type { LLMProviderPreset, LLMProviderProfile, LLMSettings } from '../lib/types';

interface Props {
  onClose: () => void;
  onSaved: () => void;
}

export const LlmSettingsModal: React.FC<Props> = ({ onClose, onSaved }) => {
  const [presets, setPresets] = useState<LLMProviderPreset[]>([]);
  const [settings, setSettings] = useState<LLMSettings | null>(null);
  const [profiles, setProfiles] = useState<LLMProviderProfile[]>([]);

  const [editingId, setEditingId] = useState<string | undefined>(undefined);
  const [name, setName] = useState('OpenAI 默认');
  const [providerType, setProviderType] = useState('openai');
  const [apiFormat, setApiFormat] = useState<'openai' | 'anthropic'>('openai');
  const [baseUrl, setBaseUrl] = useState('https://api.openai.com/v1');
  const [model, setModel] = useState('gpt-4o-mini');
  const [decisionModel, setDecisionModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [temperature, setTemperature] = useState(0.1);
  const [customHeadersText, setCustomHeadersText] = useState('');
  const [enabled, setEnabled] = useState(true);

  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');

  const loadAll = async () => {
    const [pList, s] = await Promise.all([api.listLLMProviders(), api.getLLMSettings()]);
    setPresets(pList);
    setSettings(s);
    setProfiles(s.profiles || []);
    setEnabled(s.enabled);
    if (s.profiles && s.profiles.length > 0) {
      const act = s.profiles.find((x) => x.is_active) || s.profiles[0];
      loadProfileToForm(act);
    } else {
      setBaseUrl(s.base_url);
      setModel(s.model);
      setDecisionModel(s.decision_model || '');
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const loadProfileToForm = (p: LLMProviderProfile) => {
    setEditingId(p.id);
    setName(p.name);
    setProviderType(p.provider_type);
    setApiFormat(p.api_format || 'openai');
    setBaseUrl(p.base_url);
    setModel(p.model);
    setDecisionModel(p.decision_model || '');
    setTemperature(p.temperature ?? 0.1);
    setApiKey('');
    setCustomHeadersText(p.custom_headers && Object.keys(p.custom_headers).length > 0 ? JSON.stringify(p.custom_headers) : '');
    setTestResult(null);
  };

  const applyPreset = (preset: LLMProviderPreset) => {
    setEditingId(undefined);
    setName(preset.provider_type === 'custom' ? '自定义模型供应商' : preset.label);
    setProviderType(preset.provider_type);
    setApiFormat(preset.api_format);
    setBaseUrl(preset.base_url);
    setModel(preset.models[0] || '');
    setApiKey('');
    setTestResult(null);
  };

  const parseHeaders = (): Record<string, string> => {
    if (!customHeadersText.trim()) return {};
    try {
      return JSON.parse(customHeadersText);
    } catch {
      return {};
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testLLMConnection({
        profile_id: editingId,
        api_format: apiFormat,
        base_url: baseUrl.trim(),
        model: model.trim(),
        api_key: apiKey ? apiKey.trim() : undefined,
        custom_headers: parseHeaders(),
      });
      setTestResult({ ok: res.ok, message: res.message });
    } catch (e) {
      setTestResult({ ok: false, message: (e as Error).message });
    } finally {
      setTesting(false);
    }
  };

  const handleSaveProfile = async (activate = true) => {
    if (!baseUrl.trim() || !model.trim()) {
      setTestResult({ ok: false, message: '请填写完整的 Base URL 和模型名称' });
      return;
    }
    setSaving(true);
    setSavedMsg('');
    try {
      await api.saveLLMProfile({
        id: editingId,
        name: name.trim() || model.trim(),
        provider_type: providerType,
        api_format: apiFormat,
        base_url: baseUrl.trim(),
        model: model.trim(),
        decision_model: decisionModel.trim(),
        api_key: apiKey ? apiKey.trim() : undefined,
        temperature,
        custom_headers: parseHeaders(),
        is_active: activate,
      });
      if (!enabled) {
        await api.saveLLMSettings({
          provider: providerType,
          api_format: apiFormat,
          base_url: baseUrl.trim(),
          model: model.trim(),
          decision_model: decisionModel.trim(),
          temperature,
          enabled: false,
        });
      }
      setSavedMsg(activate ? '已保存并设为当前激活供应商' : '已保存供应商配置');
      await loadAll();
      onSaved();
    } catch (e) {
      setTestResult({ ok: false, message: (e as Error).message });
    } finally {
      setSaving(false);
    }
  };

  const handleActivate = async (pid: string) => {
    await api.activateLLMProfile(pid);
    await loadAll();
    onSaved();
    setSavedMsg('已切换当前模型供应商');
  };

  const handleDelete = async (pid: string) => {
    await api.deleteLLMProfile(pid);
    if (editingId === pid) setEditingId(undefined);
    await loadAll();
  };

  const currentPreset = presets.find((p) => p.provider_type === providerType);

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-4xl max-h-[90vh] flex flex-col bg-slate-900 border border-slate-700 rounded-xl shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-800">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Bot className="w-4 h-4 text-sky-400" />
            AI 模型供应商配置中心（支持主流供应商 + 自定义接入）
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 flex min-h-0 overflow-hidden">
          {/* Left: Saved profiles */}
          <div className="w-[240px] shrink-0 border-r border-slate-800 bg-slate-950/60 p-3 flex flex-col gap-2 overflow-y-auto">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-slate-400">已保存供应商 ({profiles.length})</span>
              <button
                onClick={() => {
                  setEditingId(undefined);
                  setName('自定义供应商');
                  setProviderType('custom');
                  setApiFormat('openai');
                  setBaseUrl('');
                  setModel('');
                  setApiKey('');
                  setCustomHeadersText('');
                }}
                className="flex items-center gap-0.5 px-2 py-0.5 rounded bg-sky-600/20 hover:bg-sky-600/40 text-sky-300 text-[11px]"
              >
                <Plus className="w-3 h-3" /> 自定义
              </button>
            </div>

            {profiles.length === 0 && (
              <div className="text-[11px] text-slate-500 py-4 text-center">
                暂未保存供应商。<br />在右侧选择主流预设或自定义后保存。
              </div>
            )}

            {profiles.map((p) => (
              <div
                key={p.id}
                onClick={() => loadProfileToForm(p)}
                className={`p-2.5 rounded-md border cursor-pointer transition text-xs ${
                  p.id === editingId
                    ? 'bg-slate-800 border-sky-500/60'
                    : 'bg-slate-900/70 border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-medium text-white truncate">{p.name}</span>
                  {p.is_active && (
                    <span className="px-1.5 py-0.5 rounded text-[9px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shrink-0">
                      使用中
                    </span>
                  )}
                </div>
                <div className="text-[10px] font-mono text-slate-400 truncate mt-0.5">{p.model}</div>
                <div className="flex items-center justify-between mt-2 pt-1.5 border-t border-slate-800">
                  {!p.is_active && p.id ? (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleActivate(p.id!);
                      }}
                      className="text-[10px] text-sky-400 hover:text-sky-300"
                    >
                      设为激活
                    </button>
                  ) : (
                    <span className="text-[10px] text-slate-500">{p.api_format}</span>
                  )}
                  {p.id && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(p.id!);
                      }}
                      className="text-slate-500 hover:text-rose-400"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>

          {/* Right: Mainstream Presets + Custom Form */}
          <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
            <div>
              <label className="text-slate-400 block mb-1">选择主流模型供应商模板（可任意修改自定义）</label>
              <select
                value={providerType}
                onChange={(e) => {
                  const found = presets.find((pr) => pr.provider_type === e.target.value);
                  if (found) applyPreset(found);
                }}
                className="w-full bg-slate-950 border border-slate-700 focus:border-sky-500 rounded px-3 py-2 text-xs text-white outline-none"
              >
                {presets.map((pr) => (
                  <option key={pr.provider_type} value={pr.provider_type} className="bg-slate-900 text-white">
                    {pr.label}
                  </option>
                ))}
              </select>
            </div>

            <label className="flex items-center gap-2 cursor-pointer text-slate-200">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="rounded border-slate-600"
              />
              启用外部大模型（取消勾选时使用内置零成本本地规划器）
            </label>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-slate-400 block mb-1">配置名称</label>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：公司内网 DeepSeek / 个人 Claude"
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">接口协议格式</label>
                <select
                  value={apiFormat}
                  onChange={(e) => setApiFormat(e.target.value as 'openai' | 'anthropic')}
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white"
                >
                  <option value="openai">OpenAI 兼容 (/chat/completions — 绝大多数厂商 & Ollama)</option>
                  <option value="anthropic">Anthropic 原生 (/messages — Claude 官方)</option>
                </select>
              </div>
            </div>

            <div>
              <label className="text-slate-400 block mb-1">API Base URL</label>
              <input
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.deepseek.com/v1 或企业自建代理地址"
                className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-slate-400 block mb-1">模型名称 (可直接手填任意模型 ID)</label>
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="例如：deepseek-chat / qwen-coder-plus / ep-xxxx"
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono"
                />
                {currentPreset && currentPreset.models.length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1.5">
                    {currentPreset.models.map((m) => (
                      <button
                        key={m}
                        type="button"
                        onClick={() => setModel(m)}
                        className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-[10px] font-mono text-sky-300"
                      >
                        {m}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <div>
                <label className="text-slate-400 block mb-1">检索决策模型（可选）</label>
                <input
                  value={decisionModel}
                  onChange={(e) => setDecisionModel(e.target.value)}
                  placeholder="留空默认使用本地零延迟评分"
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-slate-400 flex items-center justify-between mb-1">
                  <span>API Key</span>
                  {editingId && profiles.find((p) => p.id === editingId)?.has_api_key ? (
                    <span className="text-[10px] text-emerald-400">✓ 已安全保存（留空沿用原 Key）</span>
                  ) : (
                    <span className="text-[10px] text-slate-500">本地 Ollama 可留空</span>
                  )}
                </label>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    editingId && profiles.find((p) => p.id === editingId)?.has_api_key
                      ? '••••••••（已保存，留空不修改）'
                      : 'sk-...'
                  }
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">自定义请求头 JSON（可选，适合私有网关）</label>
                <input
                  value={customHeadersText}
                  onChange={(e) => setCustomHeadersText(e.target.value)}
                  placeholder='{"X-Tenant-Id": "team-a"}'
                  className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono"
                />
              </div>
            </div>

            {testResult && (
              <div
                className={`flex items-center gap-2 px-3 py-2 rounded border ${
                  testResult.ok
                    ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                    : 'bg-rose-500/10 border-rose-500/40 text-rose-300'
                }`}
              >
                {testResult.ok ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <XCircle className="w-4 h-4 shrink-0" />}
                <span>{testResult.message}</span>
              </div>
            )}

            <div className="text-[11px] text-slate-400 bg-slate-950 border border-slate-800 rounded p-2.5 leading-relaxed">
              安全保证：无论接入哪家模型供应商，所有 <code className="text-rose-300">NONE</code> 表和{' '}
              <code className="text-rose-300">BLOCK</code> 列均不会离开本机，<code className="text-sky-300">MASK</code>{' '}
              列在本地脱敏后再发送；任何数据修改仍强制经过人工审核。
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between px-5 py-3 bg-slate-950/60 border-t border-slate-800">
          <div className="flex items-center gap-3">
            <button
              onClick={handleTest}
              disabled={testing}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-200"
            >
              {testing && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              测试模型连通性
            </button>
            {savedMsg && (
              <span className="text-xs text-emerald-400 flex items-center gap-1">
                <Check className="w-3.5 h-3.5" /> {savedMsg}
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <button onClick={onClose} className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-white">
              关闭
            </button>
            <button
              onClick={() => handleSaveProfile(true)}
              disabled={saving}
              className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white"
            >
              {saving ? '保存中...' : '保存并设为当前激活'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
