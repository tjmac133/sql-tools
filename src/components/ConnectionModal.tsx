import React, { useState } from 'react';
import { CheckCircle2, Database, Loader2, X, XCircle } from 'lucide-react';
import { api } from '../lib/api';
import { isMacOS } from '../lib/desktopBridge';
import type { ConnectionRecord, DbType, EnvTag } from '../lib/types';

const DB_DEFAULTS: Record<DbType, { port?: number; label: string }> = {
  sqlite: { label: 'SQLite (本地文件)' },
  mysql: { port: 3306, label: 'MySQL' },
  mariadb: { port: 3306, label: 'MariaDB' },
  postgres: { port: 5432, label: 'PostgreSQL' },
  oracle: { port: 1521, label: 'Oracle (Thin Mode)' },
  mssql: { port: 1433, label: 'SQL Server' },
  doris: { port: 9030, label: 'Apache Doris / StarRocks' },
  db2: { port: 50000, label: 'IBM DB2' },
  mongodb: { port: 27017, label: 'MongoDB' },
  redis: { port: 6379, label: 'Redis' },
};

interface Props {
  initialConn?: ConnectionRecord | null;
  onClose: () => void;
  onSaved: (conn: ConnectionRecord) => void;
}

export const ConnectionModal: React.FC<Props> = ({ initialConn, onClose, onSaved }) => {
  const isEdit = Boolean(initialConn);
  const [name, setName] = useState(initialConn?.name || '');
  const [dbType, setDbType] = useState<DbType>(initialConn?.db_type || 'mysql');
  const [envTag, setEnvTag] = useState<EnvTag>(initialConn?.env_tag || 'DEV');
  const [host, setHost] = useState(initialConn?.host ?? '127.0.0.1');
  const [port, setPort] = useState(
    initialConn?.port != null
      ? String(initialConn.port)
      : String(DB_DEFAULTS[initialConn?.db_type || 'mysql'].port ?? '')
  );
  const [databaseName, setDatabaseName] = useState(initialConn?.database_name || '');
  const [username, setUsername] = useState(initialConn?.username || '');
  const [password, setPassword] = useState('');
  const [filePath, setFilePath] = useState(initialConn?.file_path || '');
  const [uri, setUri] = useState(initialConn?.uri || '');
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [saving, setSaving] = useState(false);

  const handleTypeChange = (t: DbType) => {
    setDbType(t);
    if (DB_DEFAULTS[t].port) setPort(String(DB_DEFAULTS[t].port));
    setTestResult(null);
  };

  const payload = () => ({
    ...(initialConn ? { id: initialConn.id } : {}),
    name: name.trim() || `${DB_DEFAULTS[dbType].label} 连接`,
    db_type: dbType,
    env_tag: envTag,
    host: dbType === 'sqlite' ? null : host,
    port: dbType === 'sqlite' ? null : Number(port) || undefined,
    database_name: databaseName,
    username,
    password,
    file_path: dbType === 'sqlite' ? filePath : null,
    uri: uri || null,
    ...(initialConn?.options ? { options: initialConn.options } : {}),
  });

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testConnection(payload());
      setTestResult({
        ok: res.ok,
        message: res.ok ? `${res.server_version} (${res.latency_ms}ms)` : res.message,
      });
    } catch (e) {
      setTestResult({ ok: false, message: (e as Error).message });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const saved = await api.saveConnection(payload());
      onSaved(saved);
    } catch (e) {
      setTestResult({ ok: false, message: (e as Error).message });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-xl bg-slate-900 border border-slate-700 rounded-xl shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-800">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Database className="w-4 h-4 text-sky-400" />
            {isEdit ? `编辑数据库连接 · ${initialConn?.name}` : '新建数据库连接（默认零信任：AI 权限 NONE）'}
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-3.5 text-sm">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs text-slate-400 block mb-1">数据库类型</label>
              <select
                value={dbType}
                onChange={(e) => handleTypeChange(e.target.value as DbType)}
                className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white"
              >
                {(Object.keys(DB_DEFAULTS) as DbType[]).map((t) => (
                  <option key={t} value={t}>
                    {DB_DEFAULTS[t].label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-xs text-slate-400 block mb-1">环境风险标签</label>
              <select
                value={envTag}
                onChange={(e) => setEnvTag(e.target.value as EnvTag)}
                className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white"
              >
                <option value="DEV">DEV（开发环境 - 绿）</option>
                <option value="STAGING">STAGING（预发环境 - 橙）</option>
                <option value="PROD">PROD（生产环境 - 红，风险上调）</option>
              </select>
            </div>
          </div>

          <div>
            <label className="text-xs text-slate-400 block mb-1">连接名称</label>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：订单主库-测试"
              className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white"
            />
          </div>

          {dbType === 'sqlite' ? (
            <div>
              <label className="text-xs text-slate-400 block mb-1">SQLite 文件路径</label>
              <input
                value={filePath}
                onChange={(e) => setFilePath(e.target.value)}
                placeholder={isMacOS() ? '/Users/you/data/app.sqlite' : 'C:\\data\\app.sqlite'}
                className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
              />
            </div>
          ) : (
            <>
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-2">
                  <label className="text-xs text-slate-400 block mb-1">主机 Host</label>
                  <input
                    value={host}
                    onChange={(e) => setHost(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400 block mb-1">端口 Port</label>
                  <input
                    value={port}
                    onChange={(e) => setPort(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
              </div>
              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="text-xs text-slate-400 block mb-1">
                    {dbType === 'redis' ? '默认 DB 索引 (可选)' : dbType === 'oracle' ? 'Service Name' : '默认数据库 (可选，留空列全部)'}
                  </label>
                  <input
                    value={databaseName}
                    onChange={(e) => setDatabaseName(e.target.value)}
                    placeholder={dbType === 'redis' ? '0' : '留空展开全部有权限库'}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400 block mb-1">用户名</label>
                  <input
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400 block mb-1">密码</label>
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={isEdit && initialConn?.has_password ? '留空则保留原密码' : ''}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
              </div>
              {(dbType === 'mongodb' || dbType === 'oracle') && (
                <div>
                  <label className="text-xs text-slate-400 block mb-1">连接 URI / DSN（可选）</label>
                  <input
                    value={uri}
                    onChange={(e) => setUri(e.target.value)}
                    placeholder={dbType === 'mongodb' ? 'mongodb://user:pass@host:27017/' : 'host:1521/ORCLPDB1'}
                    className="w-full bg-slate-950 border border-slate-700 rounded px-3 py-1.5 text-white font-mono text-xs"
                  />
                </div>
              )}
            </>
          )}

          {testResult && (
            <div
              className={`flex items-center gap-2 px-3 py-2 rounded border text-xs ${
                testResult.ok
                  ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                  : 'bg-rose-500/10 border-rose-500/40 text-rose-300'
              }`}
            >
              {testResult.ok ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <XCircle className="w-4 h-4 shrink-0" />}
              <span>{testResult.message}</span>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between px-5 py-3 bg-slate-950/60 border-t border-slate-800">
          <button
            onClick={handleTest}
            disabled={testing}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded border border-slate-700 hover:bg-slate-800 text-xs text-slate-200"
          >
            {testing && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            测试连接
          </button>
          <div className="flex gap-2">
            <button onClick={onClose} className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-white">
              取消
            </button>
            <button
              onClick={handleSave}
              disabled={saving}
              className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white"
            >
              {saving ? '保存中...' : isEdit ? '保存修改' : '保存连接'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
