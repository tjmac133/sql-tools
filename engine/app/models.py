"""Pydantic v2 models for sql-tools (Python 3.9 compatible typing)."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

DbType = Literal[
    "sqlite",
    "mysql",
    "mariadb",
    "postgres",
    "oracle",
    "mssql",
    "doris",
    "db2",
    "mongodb",
    "redis",
]

EnvTag = Literal["DEV", "STAGING", "PROD"]
AccessLevel = Literal["NONE", "METADATA_ONLY", "READ_DATA", "PROPOSE_WRITE"]
ColumnPolicyMode = Literal["PLAIN", "MASK", "BLOCK"]
MaskType = Literal["PHONE", "ID_CARD", "EMAIL", "NAME", "AMOUNT", "HASH", "PARTIAL"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ProposalStatus = Literal[
    "PENDING_REVIEW",
    "APPROVED_EXECUTED",
    "REJECTED",
    "DRIFT_ABORTED",
    "EXECUTION_FAILED",
    "ROLLED_BACK",
]
QueryMode = Literal["HUMAN_READ", "AI_PREVIEW_MASKED"]


class ConnectionCreate(BaseModel):
    id: Optional[str] = None
    name: str
    db_type: DbType
    env_tag: EnvTag = "DEV"
    host: Optional[str] = "127.0.0.1"
    port: Optional[int] = None
    database_name: str = ""
    username: Optional[str] = ""
    password: Optional[str] = ""
    file_path: Optional[str] = None
    uri: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class ConnectionRenameRequest(BaseModel):
    name: str


class ConnectionDuplicateRequest(BaseModel):
    name: Optional[str] = None


class ConnectionTestRequest(BaseModel):
    id: Optional[str] = None
    db_type: DbType
    host: Optional[str] = "127.0.0.1"
    port: Optional[int] = None
    database_name: str = ""
    username: Optional[str] = ""
    password: Optional[str] = ""
    file_path: Optional[str] = None
    uri: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class ConnectionRecord(BaseModel):
    id: str
    name: str
    db_type: DbType
    env_tag: EnvTag
    host: Optional[str] = "127.0.0.1"
    port: Optional[int] = None
    database_name: str = ""
    username: Optional[str] = ""
    file_path: Optional[str] = None
    uri: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str
    has_password: bool = False


class ColumnInfo(BaseModel):
    name: str
    data_type: str
    nullable: bool = True
    primary_key: bool = False
    default_value: Optional[str] = None
    comment: Optional[str] = ""


class IndexInfo(BaseModel):
    name: str
    columns: List[str] = Field(default_factory=list)
    unique: bool = False


class ForeignKeyInfo(BaseModel):
    from_column: str
    to_table: str
    to_column: str
    on_delete: Optional[str] = None
    on_update: Optional[str] = None


class ObjectSummary(BaseModel):
    name: str
    object_type: str = "table"  # table | view | collection | key_prefix
    row_count: Optional[int] = None
    comment: Optional[str] = ""
    access_level: AccessLevel = "NONE"


class ObjectSchema(BaseModel):
    name: str
    object_type: str = "table"
    columns: List[ColumnInfo] = Field(default_factory=list)
    indexes: List[IndexInfo] = Field(default_factory=list)
    foreign_keys: List[ForeignKeyInfo] = Field(default_factory=list)
    ddl: str = ""
    row_count: Optional[int] = None
    comment: Optional[str] = ""


class ColumnProfile(BaseModel):
    column: str
    data_type: str
    total_count: int
    null_count: int
    null_pct: float
    distinct_count: int
    min_value: Optional[str] = None
    max_value: Optional[str] = None
    top_values: List[Dict[str, Any]] = Field(default_factory=list)


class QueryRequest(BaseModel):
    sql: str
    mode: QueryMode = "HUMAN_READ"
    limit: int = 200
    explain: bool = False
    database: Optional[str] = None


class ColumnPolicyItem(BaseModel):
    column_name: str
    policy: ColumnPolicyMode = "PLAIN"
    mask_type: MaskType = "PARTIAL"
    reason: Optional[str] = ""


class TablePermissionUpdate(BaseModel):
    object_name: str
    access_level: AccessLevel
    columns: List[ColumnPolicyItem] = Field(default_factory=list)


class PermissionsBulkUpdate(BaseModel):
    tables: List[TablePermissionUpdate]


class VirtualRelationCreate(BaseModel):
    source_table: str
    source_column: str
    target_table: str
    target_column: str
    relation_type: str = "N:1"
    description: str = ""


class KnowledgeDocCreate(BaseModel):
    connection_id: Optional[str] = None
    title: str
    doc_type: str = "business_rule"  # business_rule | dictionary | approved_sql
    content: str
    tags: List[str] = Field(default_factory=list)


class KnowledgeSearchRequest(BaseModel):
    query: str
    connection_id: str
    database: Optional[str] = None
    max_hops: int = 2
    top_k: int = 6


class SAG2HopStep(BaseModel):
    hop: int
    query_terms: List[str] = Field(default_factory=list)
    activated_entities: List[str] = Field(default_factory=list)
    chunk_ids: List[str] = Field(default_factory=list)
    note: str = ""


class SAG2EvidenceChunk(BaseModel):
    chunk_id: str
    source_type: str
    source_ref: str
    title: str
    content: str
    score: float
    hop: int
    entities: List[str] = Field(default_factory=list)


class SAG2SearchResult(BaseModel):
    query: str
    backend_mode: str
    latency_ms: float
    hops: List[SAG2HopStep] = Field(default_factory=list)
    activated_entities: List[str] = Field(default_factory=list)
    evidence_chunks: List[SAG2EvidenceChunk] = Field(default_factory=list)


class ProposalCreateRequest(BaseModel):
    connection_id: str
    database: Optional[str] = None
    statement: str
    title: Optional[str] = None
    business_intent: Optional[str] = None
    source: str = "HUMAN_PROPOSED"  # AI_AGENT | HUMAN_PROPOSED
    sag2_evidence_refs: List[str] = Field(default_factory=list)


class ProposalApproveRequest(BaseModel):
    reviewer: str = "local_admin"
    reviewer_comment: str = ""
    confirm_token: Optional[str] = None


class ProposalRejectRequest(BaseModel):
    reviewer: str = "local_admin"
    reviewer_comment: str = ""


class ProposalRollbackRequest(BaseModel):
    reviewer: str = "local_admin"
    reason: str = ""


class LLMProviderProfile(BaseModel):
    id: Optional[str] = None
    name: str
    provider_type: str = "openai_compatible"  # openai | deepseek | anthropic | gemini | qwen | zhipu | moonshot | doubao | ollama | custom
    api_format: str = "openai"  # openai | anthropic
    base_url: str
    model: str
    decision_model: Optional[str] = ""
    api_key: Optional[str] = None
    temperature: float = 0.1
    custom_headers: Dict[str, str] = Field(default_factory=dict)
    is_active: bool = False


class LLMTestRequest(BaseModel):
    profile_id: Optional[str] = None
    api_format: str = "openai"
    base_url: str
    model: str
    api_key: Optional[str] = None
    custom_headers: Dict[str, str] = Field(default_factory=dict)


class LLMSettingsUpdate(BaseModel):
    provider: str = "openai_compatible"
    api_format: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    api_key: Optional[str] = None
    decision_model: Optional[str] = None
    temperature: float = 0.1
    enabled: bool = False
    active_profile_id: Optional[str] = None
    profiles: Optional[List[LLMProviderProfile]] = None


class CopilotChatRequest(BaseModel):
    connection_id: str
    database: Optional[str] = None
    message: str
    history: List[Dict[str, str]] = Field(default_factory=list)


class CopilotFeedbackRequest(BaseModel):
    connection_id: str
    database: Optional[str] = None
    rating: Literal["good", "bad"]
    user_query: str
    assistant_reply: str = ""
    sql: Optional[str] = None
    correction_note: Optional[str] = None


class SyncSettingsUpdate(BaseModel):
    enabled: bool = False
    sync_dir: str = ""
    include_passwords: bool = False
    include_llm_keys: bool = False
    include_llm_profiles: bool = True
    auto_sync_on_start: bool = True
    auto_sync_on_exit: bool = True
    encryption_enabled: bool = True
    passphrase: Optional[str] = None


class SyncRunRequest(BaseModel):
    sync_dir: Optional[str] = None
    passphrase: Optional[str] = None
