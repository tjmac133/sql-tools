"""Encrypted snapshot sync manager for local cloud-drive folders (Baidu Netdisk, iCloud, OneDrive, etc.)."""

import base64
import json
import os
import platform
from pathlib import Path
from typing import Any, Dict, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.knowledge.sag2_engine import SAG2Engine
from app.store.system_db import SystemDB, utc_now_iso

SNAPSHOT_FILENAME = "sql-tools-sync.json"
KDF_ITERATIONS = 200_000


def _derive_key(passphrase: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def _encrypt_payload(payload: Dict[str, Any], passphrase: str) -> Dict[str, Any]:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt, KDF_ITERATIONS)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, b"sql-tools-sync-v1")
    return {
        "format": "sql-tools-sync",
        "schema_version": 1,
        "encrypted": True,
        "kdf": "pbkdf2-sha256",
        "iterations": KDF_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "exported_at": utc_now_iso(),
        "device": f"{platform.system()}-{platform.machine()}",
    }


def _decrypt_envelope(envelope: Dict[str, Any], passphrase: str) -> Dict[str, Any]:
    if envelope.get("format") != "sql-tools-sync":
        raise ValueError("同步文件格式不正确（非 sql-tools 同步快照）")
    if not envelope.get("encrypted"):
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("同步快照缺少有效数据内容")
        return payload
    if not passphrase:
        raise ValueError("该同步快照已加密，请先填写正确的同步口令")
    try:
        salt = base64.b64decode(envelope["salt"])
        nonce = base64.b64decode(envelope["nonce"])
        ciphertext = base64.b64decode(envelope["ciphertext"])
        iterations = int(envelope.get("iterations") or KDF_ITERATIONS)
        key = _derive_key(passphrase, salt, iterations)
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, b"sql-tools-sync-v1")
        return json.loads(plaintext.decode("utf-8"))
    except InvalidTag as exc:
        raise ValueError("解密失败：同步口令不正确或快照文件已被篡改") from exc
    except Exception as exc:
        raise ValueError(f"解析加密快照失败：{exc}") from exc


class SyncManager:
    """Manages atomic push/pull/merge of encrypted snapshots into a user-chosen sync folder."""

    def __init__(self, system_db: SystemDB, sag2_engine: SAG2Engine) -> None:
        self.system_db = system_db
        self.sag2_engine = sag2_engine

    def _resolve_params(
        self, sync_dir_override: Optional[str] = None, passphrase_override: Optional[str] = None
    ) -> Dict[str, Any]:
        cfg = self.system_db.get_sync_settings(include_passphrase=True)
        sync_dir = (sync_dir_override if sync_dir_override is not None else cfg["sync_dir"]).strip()
        passphrase = passphrase_override if passphrase_override is not None else cfg.get("passphrase", "")
        if not sync_dir:
            raise ValueError("请先设置同步目录（例如百度网盘同步空间中的文件夹）")
        return {
            **cfg,
            "sync_dir": sync_dir,
            "passphrase": passphrase,
        }

    def push(
        self, sync_dir_override: Optional[str] = None, passphrase_override: Optional[str] = None
    ) -> Dict[str, Any]:
        cfg = self._resolve_params(sync_dir_override, passphrase_override)
        target_dir = Path(cfg["sync_dir"]).expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = target_dir / SNAPSHOT_FILENAME

        payload = self.system_db.export_sync_payload(
            include_passwords=cfg["include_passwords"],
            include_llm_profiles=cfg["include_llm_profiles"],
            include_llm_keys=cfg["include_llm_keys"],
        )

        if cfg["encryption_enabled"]:
            if not cfg["passphrase"]:
                raise ValueError("已开启端到端加密，请先设置同步口令（或关闭加密选项）")
            envelope = _encrypt_payload(payload, cfg["passphrase"])
        else:
            envelope = {
                "format": "sql-tools-sync",
                "schema_version": 1,
                "encrypted": False,
                "exported_at": utc_now_iso(),
                "device": f"{platform.system()}-{platform.machine()}",
                "payload": payload,
            }

        # Atomic write to avoid partial/corrupted files during cloud-drive sync
        tmp_path = target_dir / f".{SNAPSHOT_FILENAME}.tmp"
        tmp_path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, snapshot_path)

        msg = (
            f"已推送快照（{len(payload['connections'])} 个连接，"
            f"{len(payload['knowledge_docs'])} 篇知识文档，"
            f"{'已加密' if cfg['encryption_enabled'] else '明文'}）"
        )
        self.system_db.record_sync_result("ok", msg)
        return {
            "ok": True,
            "action": "push",
            "file_path": str(snapshot_path),
            "encrypted": bool(cfg["encryption_enabled"]),
            "counts": {
                "connections": len(payload["connections"]),
                "knowledge_docs": len(payload["knowledge_docs"]),
                "virtual_relations": len(payload["virtual_relations"]),
                "llm_profiles": len(payload["llm_profiles"]),
            },
            "message": msg,
        }

    def pull(
        self, sync_dir_override: Optional[str] = None, passphrase_override: Optional[str] = None
    ) -> Dict[str, Any]:
        cfg = self._resolve_params(sync_dir_override, passphrase_override)
        target_dir = Path(cfg["sync_dir"]).expanduser().resolve()
        snapshot_path = target_dir / SNAPSHOT_FILENAME

        if not snapshot_path.exists():
            msg = "同步目录中暂无快照文件（首次使用请先点击「立即同步」或「推送到目录」）"
            return {
                "ok": True,
                "action": "pull",
                "found": False,
                "file_path": str(snapshot_path),
                "message": msg,
                "stats": {},
            }

        raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
        payload = _decrypt_envelope(raw, cfg["passphrase"])
        stats = self.system_db.merge_sync_payload(payload)

        # Rebuild local SAG2 FTS5 index offline for affected connections
        reindexed = 0
        for cid in stats.get("affected_connection_ids", []):
            res = self.sag2_engine.reindex_offline_knowledge(cid)
            if res.get("indexed_docs", 0) > 0 or res.get("indexed_edges", 0) > 0:
                reindexed += 1

        msg = (
            f"已拉取并合并（连接 {stats['connections_merged']}，知识文档 {stats['docs_merged']}，"
            f"权限 {stats['permissions_merged']}，重建索引 {reindexed} 个库）"
        )
        self.system_db.record_sync_result("ok", msg)
        return {
            "ok": True,
            "action": "pull",
            "found": True,
            "file_path": str(snapshot_path),
            "exported_at": raw.get("exported_at", ""),
            "device": raw.get("device", ""),
            "stats": stats,
            "reindexed_connections": reindexed,
            "message": msg,
        }

    def sync_now(
        self, sync_dir_override: Optional[str] = None, passphrase_override: Optional[str] = None
    ) -> Dict[str, Any]:
        """Two-way safe sync: pull & merge remote snapshot first (if exists), then push merged state."""
        pull_res = self.pull(sync_dir_override, passphrase_override)
        push_res = self.push(sync_dir_override, passphrase_override)
        msg = f"双向同步完成：{push_res['message']}"
        self.system_db.record_sync_result("ok", msg)
        return {
            "ok": True,
            "action": "sync",
            "pull": pull_res,
            "push": push_res,
            "message": msg,
        }
