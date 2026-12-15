"""Command-line interface for Codex Switch Studio (shares exact surgical core with GUI)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parent
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from core.engine import CodexSwitchEngine


def _print_status(ov: dict) -> None:
    live = ov["live"]
    cfg = ov["config"]
    procs = ov["processes"]
    sessions = ov["sessions"]
    print("============================================================")
    print("  Codex Switch Studio · 当前状态总览")
    print("============================================================")
    print(f"当前模式  : {live['title']}")
    print(f"目标线路  : {live['subtitle']}")
    print(f"路由配置  : provider={live['routing'].get('model_provider') or '(官方默认)'} | "
          f"model={live['routing'].get('model') or '(界面默认)'} | "
          f"effort={live['routing'].get('model_reasoning_effort') or '(默认)'} | "
          f"catalog={live['routing'].get('model_catalog_json') or '(官方内置)'}")
    print(f"凭证状态  : {live['auth']['label']} (keys={live['auth']['keys']})")
    print(f"桌面进程  : {'运行中 (' + str(procs['count']) + ' 进程, ' + str(procs['total_memory_mb']) + ' MB)' if procs['running'] else '未运行'}")
    print(f"配置完整  : TOML={'正常' if cfg['toml_valid'] else '异常'} | "
          f"MCP={cfg['stats']['mcp_count']} | 插件={cfg['stats']['plugins_enabled']}/{cfg['stats']['plugins_total']} | "
          f"信任项目={cfg['stats']['projects_total']}")
    print(f"尾部锁哈希: {cfg['stats']['tail_sha256'][:16]}... (第 {cfg['stats']['tail_start_line']} 行起受保护)")
    if sessions.get("available"):
        b_str = ", ".join(f"{b['provider']}={b['count']}条" for b in sessions["buckets"])
        print(f"历史会话  : 共 {sessions['total_threads']} 条 ({b_str})")
    print(f"黄金基线  : {ov.get('baseline_snapshot_id') or '未创建'} (总快照 {len(ov['snapshots'])} 份)")
    print("============================================================")


def _print_plan(plan: dict) -> None:
    meta = plan["toml_meta"]
    print("------------------------------------------------------------")
    print(f"[DRY-RUN 预演] {plan['current_mode']} -> {plan['target_mode']} (槽位: {plan['target_slot_label']})")
    print(f"凭证动作  : {plan['auth_action']}")
    print(f"尾部校验  : {'✅ 字节级 100% 一致' if meta['tail_immutable_verified'] else '❌ 异常'} "
          f"(SHA-256={meta['tail_sha256_after'][:16]}...)")
    print(f"TOML 校验 : {'✅ 通过' if meta['toml_valid'] else '❌ 失败'}")
    if meta["diff"]:
        print("\nconfig.toml 精准变更预览:")
        for line in meta["diff"]:
            print("  " + line)
    else:
        print("\nconfig.toml 无内容变化。")
    if plan["warnings"]:
        print("\n提示:")
        for w in plan["warnings"]:
            print("  * " + w)
    print("------------------------------------------------------------")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="codex-switch", description="Codex Switch Studio CLI")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output raw JSON")
    parser.add_argument("--codex-dir", type=str, default=None, help="Override ~/.codex path")
    parser.add_argument("--vault-dir", type=str, default=None, help="Override vault path")
    parser.add_argument("--mock-processes", action="store_true", help="Mock process control")

    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show live Codex configuration, auth, and vault status")

    p_plan = sub.add_parser("plan", help="Dry-run preview switching to official or relay")
    p_plan.add_argument("target", choices=["official", "relay"])
    p_plan.add_argument("--slot", default=None)
    p_plan.add_argument("--fresh-login", action="store_true")

    p_sw = sub.add_parser("switch", help="Switch live Codex mode safely")
    p_sw.add_argument("target", choices=["official", "relay"])
    p_sw.add_argument("--slot", default=None)
    p_sw.add_argument("--fresh-login", action="store_true")
    p_sw.add_argument("--no-restart", action="store_true")
    p_sw.add_argument("--note", default="")

    p_snap = sub.add_parser("snapshot", help="Create a manual safety snapshot")
    p_snap.add_argument("--note", default="")
    p_snap.add_argument("--pin", action="store_true")

    sub.add_parser("snapshots", help="List saved snapshots")

    p_rb = sub.add_parser("rollback", help="Restore a historical snapshot")
    p_rb.add_argument("snapshot_id")
    p_rb.add_argument("--no-restart", action="store_true")

    sub.add_parser("probe", help="Run live proxy & endpoint latency probe")

    args = parser.parse_args()
    engine = CodexSwitchEngine(
        codex_dir=Path(args.codex_dir) if args.codex_dir else None,
        vault_dir=Path(args.vault_dir) if args.vault_dir else None,
        dry_mock_processes=args.mock_processes,
    )

    if args.cmd == "status":
        ov = engine.get_overview()
        if args.as_json:
            print(json.dumps(ov, ensure_ascii=False, indent=2))
        else:
            _print_status(ov)
        return 0

    if args.cmd == "plan":
        res = engine.plan_switch(
            target_mode=args.target,
            slot_id=args.slot,
            clear_official_auth=args.fresh_login,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_plan(res)
        return 0

    if args.cmd == "switch":
        res = engine.execute_switch(
            target_mode=args.target,
            slot_id=args.slot,
            clear_official_auth=args.fresh_login,
            restart_app=not args.no_restart,
            note=args.note,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"✅ 切换成功: {res['from_mode']} -> {res['to_mode']}")
            print(f"   自动备份快照: {res['snapshot_id']}")
            print(f"   尾部 SHA-256: {res['toml_meta']['tail_sha256_after'][:16]}... (100% 未改动)")
            print(f"   当前生效模式: {res['live_after']['title']}")
        return 0

    if args.cmd == "snapshot":
        snap = engine.create_manual_snapshot(note=args.note, pinned=args.pin)
        if args.as_json:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
        else:
            print(f"✅ 已创建快照: {snap['id']} ({snap['note']})")
        return 0

    if args.cmd == "snapshots":
        snaps = engine.vault.list_snapshots()
        if args.as_json:
            print(json.dumps(snaps, ensure_ascii=False, indent=2))
        else:
            for s in snaps:
                pin = "📌" if s.get("pinned") else "  "
                print(f"{pin} {s['id']} | {s.get('mode_at_capture','?'):8s} | {s.get('created_at','')} | {s.get('note','')}")
        return 0

    if args.cmd == "rollback":
        res = engine.rollback_snapshot(args.snapshot_id, restart_app=not args.no_restart)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"✅ 已回滚至快照: {res['restored_snapshot_id']} (回滚前保护备份: {res['pre_rollback_snapshot_id']})")
        return 0

    if args.cmd == "probe":
        net = engine.run_network_probe_only()
        if args.as_json:
            print(json.dumps(net, ensure_ascii=False, indent=2))
        else:
            px = net["proxy"]["effective_proxy"] or "直连（未开启系统代理）"
            print(f"网络出口: {px}")
            for p in net["probes"]:
                icon = "✅" if p["reachable"] else "❌"
                print(f"  {icon} {p['label']:14s} | {p['latency_ms']:4d} ms | {p['note']} ({p['url']})")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
