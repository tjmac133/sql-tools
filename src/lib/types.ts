export type DbType =
  | 'sqlite'
  | 'mysql'
  | 'mariadb'
  | 'postgres'
  | 'oracle'
  | 'mssql'
  | 'doris'
  | 'db2'
  | 'mongodb'
  | 'redis';

export type EnvTag = 'DEV' | 'STAGING' | 'PROD';
export type AccessLevel = 'NONE' | 'METADATA_ONLY' | 'READ_DATA' | 'PROPOSE_WRITE';
export type ColumnPolicyMode = 'PLAIN' | 'MASK' | 'BLOCK';
export type MaskType = 'PHONE' | 'ID_CARD' | 'EMAIL' | 'NAME' | 'AMOUNT' | 'HASH' | 'PARTIAL';
export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
export type ProposalStatus =
  | 'PENDING_REVIEW'
  | 'APPROVED_EXECUTED'
  | 'REJECTED'
  | 'DRIFT_ABORTED'
  | 'EXECUTION_FAILED'
  | 'ROLLED_BACK';

export interface ConnectionRecord {
  id: string;
  name: string;
  db_type: DbType;
  env_tag: EnvTag;
  host?: string | null;
  port?: number | null;
  database_name: string;
  username?: string;
  file_path?: string | null;
  uri?: string | null;
  options?: Record<string, unknown>;
  has_password?: boolean;
}

export interface ObjectSummary {
  name: string;
  object_type: string;
  row_count?: number | null;
  comment?: string;
  access_level: AccessLevel;
}

export interface ColumnInfo {
  name: string;
  data_type: string;
  nullable: boolean;
  primary_key: boolean;
  default_value?: string | null;
  comment?: string;
}

export interface ObjectSchema {
  name: string;
  schema?: string;
  tablespace?: string;
  comment?: string;
  object_type: string;
  columns: ColumnInfo[];
  indexes: Array<{ name: string; columns: string[]; unique: boolean }>;
  foreign_keys: Array<{ from_column: string; to_table: string; to_column: string; on_delete?: string; on_update?: string }>;
  ddl: string;
  row_count?: number | null;
  access_level: AccessLevel;
  column_policies: Record<string, { column_name: string; policy: ColumnPolicyMode; mask_type: MaskType; reason?: string }>;
  virtual_relations: VirtualRelation[];
}

export interface ColumnProfile {
  column: string;
  data_type: string;
  total_count: number;
  null_count: number;
  null_pct: number;
  distinct_count: number;
  min_value?: string | null;
  max_value?: string | null;
  top_values: Array<{ value: string; count: number; pct: number }>;
}

export interface QueryResult {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated?: boolean;
  latency_ms: number;
  masked_notes?: string[];
  rewritten_sql?: string;
  explain?: {
    raw_lines: string[];
    nodes: Array<{ id: number; parent: number; detail: string; is_full_scan: boolean }>;
    uses_full_scan: boolean;
    summary: string;
  } | null;
}

export interface PermissionColumn {
  column_name: string;
  data_type?: string;
  primary_key?: boolean;
  policy: ColumnPolicyMode;
  mask_type: MaskType;
  reason?: string;
}

export interface PermissionTable {
  object_name: string;
  object_type: string;
  row_count?: number | null;
  access_level: AccessLevel;
  columns: PermissionColumn[];
}

export interface VirtualRelation {
  id: string;
  connection_id: string;
  source_table: string;
  source_column: string;
  target_table: string;
  target_column: string;
  relation_type: string;
  description: string;
}

export interface KnowledgeDoc {
  id: string;
  connection_id?: string | null;
  title: string;
  doc_type: string;
  content: string;
  tags: string[];
  updated_at?: string;
}

export interface SAG2SearchResult {
  query: string;
  backend_mode: string;
  latency_ms: number;
  hops: Array<{
    hop: number;
    query_terms: string[];
    activated_entities: string[];
    chunk_ids: string[];
    note: string;
  }>;
  activated_entities: string[];
  evidence_chunks: Array<{
    chunk_id: string;
    source_type: string;
    source_ref: string;
    title: string;
    content: string;
    score: number;
    hop: number;
    entities: string[];
  }>;
}

export interface DiffRow {
  pk: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  changed_fields: string[];
}

export interface MutationProposal {
  id: string;
  connection_id: string;
  title: string;
  business_intent: string;
  source: string;
  operation_category: string;
  operation_subtype: string;
  target_objects: string[];
  statement: string;
  status: ProposalStatus;
  risk_level: RiskLevel;
  risk_reasons: string[];
  expected_affected_count: number | null;
  table_total_count: number | null;
  affected_pct: number | null;
  explain_summary: Record<string, unknown>;
  diff_rows: DiffRow[];
  snapshot_row_count: number;
  rollback_sql: string;
  impact_explanation: string;
  sag2_evidence_refs: string[];
  confirm_token_required: string | null;
  actual_affected_count: number | null;
  post_verify_note: string;
  reviewer: string;
  reviewer_comment: string;
  error_message: string;
  created_at: string;
  executed_at?: string | null;
  rolled_back_at?: string | null;
}

export interface AuditLogItem {
  id: string;
  connection_id?: string | null;
  actor: string;
  action: string;
  target: string;
  outcome: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface LLMProviderPreset {
  provider_type: string;
  label: string;
  api_format: 'openai' | 'anthropic';
  base_url: string;
  models: string[];
  requires_key: boolean;
}

export interface LLMProviderProfile {
  id?: string;
  name: string;
  provider_type: string;
  api_format: 'openai' | 'anthropic';
  base_url: string;
  model: string;
  decision_model?: string;
  api_key?: string;
  temperature: number;
  custom_headers?: Record<string, string>;
  is_active: boolean;
  has_api_key?: boolean;
}

export interface LLMSettings {
  provider: string;
  api_format?: 'openai' | 'anthropic';
  base_url: string;
  model: string;
  decision_model?: string;
  temperature: number;
  enabled: boolean;
  has_api_key?: boolean;
  api_key?: string;
  active_profile_id?: string | null;
  profiles?: LLMProviderProfile[];
}

export interface AutocompleteTableMeta {
  name: string;
  object_type: string;
  row_count?: number | null;
  columns: Array<{
    name: string;
    data_type: string;
    primary_key: boolean;
    indexed: boolean;
  }>;
  foreign_keys: Array<{ from_column: string; to_table: string; to_column: string }>;
}

export interface AutocompleteMeta {
  connection_id: string;
  tables: AutocompleteTableMeta[];
  virtual_relations: VirtualRelation[];
}

export interface SqlHintItem {
  severity: 'error' | 'warning' | 'tip';
  category: string;
  title: string;
  detail: string;
  suggested_snippet?: string;
}

export interface GeneratedScriptItem {
  title: string;
  script: string;
  source: string;
  is_write: boolean;
  explanation: string;
}

export interface DataKnowledgeBuildResult {
  ok: boolean;
  doc: KnowledgeDoc;
  llm_used?: string | null;
  index_file?: string;
  learned_tables: Array<{
    table: string;
    access_level: string;
    row_count: number | null;
    indexed_columns: string[];
    enum_count: number;
    sampled_rows: number;
  }>;
  discovered_joins: string[];
  optimization_hints: string[];
  latency_ms: number;
}

export interface CopilotResponse {
  mode: string;
  reply: string;
  sag2_trace: SAG2SearchResult;
  generated_scripts?: GeneratedScriptItem[];
  query_results: Array<{
    ok: boolean;
    sql: string;
    columns: string[];
    rows: Array<Record<string, unknown>>;
    row_count: number;
    masked_notes?: string[];
  }>;
  proposals: MutationProposal[];
  blocked_events: Array<{
    ok: boolean;
    blocked: boolean;
    code?: string;
    error: string;
  }>;
}

export interface SyncSettings {
  enabled: boolean;
  sync_dir: string;
  include_passwords: boolean;
  include_llm_keys: boolean;
  include_llm_profiles: boolean;
  auto_sync_on_start: boolean;
  auto_sync_on_exit: boolean;
  encryption_enabled: boolean;
  has_passphrase: boolean;
  passphrase?: string;
  last_sync_at: string;
  last_sync_status: string;
  last_sync_message: string;
  updated_at?: string;
}

export interface SyncActionResult {
  ok: boolean;
  action: 'push' | 'pull' | 'sync';
  found?: boolean;
  file_path?: string;
  message: string;
  counts?: Record<string, number>;
  stats?: Record<string, unknown>;
}
