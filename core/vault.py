"""Vault, credential slot manager, local OAuth JWT inspector, and Time-Machine snapshots."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_surgeon import ROUTING_KEYS, mask_secret, parse_routing_keys, split_prelude_and_tail


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes via sibling temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, str(path))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, obj: Any) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text)


def _decode_jwt_payload_local(token: str) -> Dict[str, Any]:
    """Decode JWT payload locally (base64url only, zero network calls)."""
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {}
        payload_b64 = parts[1]
        padding = "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def inspect_auth_data(raw_bytes: Optional[bytes]) -> Dict[str, Any]:
    """Produce a safe, masked inspection of ~/.codex/auth.json content."""
    if raw_bytes is None:
        return {
            "exists": False,
            "kind": "empty",
            "label": "未登录（等待登录官方账号）",
            "keys": [],
            "sha256": None,
            "api_key_masked": None,
            "oauth": None,
            "parse_error": None,
        }

    digest = sha256_bytes(raw_bytes)
    try:
        data = json.loads(raw_bytes.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("auth.json 根节点不是 JSON 对象")
    except Exception as exc:
        return {
            "exists": True,
            "kind": "invalid",
            "label": "auth.json 格式异常",
            "keys": [],
            "sha256": digest,
            "api_key_masked": None,
            "oauth": None,
            "parse_error": str(exc),
        }

    keys = sorted(list(data.keys()))
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else None
    api_key = data.get("OPENAI_API_KEY")

    oauth_info: Optional[Dict[str, Any]] = None
    if tokens and (tokens.get("access_token") or tokens.get("id_token") or tokens.get("refresh_token")):
        id_claims = _decode_jwt_payload_local(str(tokens.get("id_token") or ""))
        acc_claims = _decode_jwt_payload_local(str(tokens.get("access_token") or ""))
        auth_ns_id = id_claims.get("https://api.openai.com/auth") or {}
        auth_ns_acc = acc_claims.get("https://api.openai.com/auth") or {}
        profile_ns = id_claims.get("https://api.openai.com/profile") or {}

        email = (
            id_claims.get("email")
            or profile_ns.get("email")
            or acc_claims.get("email")
            or None
        )
        name = id_claims.get("name") or profile_ns.get("name") or None
        plan_type = (
            auth_ns_id.get("chatgpt_plan_type")
            or auth_ns_acc.get("chatgpt_plan_type")
            or None
        )
        account_id = (
            tokens.get("account_id")
            or auth_ns_id.get("chatgpt_account_id")
            or auth_ns_acc.get("chatgpt_account_id")
            or None
        )
        exp_ts = acc_claims.get("exp") or id_claims.get("exp")
        exp_iso = None
        remaining_sec = None
        is_expired = None
        if isinstance(exp_ts, (int, float)):
            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            remaining_sec = int(exp_ts - now_ts)
            is_expired = remaining_sec <= 0
            exp_iso = (
                dt.datetime.fromtimestamp(exp_ts, tz=dt.timezone.utc)
                .astimezone()
                .isoformat(timespec="seconds")
            )

        oauth_info = {
            "email": email,
            "name": name,
            "plan_type": plan_type,
            "account_id_masked": mask_secret(str(account_id)) if account_id else None,
            "has_access_token": bool(tokens.get("access_token")),
            "has_refresh_token": bool(tokens.get("refresh_token")),
            "has_id_token": bool(tokens.get("id_token")),
            "last_refresh": data.get("last_refresh"),
            "expires_at": exp_iso,
            "remaining_sec": remaining_sec,
            "is_expired": is_expired,
            "auth_mode": data.get("auth_mode") or "chatgpt",
        }

    if oauth_info:
        kind = "official_oauth"
        label = f"官方 ChatGPT 账号 ({oauth_info['email']})" if oauth_info.get("email") else "官方 ChatGPT OAuth 登录态"
    elif api_key:
        kind = "api_key"
        label = "API Key / 中转站凭证"
    else:
        kind = "empty"
        label = "空凭证文件"

    return {
        "exists": True,
        "kind": kind,
        "label": label,
        "keys": keys,
        "sha256": digest,
        "api_key_masked": mask_secret(str(api_key)) if api_key else None,
        "oauth": oauth_info,
        "parse_error": None,
    }


def sanitize_slot_id(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff-]+", "-", name.strip()).strip("-")
    return slug[:48] or f"slot-{dt.datetime.now().strftime('%H%M%S')}"


class VaultManager:
    """Manages isolated credential slots, golden baseline, and rolling Time-Machine snapshots."""

    MAX_UNPINNED_SNAPSHOTS = 60

    def __init__(self, vault_dir: Path) -> None:
        self.vault_dir = vault_dir
        self.slots_dir = vault_dir / "slots"
        self.relay_slots_dir = self.slots_dir / "relay"
        self.official_slots_dir = self.slots_dir / "official"
        self.snapshots_dir = vault_dir / "snapshots"
        self.state_file = vault_dir / "state.json"

        for d in (self.relay_slots_dir, self.official_slots_dir, self.snapshots_dir):
            d.mkdir(parents=True, exist_ok=True)

    def load_state(self) -> Dict[str, Any]:
        if self.state_file.exists():
            try:
                return json.loads(self.state_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "initialized_at": None,
            "baseline_snapshot_id": None,
            "active_relay_slot": "default-relay",
            "active_official_slot": "default-official",
            "audit_log": [],
        }

    def save_state(self, state: Dict[str, Any]) -> None:
        # Keep audit log bounded cleanly
        if len(state.get("audit_log", [])) > 120:
            state["audit_log"] = state["audit_log"][-120:]
        atomic_write_json(self.state_file, state)

    def append_audit(self, action: str, detail: Dict[str, Any]) -> None:
        state = self.load_state()
        entry = {
            "time": utc_now_iso(),
            "action": action,
            **detail,
        }
        state.setdefault("audit_log", []).append(entry)
        self.save_state(state)

    def slot_dir(self, mode: str, slot_id: str) -> Path:
        if mode not in ("relay", "official"):
            raise ValueError(f"Unsupported mode: {mode}")
        return (self.relay_slots_dir if mode == "relay" else self.official_slots_dir) / slot_id

    def save_slot(
        self,
        mode: str,
        slot_id: str,
        label: str,
        routing: Dict[str, Optional[str]],
        auth_bytes: Optional[bytes],
        note: str = "",
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        sdir = self.slot_dir(mode, slot_id)
        sdir.mkdir(parents=True, exist_ok=True)

        auth_path = sdir / "auth.json"
        if auth_bytes is not None:
            atomic_write_bytes(auth_path, auth_bytes)
        elif auth_path.exists():
            auth_path.unlink()

        clean_routing = {k: routing.get(k) for k in ROUTING_KEYS}
        atomic_write_json(sdir / "routing.json", clean_routing)

        auth_info = inspect_auth_data(auth_bytes)
        meta_path = sdir / "meta.json"
        prev_created = None
        if meta_path.exists():
            try:
                prev_created = json.loads(meta_path.read_text(encoding="utf-8")).get("created_at")
            except Exception:
                pass

        meta = {
            "id": slot_id,
            "mode": mode,
            "label": label,
            "note": note,
            "created_at": prev_created or utc_now_iso(),
            "updated_at": utc_now_iso(),
            "routing": clean_routing,
            "has_auth": auth_bytes is not None,
            "auth_kind": auth_info["kind"],
            "auth_label": auth_info["label"],
            "auth_sha256": auth_info["sha256"],
            "oauth_summary": auth_info.get("oauth"),
            **(extra_meta or {}),
        }
        atomic_write_json(meta_path, meta)
        return meta

    def get_slot(self, mode: str, slot_id: str) -> Optional[Dict[str, Any]]:
        sdir = self.slot_dir(mode, slot_id)
        meta_path = sdir / "meta.json"
        if not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        routing_path = sdir / "routing.json"
        routing = (
            json.loads(routing_path.read_text(encoding="utf-8"))
            if routing_path.exists()
            else meta.get("routing", {})
        )
        auth_path = sdir / "auth.json"
        auth_bytes = auth_path.read_bytes() if auth_path.exists() else None
        meta["routing"] = routing
        meta["auth_bytes"] = auth_bytes
        meta["auth_info"] = inspect_auth_data(auth_bytes)
        return meta

    def list_slots(self, mode: str) -> List[Dict[str, Any]]:
        base = self.relay_slots_dir if mode == "relay" else self.official_slots_dir
        results: List[Dict[str, Any]] = []
        if not base.exists():
            return results
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            slot = self.get_slot(mode, child.name)
            if slot:
                # Never expose raw auth_bytes in list payload
                public = {k: v for k, v in slot.items() if k != "auth_bytes"}
                results.append(public)
        return results

    def delete_slot(self, mode: str, slot_id: str) -> bool:
        if slot_id in ("default-relay", "default-official"):
            raise ValueError("默认核心槽位受保护，不可删除")
        sdir = self.slot_dir(mode, slot_id)
        if not sdir.exists():
            return False
        shutil.rmtree(sdir)
        return True

    def create_snapshot(
        self,
        config_path: Path,
        auth_path: Path,
        tag: str,
        note: str = "",
        pinned: bool = False,
        mode_hint: str = "unknown",
    ) -> Dict[str, Any]:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
        safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "-", tag.strip())[:32] or "snap"
        snap_id = f"{ts}_{safe_tag}"
        snap_dir = self.snapshots_dir / snap_id
        snap_dir.mkdir(parents=True, exist_ok=True)

        config_bytes = config_path.read_bytes() if config_path.exists() else b""
        config_text = config_bytes.decode("utf-8", errors="replace")
        atomic_write_bytes(snap_dir / "config.toml", config_bytes)

        auth_bytes = auth_path.read_bytes() if auth_path.exists() else None
        if auth_bytes is not None:
            atomic_write_bytes(snap_dir / "auth.json", auth_bytes)

        split = split_prelude_and_tail(config_text[1:] if config_text.startswith("\ufeff") else config_text)
        try:
            routing = parse_routing_keys(config_text)
        except Exception:
            routing = {}

        auth_info = inspect_auth_data(auth_bytes)
        manifest = {
            "id": snap_id,
            "created_at": utc_now_iso(),
            "tag": safe_tag,
            "note": note,
            "pinned": pinned,
            "mode_at_capture": mode_hint,
            "routing": routing,
            "has_auth": auth_bytes is not None,
            "auth_kind": auth_info["kind"],
            "auth_label": auth_info["label"],
            "config_sha256": sha256_bytes(config_bytes),
            "tail_sha256": split.tail_sha256,
            "auth_sha256": auth_info["sha256"],
            "config_size_bytes": len(config_bytes),
        }
        atomic_write_json(snap_dir / "manifest.json", manifest)
        self._prune_old_snapshots()
        return manifest

    def _prune_old_snapshots(self) -> None:
        snaps = self.list_snapshots()
        unpinned = [s for s in snaps if not s.get("pinned")]
        if len(unpinned) <= self.MAX_UNPINNED_SNAPSHOTS:
            return
        # snaps are newest-first; prune oldest unpinned
        for victim in unpinned[self.MAX_UNPINNED_SNAPSHOTS :]:
            vdir = self.snapshots_dir / victim["id"]
            if vdir.exists():
                shutil.rmtree(vdir, ignore_errors=True)

    def list_snapshots(self) -> List[Dict[str, Any]]:
        snaps: List[Dict[str, Any]] = []
        if not self.snapshots_dir.exists():
            return snaps
        for child in sorted(self.snapshots_dir.iterdir(), reverse=True):
            manifest_path = child / "manifest.json"
            if child.is_dir() and manifest_path.exists():
                try:
                    snaps.append(json.loads(manifest_path.read_text(encoding="utf-8")))
                except Exception:
                    continue
        return snaps

    def get_snapshot(self, snap_id: str) -> Optional[Dict[str, Any]]:
        snap_dir = self.snapshots_dir / snap_id
        manifest_path = snap_dir / "manifest.json"
        if not manifest_path.exists():
            return None
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        cfg_path = snap_dir / "config.toml"
        auth_path = snap_dir / "auth.json"
        manifest["config_bytes"] = cfg_path.read_bytes() if cfg_path.exists() else b""
        manifest["auth_bytes"] = auth_path.read_bytes() if auth_path.exists() else None
        return manifest

    def toggle_pin_snapshot(self, snap_id: str, pinned: bool) -> Dict[str, Any]:
        snap_dir = self.snapshots_dir / snap_id
        manifest_path = snap_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"快照不存在: {snap_id}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("tag") == "golden-baseline" and not pinned:
            raise ValueError("初始黄金基线快照受永久保护，不可取消置顶")
        manifest["pinned"] = bool(pinned)
        atomic_write_json(manifest_path, manifest)
        return manifest

    def ensure_initialized(self, config_path: Path, auth_path: Path) -> Dict[str, Any]:
        """On first launch, capture a read-only Golden Baseline and seed default slots without touching live files."""
        state = self.load_state()
        if not config_path.exists():
            return state

        config_text = config_path.read_text(encoding="utf-8", errors="replace")
        try:
            routing = parse_routing_keys(config_text)
        except Exception:
            routing = {}
        auth_bytes = auth_path.read_bytes() if auth_path.exists() else None
        is_relay = bool(routing.get("model_provider") and routing.get("model_provider") != "openai")
        mode_now = "relay" if is_relay else "official"

        # Capture indestructible Golden Baseline once
        if not state.get("baseline_snapshot_id") or not (
            self.snapshots_dir / str(state.get("baseline_snapshot_id"))
        ).exists():
            snap = self.create_snapshot(
                config_path=config_path,
                auth_path=auth_path,
                tag="golden-baseline",
                note="首次启动只读捕获的原始黄金基线（永久保护，随时可一键还原）",
                pinned=True,
                mode_hint=mode_now,
            )
            state["baseline_snapshot_id"] = snap["id"]
            state["initialized_at"] = utc_now_iso()
            self.save_state(state)

        # Seed default-relay slot if currently in relay mode and slot doesn't exist yet
        if is_relay and self.get_slot("relay", "default-relay") is None:
            provider_name = routing.get("model_provider") or "custom"
            self.save_slot(
                mode="relay",
                slot_id="default-relay",
                label="我的手配中转站",
                routing=routing,
                auth_bytes=auth_bytes,
                note=f"首次自动从当前生效配置提取（provider={provider_name}）",
            )

        # Seed default-official slot skeleton if missing
        if self.get_slot("official", "default-official") is None:
            if not is_relay:
                self.save_slot(
                    mode="official",
                    slot_id="default-official",
                    label="我的官方 ChatGPT 账号",
                    routing={
                        "model_provider": None,
                        "model": routing.get("model"),
                        "model_reasoning_effort": routing.get("model_reasoning_effort"),
                        "model_catalog_json": None,
                    },
                    auth_bytes=auth_bytes,
                    note="从当前生效的官方配置提取",
                )
            else:
                self.save_slot(
                    mode="official",
                    slot_id="default-official",
                    label="我的官方 ChatGPT 账号",
                    routing={
                        "model_provider": None,
                        "model": None,
                        "model_reasoning_effort": None,
                        "model_catalog_json": None,
                    },
                    auth_bytes=None,
                    note="首次切入后在 Codex 桌面端登录即可自动保存官方 OAuth 登录态",
                )

        return self.load_state()
