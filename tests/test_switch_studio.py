"""Comprehensive isolated sandbox test suite for Codex Switch Studio."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import time
import tomllib
import unittest
import urllib.error
import urllib.request
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STUDIO_DIR))

from core.config_surgeon import SurgicalIntegrityError, apply_routing_keys, split_prelude_and_tail
from core.engine import CodexSwitchEngine
from core.vault import inspect_auth_data
from server import StudioServer

SAMPLE_CONFIG = r'''model_provider = "custom"
model = "gpt-6.1-sol"
model_reasoning_effort = "max"
model_catalog_json = "cc-switch-model-catalog.json"
sandbox_mode = "danger-full-access"

notify = [ "C:\\Program Files\\WindowsApps\\OpenAI.Codex_26.1209\\app\\codex-computer-use.exe", "turn-ended" ]
model_verbosity = "high"
model_reasoning_summary = "detailed"
[model_providers.custom]
name = "测试中转站"
base_url = "https://example-relay.test/v1"
wire_api = "responses"
experimental_bearer_token = "sk-relay-secret-1234567890"

[desktop]
localeOverride = "zh-CN"
show-context-window-usage = true

[plugins."browser@openai-bundled"]
enabled = true

[mcp_servers.node_repl]
command = 'C:\Program Files\WindowsApps\OpenAI.Codex\node_repl.exe'
args = []

[mcp_servers.node_repl.env]
SKY_CUA_NATIVE_PIPE_DIRECTORY = '\\.\pipe\codex-computer-use-test-guid'

[projects.'c:\users\alice\documents\demo-project']
trust_level = "trusted"
'''


def _make_fake_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.fakesignature"


class CodexSwitchStudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.codex_dir = self.root / ".codex"
        self.vault_dir = self.root / "vault"
        self.codex_dir.mkdir(parents=True)
        (self.codex_dir / "config.toml").write_text(SAMPLE_CONFIG, encoding="utf-8")
        (self.codex_dir / "auth.json").write_text(
            json.dumps({"OPENAI_API_KEY": "sk-relay-auth-key-9999"}, indent=2),
            encoding="utf-8",
        )
        self.orig_tail_hash = split_prelude_and_tail(SAMPLE_CONFIG).tail_sha256

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_full_round_trip_preserves_tail_byte_for_byte_and_prevents_duplicate_keys(self) -> None:
        eng = CodexSwitchEngine(self.codex_dir, self.vault_dir, dry_mock_processes=True)

        # Golden baseline must be created automatically and pinned
        snaps = eng.vault.list_snapshots()
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["tag"], "golden-baseline")
        self.assertTrue(snaps[0]["pinned"])
        with self.assertRaises(ValueError):
            eng.vault.toggle_pin_snapshot(snaps[0]["id"], False)

        # Dry-Run plan to official must not touch live files
        plan = eng.plan_switch("official")
        self.assertTrue(plan["toml_meta"]["tail_immutable_verified"])
        self.assertEqual(plan["toml_meta"]["tail_sha256_after"], self.orig_tail_hash)
        self.assertEqual((self.codex_dir / "config.toml").read_text(encoding="utf-8"), SAMPLE_CONFIG)

        # 1. Switch Relay -> Official (first time: clears auth.json so user can sign in)
        res1 = eng.execute_switch("official", restart_app=False)
        self.assertEqual(res1["to_mode"], "official")
        self.assertFalse((self.codex_dir / "auth.json").exists())
        cfg_off = (self.codex_dir / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(split_prelude_and_tail(cfg_off).tail_sha256, self.orig_tail_hash)
        parsed_off = tomllib.loads(cfg_off)
        self.assertNotIn("model_provider", parsed_off)
        self.assertNotIn("model_catalog_json", parsed_off)
        self.assertEqual(parsed_off["model_providers"]["custom"]["base_url"], "https://example-relay.test/v1")

        # 2. Simulate official ChatGPT OAuth login + Codex Desktop writing official model/effort at top!
        fake_id_token = _make_fake_jwt(
            {
                "email": "user@example.com",
                "https://api.openai.com/auth": {"chatgpt_plan_type": "plus", "chatgpt_account_id": "acct-1234567890"},
                "exp": int(time.time()) + 86400,
            }
        )
        fake_oauth_auth = {
            "auth_mode": "chatgpt",
            "last_refresh": "2026-12-15T13:40:00Z",
            "tokens": {
                "id_token": fake_id_token,
                "access_token": fake_id_token,
                "refresh_token": "rt_dummy_refresh_token",
                "account_id": "acct-1234567890",
            },
        }
        (self.codex_dir / "auth.json").write_text(json.dumps(fake_oauth_auth), encoding="utf-8")
        # Simulate Codex UI writing top-level model & reasoning effort in official mode
        (self.codex_dir / "config.toml").write_text(
            'model = "gpt-5.4"\nmodel_reasoning_effort = "high"\n' + cfg_off,
            encoding="utf-8",
        )

        # Verify local JWT inspector parses email & plan cleanly
        auth_insp = inspect_auth_data((self.codex_dir / "auth.json").read_bytes())
        self.assertEqual(auth_insp["kind"], "official_oauth")
        self.assertEqual(auth_insp["oauth"]["email"], "user@example.com")
        self.assertEqual(auth_insp["oauth"]["plan_type"], "plus")

        # 3. Switch Official -> Relay: MUST save fresh OAuth token, replace official model cleanly (NO duplicate TOML keys!), restore relay auth!
        res2 = eng.execute_switch("relay", restart_app=False)
        self.assertEqual(res2["to_mode"], "relay")
        cfg_rel = (self.codex_dir / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(split_prelude_and_tail(cfg_rel).tail_sha256, self.orig_tail_hash)
        parsed_rel = tomllib.loads(cfg_rel)
        self.assertEqual(parsed_rel["model_provider"], "custom")
        self.assertEqual(parsed_rel["model"], "gpt-6.1-sol")
        self.assertEqual(parsed_rel["model_reasoning_effort"], "max")
        self.assertEqual(parsed_rel["model_catalog_json"], "cc-switch-model-catalog.json")
        restored_relay_auth = json.loads((self.codex_dir / "auth.json").read_text(encoding="utf-8"))
        self.assertEqual(restored_relay_auth["OPENAI_API_KEY"], "sk-relay-auth-key-9999")

        # 4. Switch Relay -> Official AGAIN: MUST restore saved OAuth login & official model automatically (zero re-login!)
        res3 = eng.execute_switch("official", restart_app=False)
        self.assertEqual(res3["to_mode"], "official")
        restored_off_auth = json.loads((self.codex_dir / "auth.json").read_text(encoding="utf-8"))
        self.assertEqual(restored_off_auth["tokens"]["refresh_token"], "rt_dummy_refresh_token")
        parsed_off2 = tomllib.loads((self.codex_dir / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(parsed_off2["model"], "gpt-5.4")
        self.assertEqual(parsed_off2["model_reasoning_effort"], "high")
        self.assertNotIn("model_provider", parsed_off2)

        # 5. Time-Machine Rollback to Golden Baseline restores exact untouched initial bytes
        baseline_id = eng.vault.load_state()["baseline_snapshot_id"]
        rb = eng.rollback_snapshot(baseline_id, restart_app=False)
        self.assertEqual(rb["restored_snapshot_id"], baseline_id)
        self.assertEqual((self.codex_dir / "config.toml").read_text(encoding="utf-8"), SAMPLE_CONFIG)
        self.assertEqual(
            json.loads((self.codex_dir / "auth.json").read_text(encoding="utf-8"))["OPENAI_API_KEY"],
            "sk-relay-auth-key-9999",
        )

    def test_corrupted_toml_rejected_before_writing(self) -> None:
        bad_toml = 'model_provider = "unclosed\n[desktop]\nlocaleOverride = "zh-CN"\n'
        with self.assertRaises(SurgicalIntegrityError):
            apply_routing_keys(bad_toml, {"model_provider": None})

    def test_default_slots_protected_and_custom_slot_lifecycle(self) -> None:
        eng = CodexSwitchEngine(self.codex_dir, self.vault_dir, dry_mock_processes=True)
        with self.assertRaises(ValueError):
            eng.vault.delete_slot("relay", "default-relay")
        with self.assertRaises(ValueError):
            eng.vault.delete_slot("official", "default-official")

        meta = eng.capture_current_as_slot("备用中转站", note="测试保存")
        self.assertTrue(eng.vault.delete_slot("relay", meta["id"]))

    def test_fresh_official_mode_or_missing_config_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td) / ".codex"
            vdir = Path(td) / "vault"
            cdir.mkdir(parents=True)
            # Missing config.toml must not crash get_overview
            eng_empty = CodexSwitchEngine(cdir, vdir, dry_mock_processes=True)
            ov_empty = eng_empty.get_overview()
            self.assertEqual(ov_empty["live"]["mode"], "official")
            self.assertEqual(ov_empty["slots"]["relay"], [])

            # Official-first config.toml initializes default-official cleanly
            (cdir / "config.toml").write_text('model = "gpt-5.4"\n[desktop]\nlocaleOverride = "zh-CN"\n', encoding="utf-8")
            eng_off = CodexSwitchEngine(cdir, vdir, dry_mock_processes=True)
            ov_off = eng_off.get_overview()
            self.assertEqual(ov_off["live"]["mode"], "official")
            self.assertEqual(len(ov_off["slots"]["official"]), 1)

    def test_http_server_auth_gate_and_endpoints(self) -> None:
        eng = CodexSwitchEngine(self.codex_dir, self.vault_dir, dry_mock_processes=True)
        token = "test-secret-token-xyz"
        srv = StudioServer(("127.0.0.1", 0), engine=eng, session_token=token, auto_shutdown=False)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # 1. Missing token MUST be rejected with 403
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(f"http://127.0.0.1:{port}/api/overview", timeout=3)
            self.assertEqual(ctx.exception.code, 403)

            # 2. Valid token returns full overview
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/overview",
                headers={"X-Switch-Token": token},
            )
            with opener.open(req, timeout=3) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["data"]["live"]["mode"], "relay")

            # 3. Dry-run plan endpoint works
            req2 = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/plan",
                data=json.dumps({"target_mode": "official"}).encode("utf-8"),
                headers={"X-Switch-Token": token, "Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req2, timeout=3) as resp:
                plan_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(plan_res["ok"])
                self.assertTrue(plan_res["data"]["toml_meta"]["tail_immutable_verified"])

            # 4. HTML entry renders cleanly with valid token and blocks without token
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                opener.open(f"http://127.0.0.1:{port}/", timeout=3)
            self.assertEqual(ctx2.exception.code, 403)

            with opener.open(f"http://127.0.0.1:{port}/?token={token}", timeout=3) as resp:
                html = resp.read().decode("utf-8")
                self.assertIn("Codex Switch Studio", html)
                self.assertIn(token, html)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
