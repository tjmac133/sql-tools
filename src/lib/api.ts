import { getEngineBaseUrl } from './desktopBridge';
import type {
  AuditLogItem,
  AutocompleteMeta,
  ColumnProfile,
  ConnectionRecord,
  CopilotResponse,
  DataKnowledgeBuildResult,
  KnowledgeDoc,
  LLMProviderPreset,
  LLMProviderProfile,
  LLMSettings,
  MutationProposal,
  ObjectSchema,
  ObjectSummary,
  PermissionTable,
  QueryResult,
  SAG2SearchResult,
  SqlHintItem,
  SyncActionResult,
  SyncSettings,
  VirtualRelation,
} from './types';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const base = await getEngineBaseUrl();
  const res = await fetch(`${base}${path}`, {
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    const rawText = await res.text().catch(() => '');
    if (rawText) {
      try {
        const data = JSON.parse(rawText);
        if (typeof data.detail === 'string') message = data.detail;
        else if (data.detail?.message) message = data.detail.message;
        else message = JSON.stringify(data.detail || data);
      } catch {
        message = rawText.slice(0, 400);
      }
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () =>
    request<{ ok: boolean; sag2_backend: string; connection_count: number; pending_reviews: number }>('/api/health'),

  listConnections: () => request<ConnectionRecord[]>('/api/connections'),
  saveConnection: (payload: Partial<ConnectionRecord> & { password?: string }) =>
    request<ConnectionRecord>('/api/connections', { method: 'POST', body: JSON.stringify(payload) }),
  testConnection: (payload: Record<string, unknown>) =>
    request<{ ok: boolean; server_version: string; latency_ms: number; message: string }>('/api/connections/test', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  renameConnection: (id: string, name: string) =>
    request<ConnectionRecord>(`/api/connections/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  duplicateConnection: (id: string, name?: string) =>
    request<ConnectionRecord>(`/api/connections/${id}/duplicate`, {
      method: 'POST',
      body: JSON.stringify(name ? { name } : {}),
    }),
  deleteConnection: (id: string) =>
    request<{ ok: boolean; sag2_cleanup?: { removed_files: string[]; removed_docs: number } }>(`/api/connections/${id}`, {
      method: 'DELETE',
    }),

  listDatabases: (connId: string) =>
    request<{ connection_id: string; databases: string[] }>(`/api/connections/${connId}/databases`),
  listObjects: (connId: string, database?: string) =>
    request<ObjectSummary[]>(
      `/api/connections/${connId}/objects${database ? `?database=${encodeURIComponent(database)}` : ''}`
    ),
  getAutocompleteMeta: (connId: string, database?: string, refresh?: boolean) => {
    const qs = new URLSearchParams();
    if (database) qs.set('database', database);
    if (refresh) qs.set('refresh', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<AutocompleteMeta>(`/api/connections/${connId}/autocomplete-meta${suffix}`);
  },
  getSqlHints: (connId: string, sql: string, database?: string) =>
    request<{ hints: SqlHintItem[] }>(`/api/connections/${connId}/sql-hints`, {
      method: 'POST',
      body: JSON.stringify({ sql, database: database || undefined }),
    }),
  getObjectSchema: (connId: string, name: string, database?: string) =>
    request<ObjectSchema>(
      `/api/connections/${connId}/objects/${encodeURIComponent(name)}/schema${database ? `?database=${encodeURIComponent(database)}` : ''}`
    ),
  browseData: (connId: string, name: string, params: { limit?: number; offset?: number; where?: string; ai_mask?: boolean; database?: string }) => {
    const qs = new URLSearchParams();
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    if (params.where) qs.set('where', params.where);
    if (params.ai_mask) qs.set('ai_mask', 'true');
    if (params.database) qs.set('database', params.database);
    return request<{ columns: string[]; rows: Array<Record<string, unknown>>; total_count: number; masked_notes: string[] }>(
      `/api/connections/${connId}/objects/${encodeURIComponent(name)}/data?${qs.toString()}`
    );
  },
  profileObject: (connId: string, name: string, database?: string) =>
    request<ColumnProfile[]>(
      `/api/connections/${connId}/objects/${encodeURIComponent(name)}/profile${database ? `?database=${encodeURIComponent(database)}` : ''}`
    ),
  executeQuery: (connId: string, sql: string, mode: 'HUMAN_READ' | 'AI_PREVIEW_MASKED', explain = false, database?: string) =>
    request<QueryResult>(`/api/connections/${connId}/query`, {
      method: 'POST',
      body: JSON.stringify({ sql, mode, limit: 200, explain, database: database || undefined }),
    }),
  exportSql: (connId: string, params: { database?: string; table?: string; include_data?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.database) qs.set('database', params.database);
    if (params.table) qs.set('table', params.table);
    qs.set('include_data', params.include_data === false ? 'false' : 'true');
    return request<{ filename: string; sql: string; table_count: number; row_count: number }>(
      `/api/connections/${connId}/export-sql?${qs.toString()}`
    );
  },
  exportTableData: (connId: string, table: string, format: 'csv' | 'json', database?: string) => {
    const qs = new URLSearchParams({ table, format });
    if (database) qs.set('database', database);
    return request<{ filename: string; mime_type: string; content: string; row_count: number }>(
      `/api/connections/${connId}/export-data?${qs.toString()}`
    );
  },
  backupDatabase: (connId: string, database?: string) =>
    request<{ ok: boolean; filename: string; backup_path: string; size_bytes: number; table_count: number; row_count: number; sql: string }>(
      `/api/connections/${connId}/backup${database ? `?database=${encodeURIComponent(database)}` : ''}`,
      { method: 'POST' }
    ),
  importSql: (connId: string, payload: { sql: string; database?: string; filename?: string }) =>
    request<{ ok: boolean; filename: string; affected_rows: number; latency_ms: number }>(
      `/api/connections/${connId}/import-sql`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  getPermissions: (connId: string, database?: string) =>
    request<{ connection_id: string; tables: PermissionTable[] }>(
      `/api/connections/${connId}/permissions${database ? `?database=${encodeURIComponent(database)}` : ''}`
    ),
  savePermissions: (connId: string, tables: PermissionTable[]) =>
    request<{ ok: boolean; sag2_sync: Record<string, unknown> }>(`/api/connections/${connId}/permissions`, {
      method: 'PUT',
      body: JSON.stringify({ tables }),
    }),
  autoDetectPermissions: (connId: string) =>
    request<{ recommendations: Array<{ object_name: string; columns: PermissionTable['columns'] }> }>(
      `/api/connections/${connId}/permissions/auto-detect`,
      { method: 'POST' }
    ),

  listRelations: (connId: string) => request<VirtualRelation[]>(`/api/connections/${connId}/relations`),
  addRelation: (connId: string, payload: Omit<VirtualRelation, 'id' | 'connection_id'>) =>
    request<VirtualRelation>(`/api/connections/${connId}/relations`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteRelation: (relId: string) => request<{ ok: boolean }>(`/api/relations/${relId}`, { method: 'DELETE' }),

  listKnowledgeDocs: (connId?: string) =>
    request<KnowledgeDoc[]>(`/api/knowledge/docs${connId ? `?connection_id=${encodeURIComponent(connId)}` : ''}`),
  createKnowledgeDoc: (payload: Omit<KnowledgeDoc, 'id' | 'updated_at'>) =>
    request<KnowledgeDoc>('/api/knowledge/docs', { method: 'POST', body: JSON.stringify(payload) }),
  deleteKnowledgeDoc: (docId: string) => request<{ ok: boolean }>(`/api/knowledge/docs/${docId}`, { method: 'DELETE' }),
  syncKnowledge: (connId: string, database?: string) =>
    request<Record<string, unknown>>(
      `/api/knowledge/sync/${connId}${database ? `?database=${encodeURIComponent(database)}` : ''}`,
      { method: 'POST' }
    ),
  buildKnowledgeFromDB: (connId: string, database?: string) =>
    request<DataKnowledgeBuildResult>(
      `/api/knowledge/build-from-db/${connId}${database ? `?database=${encodeURIComponent(database)}` : ''}`,
      { method: 'POST' }
    ),
  getKnowledgeStats: (connId: string, database?: string) =>
    request<{ backend_mode: string; index_file?: string; total_chunks: number; by_type: Record<string, number>; total_edges: number }>(
      `/api/knowledge/stats/${connId}${database ? `?database=${encodeURIComponent(database)}` : ''}`
    ),
  searchKnowledge: (connection_id: string, query: string, max_hops = 2, database?: string) =>
    request<SAG2SearchResult>('/api/knowledge/search', {
      method: 'POST',
      body: JSON.stringify({ connection_id, database: database || undefined, query, max_hops, top_k: 6 }),
    }),

  proposeReview: (payload: { connection_id: string; database?: string; statement: string; title?: string; business_intent?: string; source?: string }) =>
    request<MutationProposal>('/api/reviews/propose', { method: 'POST', body: JSON.stringify(payload) }),
  listReviews: (connId?: string, status?: string) => {
    const qs = new URLSearchParams();
    if (connId) qs.set('connection_id', connId);
    if (status) qs.set('status', status);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<MutationProposal[]>(`/api/reviews${suffix}`);
  },
  approveReview: (id: string, payload: { reviewer?: string; reviewer_comment?: string; confirm_token?: string }) =>
    request<MutationProposal>(`/api/reviews/${id}/approve`, { method: 'POST', body: JSON.stringify(payload) }),
  rejectReview: (id: string, payload: { reviewer?: string; reviewer_comment?: string }) =>
    request<MutationProposal>(`/api/reviews/${id}/reject`, { method: 'POST', body: JSON.stringify(payload) }),
  rollbackReview: (id: string, payload: { reviewer?: string; reason?: string }) =>
    request<MutationProposal>(`/api/reviews/${id}/rollback`, { method: 'POST', body: JSON.stringify(payload) }),

  listAuditLogs: (connId?: string) =>
    request<AuditLogItem[]>(`/api/audit-logs${connId ? `?connection_id=${encodeURIComponent(connId)}` : ''}`),

  listLLMProviders: () => request<LLMProviderPreset[]>('/api/settings/llm/providers'),
  getLLMSettings: () => request<LLMSettings>('/api/settings/llm'),
  saveLLMSettings: (payload: LLMSettings) =>
    request<LLMSettings>('/api/settings/llm', { method: 'PUT', body: JSON.stringify(payload) }),
  saveLLMProfile: (payload: LLMProviderProfile) =>
    request<LLMProviderProfile>('/api/settings/llm/profiles', { method: 'POST', body: JSON.stringify(payload) }),
  activateLLMProfile: (pid: string) =>
    request<LLMSettings>(`/api/settings/llm/profiles/${pid}/activate`, { method: 'POST' }),
  deleteLLMProfile: (pid: string) =>
    request<{ ok: boolean }>(`/api/settings/llm/profiles/${pid}`, { method: 'DELETE' }),
  testLLMConnection: (payload: {
    profile_id?: string;
    api_format: 'openai' | 'anthropic';
    base_url: string;
    model: string;
    api_key?: string;
    custom_headers?: Record<string, string>;
  }) =>
    request<{ ok: boolean; latency_ms: number; message: string }>('/api/settings/llm/test', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  copilotChat: (connection_id: string, message: string, history: Array<{ role: string; content: string }>, database?: string) =>
    request<CopilotResponse>('/api/copilot/chat', {
      method: 'POST',
      body: JSON.stringify({ connection_id, database: database || undefined, message, history }),
    }),
  copilotFeedback: (payload: {
    connection_id: string;
    database?: string;
    rating: 'good' | 'bad';
    user_query: string;
    assistant_reply: string;
    sql?: string;
    correction_note?: string;
  }) =>
    request<{ ok: boolean; rating: 'good' | 'bad'; message: string }>('/api/copilot/feedback', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getSyncSettings: () => request<SyncSettings>('/api/settings/sync'),
  saveSyncSettings: (payload: Partial<SyncSettings>) =>
    request<SyncSettings>('/api/settings/sync', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  syncPush: (payload?: { sync_dir?: string; passphrase?: string }) =>
    request<SyncActionResult>('/api/sync/push', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  syncPull: (payload?: { sync_dir?: string; passphrase?: string }) =>
    request<SyncActionResult>('/api/sync/pull', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  syncNow: (payload?: { sync_dir?: string; passphrase?: string }) =>
    request<SyncActionResult>('/api/sync/now', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
};
