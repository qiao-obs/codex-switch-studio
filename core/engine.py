"""High-level orchestration engine for Codex Switch Studio."""

from __future__ import annotations

import difflib
import json
import os
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config_surgeon import (
    ROUTING_KEYS,
    SurgicalIntegrityError,
    apply_routing_keys,
    inspect_config_toml,
    parse_routing_keys,
    redact_toml_for_display,
)
from .diagnostics import (
    inspect_codex_storage,
    inspect_model_catalog,
    inspect_session_buckets,
    run_network_health_probe,
)
from .processes import ProcessManager
from .vault import (
    VaultManager,
    atomic_write_bytes,
    atomic_write_text,
    inspect_auth_data,
    sanitize_slot_id,
    utc_now_iso,
)


class CodexSwitchEngine:
    """Transactional, zero-corruption orchestrator for switching Codex between Relay and Official accounts."""

    def __init__(
        self,
        codex_dir: Optional[Path] = None,
        vault_dir: Optional[Path] = None,
        dry_mock_processes: bool = False,
    ) -> None:
        self.codex_dir = codex_dir or (Path.home() / ".codex")
        self.config_path = self.codex_dir / "config.toml"
        self.auth_path = self.codex_dir / "auth.json"
        self.studio_dir = Path(__file__).resolve().parent.parent
        self.vault_dir = vault_dir or (self.studio_dir / "vault")

        self.vault = VaultManager(self.vault_dir)
        self.procs = ProcessManager(dry_mock=dry_mock_processes)

        # Read-only Golden Baseline initialization on startup (never modifies ~/.codex!)
        self.vault.ensure_initialized(self.config_path, self.auth_path)

    def _read_live_config_text(self) -> str:
        if not self.config_path.exists():
            return ""
        return self.config_path.read_text(encoding="utf-8")

    def _read_live_auth_bytes(self) -> Optional[bytes]:
        return self.auth_path.read_bytes() if self.auth_path.exists() else None

    def detect_live_mode(self, config_text: Optional[str] = None) -> Dict[str, Any]:
        """Determine whether live config.toml is currently in Relay or Official mode."""
        text = config_text if config_text is not None else self._read_live_config_text()
        routing = parse_routing_keys(text)
        provider = routing.get("model_provider")
        is_relay = bool(provider and provider != "openai")

        auth_bytes = self._read_live_auth_bytes()
        auth_info = inspect_auth_data(auth_bytes)

        clean = text[1:] if text.startswith("\ufeff") else text
        parsed = tomllib.loads(clean) if clean.strip() else {}
        provider_cfg = (parsed.get("model_providers") or {}).get(provider or "", {})
        if not isinstance(provider_cfg, dict):
            provider_cfg = {}

        if is_relay:
            mode = "relay"
            title = f"中转站模式 · {provider_cfg.get('name') or provider}"
            subtitle = provider_cfg.get("base_url") or f"provider={provider}"
        else:
            mode = "official"
            if auth_info["kind"] == "official_oauth":
                email = (auth_info.get("oauth") or {}).get("email")
                plan = (auth_info.get("oauth") or {}).get("plan_type")
                plan_badge = f" · {str(plan).upper()}" if plan else ""
                title = f"官方 ChatGPT 账号模式{plan_badge}"
                subtitle = email or "已登录官方 OAuth 账号"
            elif auth_info["kind"] == "empty":
                title = "官方账号模式（待登录）"
                subtitle = "已清空旧中转凭证，打开 Codex 桌面端即可登录你自己的 ChatGPT 账号"
            else:
                title = "官方模式（检测到 API Key 凭证）"
                subtitle = "当前无自定义中转站路由，但 auth.json 仍含 OPENAI_API_KEY"

        return {
            "mode": mode,
            "title": title,
            "subtitle": subtitle,
            "routing": routing,
            "provider_name": provider_cfg.get("name") if is_relay else "OpenAI Official",
            "base_url": provider_cfg.get("base_url") if is_relay else "https://api.openai.com/v1",
            "auth": auth_info,
        }

    def get_overview(self) -> Dict[str, Any]:
        """Return full fast overview payload for the desktop console."""
        config_text = self._read_live_config_text()
        live = self.detect_live_mode(config_text)
        inspection = inspect_config_toml(config_text)
        state = self.vault.load_state()
        processes = self.procs.list_codex_processes()
        sessions = inspect_session_buckets(self.codex_dir)

        # Look up model catalog (from live routing or saved default-relay slot so inspector always shows it)
        catalog_rel = inspection["routing"].get("model_catalog_json")
        if not catalog_rel:
            relay_slot = self.vault.get_slot("relay", state.get("active_relay_slot") or "default-relay")
            if relay_slot:
                catalog_rel = (relay_slot.get("routing") or {}).get("model_catalog_json")
        catalog = inspect_model_catalog(self.codex_dir, catalog_rel)

        return {
            "generated_at": utc_now_iso(),
            "paths": {
                "codex_dir": str(self.codex_dir),
                "config_toml": str(self.config_path),
                "auth_json": str(self.auth_path),
                "studio_dir": str(self.studio_dir),
                "vault_dir": str(self.vault_dir),
            },
            "live": live,
            "config": inspection,
            "catalog": catalog,
            "processes": {
                "running": len(processes) > 0,
                "count": len(processes),
                "total_memory_mb": round(sum(p["memory_mb"] for p in processes), 1),
                "items": processes,
            },
            "slots": {
                "active_relay_slot": state.get("active_relay_slot", "default-relay"),
                "active_official_slot": state.get("active_official_slot", "default-official"),
                "relay": self.vault.list_slots("relay"),
                "official": self.vault.list_slots("official"),
            },
            "snapshots": self.vault.list_snapshots(),
            "baseline_snapshot_id": state.get("baseline_snapshot_id"),
            "audit_log": list(reversed(state.get("audit_log", [])[-25:])),
            "sessions": sessions,
        }

    def run_network_probe_only(self) -> Dict[str, Any]:
        """Run only parallel network latency probe without disk walk."""
        config_text = self._read_live_config_text()
        clean = config_text[1:] if config_text.startswith("\ufeff") else config_text
        parsed = tomllib.loads(clean) if clean.strip() else {}
        providers = parsed.get("model_providers") or {}
        active_pid = parsed.get("model_provider")
        relay_cfg = providers.get(active_pid) if active_pid in providers else next(iter(providers.values()), {})
        if not isinstance(relay_cfg, dict):
            relay_cfg = {}
        return run_network_health_probe(
            relay_base_url=relay_cfg.get("base_url"),
            relay_token=relay_cfg.get("experimental_bearer_token") or relay_cfg.get("api_key"),
        )

    def get_diagnostics(self, include_network: bool = True) -> Dict[str, Any]:
        """Return extended environment, storage, sessions, and optional live network probe."""
        out: Dict[str, Any] = {
            "appx": self.procs.resolve_appx_info(),
            "storage": inspect_codex_storage(self.codex_dir),
            "sessions": inspect_session_buckets(self.codex_dir),
            "config_locked": not self.procs._is_file_unlocked(self.config_path),
            "auth_locked": not self.procs._is_file_unlocked(self.auth_path),
        }
        if include_network:
            out["network"] = self.run_network_probe_only()
        return out

    def reveal_secret(self, target: str, provider_id: Optional[str] = None) -> Dict[str, Any]:
        """Explicit user-requested secret reveal for local authenticated UI only."""
        if target == "auth_api_key":
            raw = self._read_live_auth_bytes()
            if not raw:
                return {"value": ""}
            data = json.loads(raw.decode("utf-8-sig"))
            return {"value": str(data.get("OPENAI_API_KEY") or "")}
        if target == "provider_token":
            text = self._read_live_config_text()
            clean = text[1:] if text.startswith("\ufeff") else text
            parsed = tomllib.loads(clean)
            pcfg = (parsed.get("model_providers") or {}).get(provider_id or "custom", {})
            val = pcfg.get("experimental_bearer_token") or pcfg.get("api_key") or ""
            return {"value": str(val)}
        raise ValueError(f"Unsupported secret target: {target}")

    def _resolve_target_slot_and_routing(
        self,
        target_mode: str,
        slot_id: Optional[str] = None,
        clear_official_auth: bool = False,
    ) -> Tuple[str, Optional[Dict[str, Any]], Dict[str, Optional[str]], Optional[bytes], str]:
        """Resolve desired routing keys and target auth.json bytes for a switch."""
        if target_mode not in ("relay", "official"):
            raise ValueError("target_mode 必须是 'relay' 或 'official'")

        state = self.vault.load_state()
        if target_mode == "relay":
            resolved_slot_id = slot_id or state.get("active_relay_slot") or "default-relay"
            slot = self.vault.get_slot("relay", resolved_slot_id)
            if slot is None:
                raise FileNotFoundError(
                    f"未找到中转站槽位 '{resolved_slot_id}'，无法恢复中转站配置。"
                )
            desired_routing = {k: (slot.get("routing") or {}).get(k) for k in ROUTING_KEYS}
            target_auth_bytes = slot.get("auth_bytes")
            auth_action = (
                f"恢复中转站凭证槽位 [{slot.get('label', resolved_slot_id)}] 的 auth.json"
                if target_auth_bytes is not None
                else "中转站槽位不含独立 auth.json（将保留/清理旧官方登录态）"
            )
            return resolved_slot_id, slot, desired_routing, target_auth_bytes, auth_action

        # target_mode == "official"
        resolved_slot_id = slot_id or state.get("active_official_slot") or "default-official"
        slot = self.vault.get_slot("official", resolved_slot_id)
        saved_routing = (slot.get("routing") or {}) if slot else {}
        desired_routing = {
            "model_provider": None,
            "model": saved_routing.get("model"),
            "model_reasoning_effort": saved_routing.get("model_reasoning_effort"),
            "model_catalog_json": None,
        }
        if clear_official_auth or not slot or slot.get("auth_bytes") is None:
            target_auth_bytes = None
            auth_action = "先将当前中转站 auth.json 备份入保险库，然后移除 live auth.json，让 Codex 桌面端弹出「Sign in with ChatGPT」登录你自己的官方账号"
        else:
            target_auth_bytes = slot.get("auth_bytes")
            oauth_email = ((slot.get("auth_info") or {}).get("oauth") or {}).get("email")
            who = f" ({oauth_email})" if oauth_email else ""
            auth_action = f"直接恢复已存档的官方账号登录态 [{slot.get('label', resolved_slot_id)}]{who}，免重复登录"
        return resolved_slot_id, slot, desired_routing, target_auth_bytes, auth_action

    def plan_switch(
        self,
        target_mode: str,
        slot_id: Optional[str] = None,
        clear_official_auth: bool = False,
    ) -> Dict[str, Any]:
        """Dry-Run planner: compute exact TOML diff, tail SHA-256 verification, and auth plan without writing anything."""
        config_text = self._read_live_config_text()
        live = self.detect_live_mode(config_text)
        resolved_slot_id, slot, desired_routing, target_auth_bytes, auth_action = (
            self._resolve_target_slot_and_routing(target_mode, slot_id, clear_official_auth)
        )

        # If staying in relay and already matching, still allow slot-to-slot switch
        _, meta = apply_routing_keys(config_text, desired_routing)

        warnings: List[str] = []
        procs = self.procs.list_codex_processes()
        if procs:
            warnings.append(
                f"检测到 Codex 桌面端当前正在运行（{len(procs)} 个进程），执行切换前会自动安全关闭并等待文件锁释放。"
            )
        if live["mode"] == "relay" and target_mode == "official":
            warnings.append(
                "切到官方账号后，此前中转站的所有历史会话均完好保留在本地数据库各自提供方桶内，绝不会丢失；切回中转站即可重新看见。"
            )
        if target_mode == "official" and target_auth_bytes is None:
            warnings.append(
                "首次切入官方账号（或选择重新登录）后，打开 Codex 桌面端请用你的个人 ChatGPT 账号登录；下次切回中转站时会自动永久存档你的官方登录态。"
            )

        return {
            "dry_run": True,
            "current_mode": live["mode"],
            "target_mode": target_mode,
            "target_slot_id": resolved_slot_id,
            "target_slot_label": slot.get("label") if slot else resolved_slot_id,
            "clear_official_auth": clear_official_auth,
            "will_have_saved_auth": target_auth_bytes is not None,
            "auth_action": auth_action,
            "toml_meta": meta,
            "warnings": warnings,
            "processes_running": len(procs),
        }

    def _save_outgoing_live_state_to_vault(self, live: Dict[str, Any], config_text: str) -> None:
        """Preserve the outgoing mode's freshest auth.json and top-level routing keys before switching away."""
        state = self.vault.load_state()
        auth_bytes = self._read_live_auth_bytes()
        routing = parse_routing_keys(config_text)

        if live["mode"] == "relay":
            slot_id = state.get("active_relay_slot") or "default-relay"
            existing = self.vault.get_slot("relay", slot_id)
            label = (existing or {}).get("label") or f"中转站 · {live.get('provider_name') or 'custom'}"
            self.vault.save_slot(
                mode="relay",
                slot_id=slot_id,
                label=label,
                routing=routing,
                auth_bytes=auth_bytes,
                note=(existing or {}).get("note") or "自动同步最新中转站配置与凭证",
            )
        else:
            # Official mode: only overwrite saved official auth if live auth actually contains OAuth tokens!
            auth_info = inspect_auth_data(auth_bytes)
            slot_id = state.get("active_official_slot") or "default-official"
            existing = self.vault.get_slot("official", slot_id)
            if auth_info["kind"] == "official_oauth":
                oauth = auth_info.get("oauth") or {}
                auto_label = (
                    f"官方账号 · {oauth['email']}"
                    if oauth.get("email")
                    else ((existing or {}).get("label") or "我的官方 ChatGPT 账号")
                )
                self.vault.save_slot(
                    mode="official",
                    slot_id=slot_id,
                    label=auto_label,
                    routing={
                        "model_provider": None,
                        "model": routing.get("model"),
                        "model_reasoning_effort": routing.get("model_reasoning_effort"),
                        "model_catalog_json": None,
                    },
                    auth_bytes=auth_bytes,
                    note="切离官方模式前自动同步最新 OAuth 登录态与官方偏好模型",
                )
            elif existing is not None:
                # Preserve existing official auth_bytes if user switched back before logging in!
                self.vault.save_slot(
                    mode="official",
                    slot_id=slot_id,
                    label=existing.get("label") or "我的官方 ChatGPT 账号",
                    routing={
                        "model_provider": None,
                        "model": routing.get("model") or (existing.get("routing") or {}).get("model"),
                        "model_reasoning_effort": routing.get("model_reasoning_effort")
                        or (existing.get("routing") or {}).get("model_reasoning_effort"),
                        "model_catalog_json": None,
                    },
                    auth_bytes=existing.get("auth_bytes"),
                    note=existing.get("note") or "",
                )

    def execute_switch(
        self,
        target_mode: str,
        slot_id: Optional[str] = None,
        clear_official_auth: bool = False,
        restart_app: bool = True,
        note: str = "",
    ) -> Dict[str, Any]:
        """Perform a full transactional, backup-protected switch."""
        config_text_before = self._read_live_config_text()
        live_before = self.detect_live_mode(config_text_before)

        # Step 1: Resolve target plan & verify TOML surgical invariants BEFORE stopping or touching anything!
        resolved_slot_id, _, desired_routing, target_auth_bytes, auth_action = (
            self._resolve_target_slot_and_routing(target_mode, slot_id, clear_official_auth)
        )
        _, preview_meta = apply_routing_keys(config_text_before, desired_routing)

        # Step 2: Stop running Codex Desktop processes FIRST so live files are finalized and unlocked
        stop_result = self.procs.stop_codex_desktop(wait_files=[self.config_path, self.auth_path])
        if not stop_result.get("locks_clear", True):
            raise RuntimeError("检测到 config.toml 或 auth.json 仍被占用，已中止写入以确保安全。")

        # Step 3: Re-read fresh disk state after clean shutdown, snapshot it, and persist outgoing credentials to vault
        fresh_config_text = self._read_live_config_text()
        fresh_live = self.detect_live_mode(fresh_config_text)
        snap = self.vault.create_snapshot(
            config_path=self.config_path,
            auth_path=self.auth_path,
            tag=f"pre-switch-{target_mode}",
            note=note or f"从 {fresh_live['mode']} 切往 {target_mode} 前自动快照",
            pinned=False,
            mode_hint=fresh_live["mode"],
        )
        self._save_outgoing_live_state_to_vault(fresh_live, fresh_config_text)

        # Re-resolve target auth in case switching slots within the same mode
        resolved_slot_id, _, desired_routing, target_auth_bytes, auth_action = (
            self._resolve_target_slot_and_routing(target_mode, slot_id, clear_official_auth)
        )

        # Step 4: Surgical TOML edit with tail SHA-256 lock + tomllib validation + atomic replace
        new_config_text, final_meta = apply_routing_keys(fresh_config_text, desired_routing)
        atomic_write_text(self.config_path, new_config_text)

        # Step 5: Atomic auth.json swap (or clean removal for first-time official OAuth login)
        if target_auth_bytes is not None:
            atomic_write_bytes(self.auth_path, target_auth_bytes)
        elif self.auth_path.exists():
            self.auth_path.unlink()

        # Step 6: Update active slot pointers & audit trail
        state = self.vault.load_state()
        if target_mode == "relay":
            state["active_relay_slot"] = resolved_slot_id
        else:
            state["active_official_slot"] = resolved_slot_id
        self.vault.save_state(state)
        self.vault.append_audit(
            "switch",
            {
                "from_mode": fresh_live["mode"],
                "to_mode": target_mode,
                "slot_id": resolved_slot_id,
                "clear_official_auth": clear_official_auth,
                "snapshot_id": snap["id"],
                "tail_sha256": final_meta["tail_sha256_after"],
                "stopped_processes": stop_result["stopped_count"],
                "restart_app": restart_app,
            },
        )

        # Step 7: Optionally relaunch Codex Desktop App
        launch_result = self.procs.launch_codex_desktop() if restart_app else {"launched": False}

        return {
            "ok": True,
            "from_mode": fresh_live["mode"],
            "to_mode": target_mode,
            "slot_id": resolved_slot_id,
            "snapshot_id": snap["id"],
            "auth_action": auth_action,
            "toml_meta": final_meta,
            "stop_result": stop_result,
            "launch_result": launch_result,
            "live_after": self.detect_live_mode(),
        }

    def capture_current_as_slot(self, label: str, note: str = "", slot_id: Optional[str] = None) -> Dict[str, Any]:
        """Save the current live mode's routing + auth.json into a named reusable vault slot."""
        config_text = self._read_live_config_text()
        live = self.detect_live_mode(config_text)
        mode = live["mode"]
        auth_bytes = self._read_live_auth_bytes()
        auth_info = inspect_auth_data(auth_bytes)

        if mode == "official" and auth_info["kind"] != "official_oauth":
            raise ValueError("当前尚未登录官方 ChatGPT OAuth 账号（auth.json 为空或仍是 API Key），请先登录官方账号后再存档。")

        routing = parse_routing_keys(config_text)
        if mode == "official":
            routing = {
                "model_provider": None,
                "model": routing.get("model"),
                "model_reasoning_effort": routing.get("model_reasoning_effort"),
                "model_catalog_json": None,
            }
        sid = slot_id or sanitize_slot_id(label)
        meta = self.vault.save_slot(
            mode=mode,
            slot_id=sid,
            label=label.strip() or sid,
            routing=routing,
            auth_bytes=auth_bytes,
            note=note.strip(),
        )
        state = self.vault.load_state()
        if mode == "relay":
            state["active_relay_slot"] = sid
        else:
            state["active_official_slot"] = sid
        self.vault.save_state(state)
        self.vault.append_audit("capture_slot", {"mode": mode, "slot_id": sid, "label": meta["label"]})
        return meta

    def create_manual_snapshot(self, note: str = "", pinned: bool = False) -> Dict[str, Any]:
        live = self.detect_live_mode()
        snap = self.vault.create_snapshot(
            config_path=self.config_path,
            auth_path=self.auth_path,
            tag="manual",
            note=note.strip() or "手动安全快照",
            pinned=pinned,
            mode_hint=live["mode"],
        )
        self.vault.append_audit("manual_snapshot", {"snapshot_id": snap["id"], "note": snap["note"]})
        return snap

    def diff_snapshot_with_live(self, snap_id: str) -> Dict[str, Any]:
        snap = self.vault.get_snapshot(snap_id)
        if snap is None:
            raise FileNotFoundError(f"未找到快照: {snap_id}")
        live_text = self._read_live_config_text()
        snap_text = snap["config_bytes"].decode("utf-8", errors="replace")
        diff_lines = list(
            difflib.unified_diff(
                redact_toml_for_display(live_text).splitlines(),
                redact_toml_for_display(snap_text).splitlines(),
                fromfile="当前生效 config.toml",
                tofile=f"快照 {snap_id} config.toml",
                lineterm="",
                n=3,
            )
        )
        live_auth = inspect_auth_data(self._read_live_auth_bytes())
        snap_auth = inspect_auth_data(snap.get("auth_bytes"))
        return {
            "snapshot": {k: v for k, v in snap.items() if k not in ("config_bytes", "auth_bytes")},
            "diff": diff_lines,
            "identical_config": len(diff_lines) == 0,
            "live_auth": live_auth,
            "snapshot_auth": snap_auth,
        }

    def rollback_snapshot(self, snap_id: str, restart_app: bool = True) -> Dict[str, Any]:
        """Time-Machine rollback: validates snapshot TOML, backs up current state first, then atomically restores."""
        snap = self.vault.get_snapshot(snap_id)
        if snap is None:
            raise FileNotFoundError(f"未找到快照: {snap_id}")

        snap_cfg_bytes: bytes = snap["config_bytes"]
        snap_cfg_text = snap_cfg_bytes.decode("utf-8")
        clean_snap = snap_cfg_text[1:] if snap_cfg_text.startswith("\ufeff") else snap_cfg_text
        try:
            if clean_snap.strip():
                tomllib.loads(clean_snap)
        except tomllib.TOMLDecodeError as exc:
            raise SurgicalIntegrityError(f"该快照中的 config.toml 语法异常，已拒绝回滚: {exc}") from exc

        stop_result = self.procs.stop_codex_desktop(wait_files=[self.config_path, self.auth_path])
        if not stop_result.get("locks_clear", True):
            raise RuntimeError("检测到配置文件仍被占用，已中止回滚。")

        # Always capture pre-rollback backup so even rollback is 100% reversible
        live_before = self.detect_live_mode()
        pre_snap = self.vault.create_snapshot(
            config_path=self.config_path,
            auth_path=self.auth_path,
            tag="pre-rollback",
            note=f"回滚至 {snap_id} 前的自动保护快照",
            pinned=False,
            mode_hint=live_before["mode"],
        )

        atomic_write_bytes(self.config_path, snap_cfg_bytes)
        if snap.get("auth_bytes") is not None:
            atomic_write_bytes(self.auth_path, snap["auth_bytes"])
        elif self.auth_path.exists():
            self.auth_path.unlink()

        self.vault.append_audit(
            "rollback",
            {
                "restored_snapshot_id": snap_id,
                "pre_rollback_snapshot_id": pre_snap["id"],
                "restart_app": restart_app,
            },
        )
        launch_result = self.procs.launch_codex_desktop() if restart_app else {"launched": False}
        return {
            "ok": True,
            "restored_snapshot_id": snap_id,
            "pre_rollback_snapshot_id": pre_snap["id"],
            "stop_result": stop_result,
            "launch_result": launch_result,
            "live_after": self.detect_live_mode(),
        }
