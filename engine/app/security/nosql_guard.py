"""NoSQLGuard: strict read/write classification and authorization for MongoDB & Redis."""

import json
import shlex
from typing import Any, Dict, List

from app.security.sql_guard import ACCESS_RANK, SecurityViolationError

MONGO_READ_OPS = {"find", "findOne", "countDocuments", "aggregate"}
MONGO_WRITE_OPS = {"insertOne", "updateOne", "updateMany", "deleteOne", "deleteMany", "drop"}
MONGO_FORBIDDEN_PIPELINE_STAGES = {"$out", "$merge", "$where"}

REDIS_READ_CMDS = {
    "GET", "MGET", "STRLEN", "EXISTS", "TTL", "PTTL", "TYPE",
    "HGET", "HGETALL", "HKEYS", "HVALS", "HLEN",
    "LRANGE", "LLEN", "SMEMBERS", "SCARD", "SISMEMBER",
    "ZRANGE", "ZREVRANGE", "ZCARD", "ZSCORE", "SCAN", "INFO", "PING",
}
REDIS_WRITE_CMDS = {
    "SET", "MSET", "SETEX", "PSETEX", "DEL", "UNLINK", "EXPIRE", "PEXPIRE", "PERSIST",
    "INCR", "DECR", "INCRBY", "DECRBY", "HSET", "HDEL", "LPUSH", "RPUSH", "LPOP", "RPOP",
    "SADD", "SREM", "ZADD", "ZREM", "FLUSHDB", "FLUSHALL",
}


class NoSQLGuard:
    @staticmethod
    def validate_mongo(
        statement: str,
        table_permissions: Dict[str, str],
        caller_mode: str = "AI_READ",
    ) -> Dict[str, Any]:
        try:
            cmd = json.loads(statement)
        except Exception as e:
            raise SecurityViolationError(f"MongoDB 指令 JSON 解析失败: {e}", code="PARSE_ERROR") from e

        coll = str(cmd.get("collection", "")).strip()
        op = str(cmd.get("op", "find")).strip()
        if not coll:
            raise SecurityViolationError("缺少 collection 字段", code="INVALID_NOSQL")

        if op in MONGO_READ_OPS:
            if op == "aggregate":
                for stage in cmd.get("pipeline", []):
                    for key in stage.keys():
                        if key in MONGO_FORBIDDEN_PIPELINE_STAGES:
                            raise SecurityViolationError(
                                f"MongoDB 聚合管道禁止包含写/危险阶段 `{key}`",
                                code="WRITE_NOT_ALLOWED",
                            )
            if caller_mode != "HUMAN_READ":
                lvl = table_permissions.get(coll.lower(), "NONE")
                if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["READ_DATA"]:
                    raise SecurityViolationError(
                        f"越权拦截：集合 `{coll}` 当前授权级别为 `{lvl}`（需要 `READ_DATA`）",
                        code="TABLE_PERMISSION_DENIED",
                    )
            return {"category": "READ", "subtype": op, "target_objects": [coll], "command": cmd}

        if op in MONGO_WRITE_OPS:
            if caller_mode in ("AI_READ", "HUMAN_READ"):
                raise SecurityViolationError(
                    f"检测到 MongoDB 写操作 `{op}`，必须提交人工审核提案",
                    code="WRITE_REQUIRES_REVIEW",
                )
            lvl = table_permissions.get(coll.lower(), "NONE")
            if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["PROPOSE_WRITE"]:
                raise SecurityViolationError(
                    f"越权拦截：集合 `{coll}` 当前授权级别为 `{lvl}`（需要 `PROPOSE_WRITE`）",
                    code="TABLE_PERMISSION_DENIED",
                )
            return {"category": "NOSQL_WRITE", "subtype": op, "target_objects": [coll], "command": cmd}

        raise SecurityViolationError(f"不支持的 MongoDB 操作: `{op}`", code="UNSUPPORTED_OP")

    @staticmethod
    def validate_redis(
        statement: str,
        table_permissions: Dict[str, str],
        caller_mode: str = "AI_READ",
    ) -> Dict[str, Any]:
        parts = shlex.split((statement or "").strip())
        if not parts:
            raise SecurityViolationError("Redis 命令不能为空", code="EMPTY_CMD")
        cmd = parts[0].upper()
        key = parts[1] if len(parts) > 1 else "*"
        prefix = key.split(":", 1)[0] + ":*" if ":" in key else key

        def _check_perm(required: str) -> None:
            if caller_mode == "HUMAN_READ":
                return
            lvl = table_permissions.get(prefix.lower(), table_permissions.get(key.lower(), "NONE"))
            if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK[required]:
                raise SecurityViolationError(
                    f"越权拦截：Redis 前缀 `{prefix}` 当前授权级别为 `{lvl}`（需要 `{required}`）",
                    code="TABLE_PERMISSION_DENIED",
                )

        if cmd == "KEYS":
            raise SecurityViolationError("安全策略禁止执行阻塞式 `KEYS` 命令，请改用 `SCAN`", code="DANGEROUS_CMD")

        if cmd in REDIS_READ_CMDS:
            _check_perm("READ_DATA")
            return {"category": "READ", "subtype": cmd, "target_objects": [key], "prefix": prefix, "parts": parts}

        if cmd in REDIS_WRITE_CMDS:
            if caller_mode in ("AI_READ", "HUMAN_READ"):
                raise SecurityViolationError(
                    f"检测到 Redis 写命令 `{cmd}`，必须提交人工审核提案",
                    code="WRITE_REQUIRES_REVIEW",
                )
            if cmd in ("FLUSHDB", "FLUSHALL"):
                return {"category": "NOSQL_WRITE", "subtype": cmd, "target_objects": ["*"], "prefix": "*", "parts": parts}
            _check_perm("PROPOSE_WRITE")
            return {"category": "NOSQL_WRITE", "subtype": cmd, "target_objects": [key], "prefix": prefix, "parts": parts}

        raise SecurityViolationError(f"未在白名单中的 Redis 命令: `{cmd}`", code="UNSUPPORTED_OP")
