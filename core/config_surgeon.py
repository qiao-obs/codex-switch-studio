"""Surgical top-level TOML editor with byte-for-byte tail immutability verification.

Guarantees:
1. Only the 4 routing keys in the top-level prelude (before the first `[section]` header)
   are ever added, updated, or removed:
     - model_provider
     - model
     - model_reasoning_effort
     - model_catalog_json
2. Every single byte from the first `[table]` header to EOF (including `[model_providers.custom]`,
   `[desktop]`, `[plugins.*]`, `[mcp_servers.*]`, `[projects.*]`) is verified via SHA-256
   to be 100% identical before and after any transformation.
3. The resulting TOML document MUST parse cleanly with Python's stdlib `tomllib`.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

ROUTING_KEYS: Tuple[str, ...] = (
    "model_provider",
    "model",
    "model_reasoning_effort",
    "model_catalog_json",
)

_TABLE_HEADER_RE = re.compile(r"^\s*\[")
_KEY_ASSIGN_RE = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)(.*)$")


class SurgicalIntegrityError(RuntimeError):
    """Raised whenever a safety invariant (tail immutability or TOML validity) fails."""


@dataclass(frozen=True)
class PreludeSplit:
    prelude_lines: List[str]
    tail_text: str
    tail_sha256: str
    tail_start_line: int  # 1-based line number of first [table], or len+1 if none
    newline: str


def detect_newline(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    return "\n"


def mask_secret(value: Optional[str]) -> str:
    """Return a safely masked representation of a secret string."""
    if not value:
        return ""
    s = str(value).strip()
    if len(s) <= 8:
        return "•" * len(s)
    return f"{s[:4]}••••••••{s[-4:]}"


def split_prelude_and_tail(text: str) -> PreludeSplit:
    """Split a TOML document into top-level prelude lines and immutable tail text."""
    newline = detect_newline(text)
    raw_lines = text.splitlines(keepends=True)
    tail_idx = len(raw_lines)
    for idx, line in enumerate(raw_lines):
        if _TABLE_HEADER_RE.match(line):
            tail_idx = idx
            break
    prelude_lines = raw_lines[:tail_idx]
    tail_text = "".join(raw_lines[tail_idx:])
    tail_sha256 = hashlib.sha256(tail_text.encode("utf-8")).hexdigest()
    return PreludeSplit(
        prelude_lines=prelude_lines,
        tail_text=tail_text,
        tail_sha256=tail_sha256,
        tail_start_line=tail_idx + 1,
        newline=newline,
    )


def format_toml_string(value: str) -> str:
    """Format a scalar string as a valid TOML basic string."""
    return json.dumps(value, ensure_ascii=False)


def parse_routing_keys(text: str) -> Dict[str, Optional[str]]:
    """Extract current routing key values using stdlib tomllib (authoritative)."""
    clean = text[1:] if text.startswith("\ufeff") else text
    parsed = tomllib.loads(clean) if clean.strip() else {}
    out: Dict[str, Optional[str]] = {}
    for key in ROUTING_KEYS:
        val = parsed.get(key)
        out[key] = str(val) if val is not None else None
    return out


def redact_toml_for_display(text: str) -> str:
    """Redact secret-like TOML key assignments for safe UI display."""
    out_lines: List[str] = []
    secret_key_re = re.compile(
        r"^(\s*[A-Za-z0-9_.-]*(?:api_key|token|secret|password|bearer)[A-Za-z0-9_.-]*\s*=\s*)(.+)$",
        re.IGNORECASE,
    )
    for line in text.splitlines():
        m = secret_key_re.match(line)
        if m:
            raw_val = m.group(2).strip().strip('"').strip("'")
            out_lines.append(f'{m.group(1)}"{mask_secret(raw_val)}"')
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def inspect_config_toml(text: str) -> Dict[str, Any]:
    """Produce a rich, read-only structured inspection of config.toml (secrets masked)."""
    clean = text[1:] if text.startswith("\ufeff") else text
    split = split_prelude_and_tail(clean)
    try:
        parsed = tomllib.loads(clean) if clean.strip() else {}
        toml_valid = True
        parse_error = None
    except tomllib.TOMLDecodeError as exc:
        parsed = {}
        toml_valid = False
        parse_error = str(exc)

    routing = {k: (str(parsed[k]) if parsed.get(k) is not None else None) for k in ROUTING_KEYS}

    providers_raw = parsed.get("model_providers", {}) or {}
    providers: List[Dict[str, Any]] = []
    for pid, pcfg in providers_raw.items():
        if not isinstance(pcfg, dict):
            continue
        token = pcfg.get("experimental_bearer_token") or pcfg.get("api_key") or ""
        providers.append(
            {
                "id": pid,
                "name": pcfg.get("name") or pid,
                "base_url": pcfg.get("base_url") or "",
                "wire_api": pcfg.get("wire_api") or "",
                "env_key": pcfg.get("env_key") or "",
                "has_token": bool(token),
                "masked_token": mask_secret(str(token)) if token else "",
                "is_active": routing.get("model_provider") == pid,
            }
        )

    plugins_raw = parsed.get("plugins", {}) or {}
    plugins: List[Dict[str, Any]] = []
    for key, pval in plugins_raw.items():
        name, source = (key.split("@", 1) + ["local"])[:2]
        enabled = bool(pval.get("enabled", True)) if isinstance(pval, dict) else bool(pval)
        plugins.append({"id": key, "name": name, "source": source, "enabled": enabled})
    plugins.sort(key=lambda x: (not x["enabled"], x["name"]))

    mcp_raw = parsed.get("mcp_servers", {}) or {}
    mcp_servers: List[Dict[str, Any]] = []
    for name, mcfg in mcp_raw.items():
        if not isinstance(mcfg, dict):
            continue
        if "url" in mcfg:
            transport = "http"
            target = str(mcfg.get("url", ""))
        else:
            transport = "stdio"
            target = str(mcfg.get("command", ""))
        mcp_servers.append(
            {
                "name": name,
                "transport": transport,
                "target": target,
                "args_count": len(mcfg.get("args", []) or []),
                "env_count": len(mcfg.get("env", {}) or {}),
                "startup_timeout_sec": mcfg.get("startup_timeout_sec"),
            }
        )

    projects_raw = parsed.get("projects", {}) or {}
    projects: List[Dict[str, Any]] = []
    for proj_path, pcfg in projects_raw.items():
        trust = pcfg.get("trust_level", "unknown") if isinstance(pcfg, dict) else str(pcfg)
        projects.append(
            {
                "path": proj_path,
                "trust_level": trust,
                "exists": os.path.exists(proj_path),
            }
        )

    desktop = parsed.get("desktop", {}) if isinstance(parsed.get("desktop"), dict) else {}
    windows_cfg = parsed.get("windows", {}) if isinstance(parsed.get("windows"), dict) else {}
    features = parsed.get("features", {}) if isinstance(parsed.get("features"), dict) else {}
    marketplaces = list((parsed.get("marketplaces", {}) or {}).keys())

    general = {
        "sandbox_mode": parsed.get("sandbox_mode"),
        "model_verbosity": parsed.get("model_verbosity"),
        "model_reasoning_summary": parsed.get("model_reasoning_summary"),
        "has_notify_hook": bool(parsed.get("notify")),
    }

    return {
        "toml_valid": toml_valid,
        "parse_error": parse_error,
        "routing": routing,
        "general": general,
        "providers": providers,
        "desktop": desktop,
        "windows": windows_cfg,
        "features": features,
        "marketplaces": marketplaces,
        "plugins": plugins,
        "mcp_servers": mcp_servers,
        "projects": projects,
        "stats": {
            "line_count": len(clean.splitlines()),
            "size_bytes": len(text.encode("utf-8")),
            "tail_start_line": split.tail_start_line,
            "tail_sha256": split.tail_sha256,
            "plugins_enabled": sum(1 for p in plugins if p["enabled"]),
            "plugins_total": len(plugins),
            "mcp_count": len(mcp_servers),
            "projects_total": len(projects),
            "projects_missing": sum(1 for p in projects if not p["exists"]),
        },
        "redacted_preview": redact_toml_for_display(clean),
    }


def apply_routing_keys(
    original_text: str,
    desired_keys: Dict[str, Optional[str]],
) -> Tuple[str, Dict[str, Any]]:
    """Return a new TOML text with ONLY the 4 top-level routing keys adjusted.

    - Keys mapped to a non-None non-empty string in `desired_keys` are placed cleanly
      at the top in canonical order (preventing duplicate keys even if Codex Desktop
      wrote `model = ...` dynamically in Official Mode).
    - Keys mapped to None (or omitted) are removed from the top-level prelude.
    - All other top-level lines (e.g. `sandbox_mode`, `notify`, `model_verbosity`, comments)
      and the entire `[section]` tail remain strictly untouched byte-for-byte.
    """
    has_bom = original_text.startswith("\ufeff")
    clean_text = original_text[1:] if has_bom else original_text

    # Verify original parses cleanly first
    try:
        if clean_text.strip():
            tomllib.loads(clean_text)
    except tomllib.TOMLDecodeError as exc:
        raise SurgicalIntegrityError(
            f"当前 config.toml 语法本身已存在异常，已拒绝修改: {exc}"
        ) from exc

    split = split_prelude_and_tail(clean_text)

    # Filter out existing routing keys in prelude only, preserving all other top-level lines
    kept_prelude_lines: List[str] = []
    for line in split.prelude_lines:
        stripped = line.lstrip()
        if stripped.startswith("#") or not stripped:
            kept_prelude_lines.append(line)
            continue
        m = _KEY_ASSIGN_RE.match(line)
        if m and m.group(2) in ROUTING_KEYS:
            continue
        kept_prelude_lines.append(line)

    # Trim extra leading blank lines left behind after stripping old top routing keys
    while kept_prelude_lines and kept_prelude_lines[0].strip() == "":
        kept_prelude_lines.pop(0)

    new_routing_lines: List[str] = []
    for key in ROUTING_KEYS:
        val = desired_keys.get(key)
        if val is not None and str(val).strip() != "":
            new_routing_lines.append(f"{key} = {format_toml_string(str(val))}{split.newline}")

    new_prelude = "".join(new_routing_lines + kept_prelude_lines)
    new_clean_text = new_prelude + split.tail_text

    # Invariant 1: Verify tail byte-for-byte SHA-256 immutability
    new_split = split_prelude_and_tail(new_clean_text)
    if new_split.tail_sha256 != split.tail_sha256:
        raise SurgicalIntegrityError(
            "安全门禁拦截：检测到 [section] 尾部区块校验值发生变化，已中止写入！"
        )

    # Invariant 2: Verify resulting TOML parses cleanly and matches desired routing keys
    try:
        parsed_new = tomllib.loads(new_clean_text) if new_clean_text.strip() else {}
    except tomllib.TOMLDecodeError as exc:
        raise SurgicalIntegrityError(
            f"安全门禁拦截：生成的新 config.toml 未通过 TOML 语法校验: {exc}"
        ) from exc

    for key in ROUTING_KEYS:
        expected = desired_keys.get(key)
        expected_norm = (
            str(expected) if expected is not None and str(expected).strip() != "" else None
        )
        actual = parsed_new.get(key)
        if actual != expected_norm:
            raise SurgicalIntegrityError(
                f"安全门禁拦截：字段 {key} 期望为 {expected_norm!r}，实际解析为 {actual!r}"
            )

    final_text = ("\ufeff" if has_bom else "") + new_clean_text
    diff_lines = list(
        difflib.unified_diff(
            redact_toml_for_display(clean_text).splitlines(),
            redact_toml_for_display(new_clean_text).splitlines(),
            fromfile="config.toml (当前)",
            tofile="config.toml (切换后)",
            lineterm="",
            n=3,
        )
    )

    meta = {
        "tail_start_line_before": split.tail_start_line,
        "tail_start_line_after": new_split.tail_start_line,
        "tail_sha256_before": split.tail_sha256,
        "tail_sha256_after": new_split.tail_sha256,
        "tail_immutable_verified": True,
        "toml_valid": True,
        "changed": final_text != original_text,
        "diff": diff_lines,
        "routing_before": parse_routing_keys(clean_text),
        "routing_after": parse_routing_keys(new_clean_text),
    }
    return final_text, meta
