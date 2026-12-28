"""Local dynamic column masking & sensitive field auto-detection."""

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple


def mask_value(value: Any, mask_type: str = "PARTIAL") -> Any:
    if value is None:
        return None
    text = str(value)
    if not text:
        return text
    mt = (mask_type or "PARTIAL").upper()

    if mt == "PHONE":
        digits = re.sub(r"\D", "", text)
        if len(digits) >= 7:
            return f"{digits[:3]}****{digits[-4:]}"
        return "***"

    if mt == "ID_CARD":
        if len(text) >= 10:
            return f"{text[:4]}**********{text[-4:]}"
        return "****"

    if mt == "EMAIL":
        if "@" in text:
            local, domain = text.split("@", 1)
            prefix = local[:2] if len(local) >= 2 else local[:1]
            return f"{prefix}***@{domain}"
        return "***@***"

    if mt == "NAME":
        if len(text) <= 1:
            return "*"
        if len(text) == 2:
            return text[0] + "*"
        return text[0] + "*" * (len(text) - 2) + text[-1]

    if mt == "AMOUNT":
        try:
            num = float(text)
            if num < 100:
                return "<100"
            if num < 500:
                return "100~500"
            if num < 2000:
                return "500~2000"
            return ">=2000"
        except ValueError:
            return "***"

    if mt == "HASH":
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
        return f"<REDACTED:{digest}>"

    # Default PARTIAL
    if len(text) <= 2:
        return "**"
    return f"{text[0]}***{text[-1]}"


SENSITIVE_PATTERNS: List[Tuple[str, str, str, str]] = [
    (r"(password|passwd|pwd|secret|token|api_key|private_key|salt|access_key)", "BLOCK", "HASH", "高敏凭据字段，禁止进入 AI 上下文"),
    (r"(phone|mobile|tel|contact_phone)", "MASK", "PHONE", "识别为手机号字段"),
    (r"(id_card|id_no|identity|ssn|passport)", "MASK", "ID_CARD", "识别为身份证/证件号字段"),
    (r"(email|mail)", "MASK", "EMAIL", "识别为邮箱字段"),
    (r"(real_name|full_name|true_name|customer_name)", "MASK", "NAME", "识别为真实姓名字段"),
]


def auto_detect_sensitive_columns(columns: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    recommendations: List[Dict[str, str]] = []
    for col in columns:
        cname = col["name"]
        low = cname.lower()
        matched = False
        for pattern, policy, mask_type, reason in SENSITIVE_PATTERNS:
            if re.search(pattern, low):
                recommendations.append(
                    {
                        "column_name": cname,
                        "policy": policy,
                        "mask_type": mask_type,
                        "reason": reason,
                    }
                )
                matched = True
                break
        if not matched:
            recommendations.append(
                {
                    "column_name": cname,
                    "policy": "PLAIN",
                    "mask_type": "PARTIAL",
                    "reason": "",
                }
            )
    return recommendations


def apply_policies_to_rows(
    columns: List[str],
    rows: List[Dict[str, Any]],
    table_column_policies: Dict[str, Dict[str, str]],
    mode: str = "AI_VIEW",
) -> Tuple[List[str], List[Dict[str, Any]], List[str]]:
    """Apply BLOCK/MASK column policies in-place on a copy. Returns (columns, rows, masked_notes)."""
    if mode != "AI_VIEW" or not table_column_policies:
        return columns, rows, []

    notes: List[str] = []
    col_action: Dict[str, Dict[str, str]] = {}
    for col in columns:
        p = table_column_policies.get(col.lower())
        if p and p.get("policy") in ("MASK", "BLOCK"):
            col_action[col] = p
            notes.append(f"{col}:{p['policy']}({p.get('mask_type', 'PARTIAL')})")

    if not col_action:
        return columns, rows, []

    out_cols = [c for c in columns if col_action.get(c, {}).get("policy") != "BLOCK"]
    out_rows: List[Dict[str, Any]] = []
    for row in rows:
        new_row: Dict[str, Any] = {}
        for c in out_cols:
            val = row.get(c)
            action = col_action.get(c)
            if action and action["policy"] == "MASK":
                new_row[c] = mask_value(val, action.get("mask_type", "PARTIAL"))
            else:
                new_row[c] = val
        out_rows.append(new_row)

    return out_cols, out_rows, notes
