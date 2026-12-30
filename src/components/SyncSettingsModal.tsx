import React, { useEffect, useRef, useState } from 'react';
import {
  Check,
  CheckCircle2,
  Cloud,
  Download,
  FolderOpen,
  Loader2,
  Lock,
  RefreshCw,
  Upload,
  X,
  XCircle,
} from 'lucide-react';
import { api } from '../lib/api';
import { isElectronRuntime, isMacOS, pickSyncDirectory } from '../lib/desktopBridge';
import type { SyncSettings } from '../lib/types';

interface Props {
  onClose: () => void;
  onSynced?: () => void;
  onNotify?: (msg: string) => void;
}

export const SyncSettingsModal: React.FC<Props> = ({ onClose, onSynced, onNotify }) => {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [syncingAction, setSyncingAction] = useState<'push' | 'pull' | 'sync' | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [syncDir, setSyncDir] = useState('');
  const [includePasswords, setIncludePasswords] = useState(false);
  const [includeLlmProfiles, setIncludeLlmProfiles] = useState(true);
  const [includeLlmKeys, setIncludeLlmKeys] = useState(false);
  const [autoSyncOnStart, setAutoSyncOnStart] = useState(true);
  const [autoSyncOnExit, setAutoSyncOnExit] = useState(true);
  const [encryptionEnabled, setEncryptionEnabled] = useState(true);
  const [hasPassphrase, setHasPassphrase] = useState(false);
  const [passphrase, setPassphrase] = useState('');
  const [lastSyncAt, setLastSyncAt] = useState('');
  const [lastSyncStatus, setLastSyncStatus] = useState('');
  const [lastSyncMessage, setLastSyncMessage] = useState('');
  const [updatedAt, setUpdatedAt] = useState('');
  const [feedback, setFeedback] = useState<{ ok: boolean; message: string } | null>(null);
  const dirInputRef = useRef<HTMLInputElement>(null);
  const passInputRef = useRef<HTMLInputElement>(null);

  const applySettings = (cfg: SyncSettings) => {
    setEnabled(cfg.enabled);
    setSyncDir(cfg.sync_dir || '');
    setIncludePasswords(cfg.include_passwords);
    setIncludeLlmProfiles(cfg.include_llm_profiles);
    setIncludeLlmKeys(cfg.include_llm_keys);
    setAutoSyncOnStart(cfg.auto_sync_on_start);
    setAutoSyncOnExit(cfg.auto_sync_on_exit);
    setEncryptionEnabled(cfg.encryption_enabled);
    setHasPassphrase(cfg.has_passphrase);
    setLastSyncAt(cfg.last_sync_at || '');
    setLastSyncStatus(cfg.last_sync_status || '');
    setLastSyncMessage(cfg.last_sync_message || '');
    setUpdatedAt(cfg.updated_at || '');
  };

  useEffect(() => {
    let active = true;
    api
      .getSyncSettings()
      .then((cfg) => {
        if (active) applySettings(cfg);
      })
      .catch((e) => {
        if (active) setFeedback({ ok: false, message: `读取同步配置失败：${(e as Error).message}` });
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const buildPayload = () => ({
    enabled,
    sync_dir: syncDir.trim(),
    include_passwords: includePasswords,
    include_llm_profiles: includeLlmProfiles,
    include_llm_keys: includeLlmKeys,
    auto_sync_on_start: autoSyncOnStart,
    auto_sync_on_exit: autoSyncOnExit,
    encryption_enabled: encryptionEnabled,
    ...(passphrase.trim() ? { passphrase: passphrase.trim() } : {}),
  });

  const handlePickDir = async () => {
    const picked = await pickSyncDirectory(syncDir || undefined);
    if (picked) {
      setSyncDir(picked);
      setEnabled(true);
    }
  };

  const handleSave = async (): Promise<boolean> => {
    const effectiveEnabled = enabled || Boolean(syncDir.trim());
    if (effectiveEnabled && !syncDir.trim()) {
      setFeedback({ ok: false, message: '开启同步前，请先选择或填写同步目录路径' });
      dirInputRef.current?.focus();
      return false;
    }
    if (effectiveEnabled && encryptionEnabled && !hasPassphrase && !passphrase.trim()) {
      setFeedback({ ok: false, message: '已开启端到端加密，请先填写同步口令（或关闭加密开关）' });
      passInputRef.current?.focus();
      return false;
    }
    setSaving(true);
    setFeedback(null);
    try {
      const payload = { ...buildPayload(), enabled: effectiveEnabled };
      const saved = await api.saveSyncSettings(payload);
      applySettings(saved);
      setPassphrase('');
      setSavedFlash(true);
      setTimeout(() => setSavedFlash(false), 1800);
      setFeedback({ ok: true, message: '同步配置已保存' });
      onNotify?.('同步配置已保存');
      return true;
    } catch (e) {
      setFeedback({ ok: false, message: `保存失败：${(e as Error).message}` });
      return false;
    } finally {
      setSaving(false);
    }
  };

  const runSync = async (mode: 'push' | 'pull' | 'sync') => {
    if (!syncDir.trim()) {
      setFeedback({ ok: false, message: '请先选择或填写同步目录路径' });
      dirInputRef.current?.focus();
      return;
    }
    if (encryptionEnabled && !hasPassphrase && !passphrase.trim()) {
      setFeedback({ ok: false, message: '已开启端到端加密，请先填写同步口令（或关闭加密开关）' });
      passInputRef.current?.focus();
      return;
    }

    setSyncingAction(mode);
    setFeedback(null);
    try {
      // Save latest form state first so encryption/include flags take effect immediately
      const saved = await api.saveSyncSettings({ ...buildPayload(), enabled: true });
      applySettings(saved);
      const override = {
        sync_dir: syncDir.trim(),
        ...(passphrase.trim() ? { passphrase: passphrase.trim() } : {}),
      };
      const res =
        mode === 'push'
          ? await api.syncPush(override)
          : mode === 'pull'
          ? await api.syncPull(override)
          : await api.syncNow(override);
      setPassphrase('');
      setFeedback({ ok: res.ok, message: res.message });
      onNotify?.(res.message);
      const refreshed = await api.getSyncSettings();
      applySettings(refreshed);
      if (mode === 'pull' || mode === 'sync') {
        onSynced?.();
      }
    } catch (e) {
      setFeedback({ ok: false, message: (e as Error).message });
    } finally {
      setSyncingAction(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-xl bg-slate-900 border border-slate-700 rounded-xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-2 font-semibold text-white text-sm">
            <Cloud className="w-4 h-4 text-sky-400" />
            <span>网盘目录同步（连接配置 + 本地知识库）</span>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4 text-xs overflow-y-auto">
          {loading ? (
            <div className="py-10 flex items-center justify-center gap-2 text-slate-400">
              <Loader2 className="w-4 h-4 animate-spin text-sky-400" /> 加载同步配置...
            </div>
          ) : (
            <>
              {/* Live Sync Status Bar */}
              <div
                className={`p-3 rounded-lg border space-y-1 ${
                  enabled && syncDir.trim()
                    ? lastSyncStatus === 'error'
                      ? 'bg-rose-500/10 border-rose-500/35'
                      : 'bg-emerald-500/10 border-emerald-500/35'
                    : 'bg-slate-950/70 border-slate-800'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 font-semibold text-white">
                    <span
                      className={`w-2 h-2 rounded-full shrink-0 ${
                        enabled && syncDir.trim()
                          ? lastSyncStatus === 'error'
                            ? 'bg-rose-400'
                            : 'bg-emerald-400'
                          : 'bg-slate-500'
                      }`}
                    />
                    <span>{enabled && syncDir.trim() ? '已启用目录同步' : '未启用目录同步'}</span>
                  </div>
                  {enabled && syncDir.trim() && (
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-900/80 border border-slate-700 text-slate-300">
                      {encryptionEnabled ? (hasPassphrase ? 'AES-256 加密' : '待设加密口令') : '明文快照'}
                    </span>
                  )}
                </div>
                {enabled && syncDir.trim() ? (
                  <div className="text-[11px] text-slate-300 space-y-0.5 pl-4">
                    <div className="font-mono text-[10px] text-slate-400 truncate" title={syncDir}>
                      目录：{syncDir}
                    </div>
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-slate-400">
                      {updatedAt && <span>配置保存：{new Date(updatedAt).toLocaleString()}</span>}
                      {lastSyncAt ? (
                        <span>上次同步：{new Date(lastSyncAt).toLocaleString()}</span>
                      ) : (
                        <span>尚未执行同步</span>
                      )}
                    </div>
                    {lastSyncMessage && (
                      <div className={`text-[10px] ${lastSyncStatus === 'error' ? 'text-rose-300' : 'text-emerald-300/90'}`}>
                        {lastSyncMessage}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="text-[11px] text-slate-400 pl-4">
                    选择百度网盘同步空间（或 iCloud / OneDrive / 坚果云）目录即可开启多端同步。
                  </div>
                )}
              </div>

              {/* Enable switch + Directory */}
              <div className="space-y-2">
                <label className="flex items-center justify-between cursor-pointer">
                  <span className="font-medium text-white">启用目录同步</span>
                  <input
                    type="checkbox"
                    checked={enabled}
                    onChange={(e) => setEnabled(e.target.checked)}
                    className="accent-sky-500 w-4 h-4"
                  />
                </label>

                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">同步目录路径</label>
                  <div className="flex gap-2">
                    <input
                      ref={dirInputRef}
                      value={syncDir}
                      onChange={(e) => {
                        const val = e.target.value;
                        setSyncDir(val);
                        if (val.trim() && !enabled) setEnabled(true);
                      }}
                      placeholder={
                        isMacOS()
                          ? '/Users/you/BaiduNetdisk/sql-tools-sync'
                          : 'D:\\BaiduNetdisk\\sql-tools-sync'
                      }
                      className="flex-1 bg-slate-950 border border-slate-700 focus:border-sky-500 rounded px-3 py-1.5 text-white font-mono text-xs outline-none"
                    />
                    {isElectronRuntime() && (
                      <button
                        type="button"
                        onClick={handlePickDir}
                        className="flex items-center gap-1 px-3 py-1.5 rounded border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-200 shrink-0 transition"
                      >
                        <FolderOpen className="w-3.5 h-3.5 text-sky-400" /> 选择目录
                      </button>
                    )}
                  </div>
                  <p className="mt-1 text-[10px] text-slate-500">
                    说明：在目录内原子读写 <code className="font-mono text-slate-400">sql-tools-sync.json</code> 快照并本地重建知识库索引，无需网盘 Token，多端使用不损坏数据库。
                  </p>
                </div>
              </div>

              {/* Encryption */}
              <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800 space-y-2.5">
                <label className="flex items-center justify-between cursor-pointer">
                  <span className="flex items-center gap-1.5 font-medium text-white">
                    <Lock className="w-3.5 h-3.5 text-emerald-400" />
                    端到端加密（AES-256-GCM，强烈推荐）
                    {hasPassphrase && (
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/40 text-[10px] text-emerald-300 font-normal">
                        ✓ 已保存口令
                      </span>
                    )}
                  </span>
                  <input
                    type="checkbox"
                    checked={encryptionEnabled}
                    onChange={(e) => setEncryptionEnabled(e.target.checked)}
                    className="accent-emerald-500 w-4 h-4"
                  />
                </label>
                {encryptionEnabled && (
                  <div>
                    <input
                      ref={passInputRef}
                      type="password"
                      value={passphrase}
                      onChange={(e) => setPassphrase(e.target.value)}
                      placeholder={hasPassphrase ? '已设置同步口令（留空保持不变，输入新口令可修改）' : '请输入跨设备一致的同步口令...'}
                      className="w-full bg-slate-900 border border-slate-700 focus:border-emerald-500 rounded px-3 py-1.5 text-white font-mono text-xs outline-none"
                    />
                    <p className="mt-1 text-[10px] text-slate-500">
                      文件在写入网盘前于本地加密，其他电脑拉取时填写相同口令即可解密合并。
                    </p>
                  </div>
                )}
              </div>

              {/* Scope & Automation */}
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800 space-y-2">
                  <div className="text-[11px] font-semibold text-slate-300">同步内容</div>
                  <div className="text-[10px] text-slate-500">默认同步：连接配置、权限脱敏策略、虚拟关系、知识库文档</div>
                  <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includePasswords}
                      onChange={(e) => setIncludePasswords(e.target.checked)}
                      className="accent-sky-500"
                    />
                    <span>包含数据库连接密码</span>
                  </label>
                  <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeLlmProfiles}
                      onChange={(e) => setIncludeLlmProfiles(e.target.checked)}
                      className="accent-sky-500"
                    />
                    <span>包含模型供应商配置</span>
                  </label>
                  <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeLlmKeys}
                      disabled={!includeLlmProfiles}
                      onChange={(e) => setIncludeLlmKeys(e.target.checked)}
                      className="accent-sky-500 disabled:opacity-40"
                    />
                    <span className={!includeLlmProfiles ? 'opacity-40' : ''}>包含模型 API Key</span>
                  </label>
                </div>

                <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800 space-y-2">
                  <div className="text-[11px] font-semibold text-slate-300">自动同步时机</div>
                  <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={autoSyncOnStart}
                      onChange={(e) => setAutoSyncOnStart(e.target.checked)}
                      className="accent-sky-500"
                    />
                    <span>启动应用时自动拉取并合并</span>
                  </label>
                  <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={autoSyncOnExit}
                      onChange={(e) => setAutoSyncOnExit(e.target.checked)}
                      className="accent-sky-500"
                    />
                    <span>退出应用时自动推送最新快照</span>
                  </label>
                </div>
              </div>
            </>
          )}
        </div>

        {/* Pinned Feedback Banner (always visible above footer) */}
        {feedback && (
          <div className="px-5 py-2 border-t border-slate-800 bg-slate-900 shrink-0">
            <div
              className={`flex items-start gap-2 px-3 py-2 rounded border text-xs ${
                feedback.ok
                  ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                  : 'bg-rose-500/10 border-rose-500/40 text-rose-300'
              }`}
            >
              {feedback.ok ? (
                <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
              ) : (
                <XCircle className="w-4 h-4 shrink-0 mt-0.5" />
              )}
              <span className="break-all">{feedback.message}</span>
            </div>
          </div>
        )}

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 bg-slate-950/60 border-t border-slate-800 shrink-0">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={loading || Boolean(syncingAction) || saving}
              onClick={() => runSync('pull')}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-200 disabled:opacity-40"
              title="从同步目录读取快照并合并到本地"
            >
              {syncingAction === 'pull' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              拉取合并
            </button>
            <button
              type="button"
              disabled={loading || Boolean(syncingAction) || saving}
              onClick={() => runSync('push')}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-200 disabled:opacity-40"
              title="将本地配置与知识库写入同步目录"
            >
              {syncingAction === 'push' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              推送快照
            </button>
            <button
              type="button"
              disabled={loading || Boolean(syncingAction) || saving}
              onClick={() => runSync('sync')}
              className="flex items-center gap-1 px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white disabled:opacity-40"
              title="先拉取合并远端更新，再推送合并后的最新快照"
            >
              {syncingAction === 'sync' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
              立即双向同步
            </button>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={onClose} className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-white">
              关闭
            </button>
            <button
              type="button"
              onClick={handleSave}
              disabled={loading || saving || Boolean(syncingAction)}
              className={`flex items-center gap-1 px-4 py-1.5 rounded text-xs font-medium text-white disabled:opacity-40 transition ${
                savedFlash ? 'bg-emerald-600' : 'bg-sky-600 hover:bg-sky-500'
              }`}
            >
              {saving ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> 保存中...
                </>
              ) : savedFlash ? (
                <>
                  <Check className="w-3.5 h-3.5" /> 已保存
                </>
              ) : (
                '保存配置'
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
