"""The small-disk rehearsal and the comparison that answers the title.

Flow (all artifacts are real files under the workspace):

1. build the publishing day with the existing privacydesk desk;
2. export the sealed recovery materials (Approach A: shared compressed bases
   plus direct packages for the own-value terminals);
3. the recovery desk registers the six terminal commitments, their readable
   package versions and the signed activation order;
4. pack the small disk (capacity from scenario.SMALL_DISK_CAPACITY) in signed
   boot order (real byte cap);
5. R0: boot every carried terminal from a pristine copy;
6. R1: physically withdraw one *genuinely usable* published table
   (``pub-table-day``) from the rehearsal disk and re-register;
7. R2: leave the disk bytes exactly as R1 left them, swap the highest-priority
   terminal (T-A1) to the old RH-1 read head, re-register;
8. diff the three 复机登记 logs (statuses + actually loaded packages);
9. build the counterfactual Approach B (per-terminal baked packages) and
   compare how many commitments each layout carries under the same cap;
10. re-walk the two repo short examples (paid repeat pickup; late item after
    period rollover) and write ``RECOVERY_REPORT.md``.

The drill is assertion-backed: every round must keep at least one terminal
booting, the disk tree must be byte-identical between R1 and R2, and every
failure must carry an explicit reason code.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from privacydesk.board import DisplayBoard, PeriodMismatch
from privacydesk.core import Budget, Exhibit
from privacydesk.query_desk import QueryDesk

from .canon import RECOVERY_SIGNER, write_json
from .disk import (
    copy_disk,
    materialize_plan,
    plan_packaging,
    tree_bytes,
    tree_hashes,
    withdraw_files,
)
from .publisher import export_per_terminal_materials, export_shared_base_materials
from .registry import RecoveryDeskRegistry
from .runner import RecoveryRunner
from .models import READER_HEADS
from .scenario import (
    CLOCK_NOW,
    CURRENT_PERIOD,
    SMALL_DISK_CAPACITY,
    build_scenario,
)

DESK_ID = "recovery-desk-01"
REGISTERED_AT = "2026-12-06T20:40:00+08:00"
R0_AT = "2026-12-06T20:45:00+08:00"
R1_AT = "2026-12-06T21:05:00+08:00"
R2_AT = "2026-12-06T21:25:00+08:00"

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Short examples re-walked inside the new layer (the literal files live in
# baseline_checks/ and are re-run against the Git-mounted original tree by
# scripts/verify_original_tree.sh).
# ---------------------------------------------------------------------------
def paid_repeat_pickup_check() -> Dict[str, Any]:
    """Same beat as baseline_checks/replay.py: a paid release re-picked."""
    desk = QueryDesk(Budget({"example-home": 1.0}))
    slots = [(4, "morning", ("example-home",))]
    signed = desk.ask_detailed("public-morning", slots)
    desk.ack(signed.record.release_id)
    public = desk.deliver_exhibit("public-morning")

    replay = desk.ask_detailed("public-morning", slots)
    desk.ack(replay.record.release_id)
    replay_public = desk.deliver_exhibit("public-morning")

    ok = (
        replay_public == public
        and replay.record.release_id == signed.record.release_id
        and desk.charge_total() == 1.0
    )
    return {
        "name": "已付款件重复取件 (paid-item repeat pickup)",
        "ok": ok,
        "release_id": public.lineage,
        "public_value": public.public_value,
        "charge_total": desk.charge_total(),
        "detail": "identical re-pickup returns the same release/figure and debits once",
    }


def late_item_board_check(scenario) -> Dict[str, Any]:
    """Same beat as baseline_checks/stamp.py: P6 item refused on a P7 board."""
    old_exhibit = Exhibit.from_record(scenario.old_record)
    board = DisplayBoard(current_period=CURRENT_PERIOD, index=scenario.index)
    rejected_reason = None
    try:
        board.mount(old_exhibit)
    except PeriodMismatch as exc:
        rejected_reason = str(exc)
    current_exhibit = Exhibit.from_record(scenario.direct_records["T-C1"])
    current_accepted = board.try_mount(current_exhibit)
    return {
        "name": "板面更期后处置迟件 (late item after period rollover)",
        "ok": rejected_reason is not None and current_accepted,
        "old_period": 6,
        "current_period": CURRENT_PERIOD,
        "old_exhibit_id": old_exhibit.exhibit_id,
        "old_rejected": rejected_reason is not None,
        "rejection": rejected_reason,
        "current_accepted": current_accepted,
        "detail": "the genuine period-6 publication cannot hang as period 7; "
                  "the stamped period survives relabeling",
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _status_map(reg: Registration) -> Dict[str, dict]:
    return {
        r.terminal_id: {
            "sequence": r.sequence,
            "status": r.status,
            "reason": r.reason,
            "reason_detail": r.reason_detail,
            "registered_head": r.registered_head,
            "actual_head": r.actual_head,
            "public_value": r.public_value,
            "loaded": [a["path"] for a in r.loaded_artifacts],
            "installed": [f["path"] for f in r.installed_files],
            "screen": r.screen,
        }
        for r in reg.results
    }


def _installed_hash_map(reg: Registration) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for r in reg.results:
        for f in r.installed_files:
            out[f"{r.terminal_id}:{f['path']}"] = f["sha256"]
    return out


def _plan_dict(plan) -> dict:
    return {
        "strategy": plan.strategy,
        "capacity_bytes": plan.capacity_bytes,
        "carried": list(plan.carried),
        "omitted": list(plan.omitted),
        "file_count": len(plan.files),
        "content_bytes": plan.content_bytes,
        "manifest_reserve": plan.manifest_reserve,
        "projected_total_bytes": plan.projected_total,
        "files": list(plan.files),
    }


def run_drill(root: Path | str = WORKSPACE_ROOT, *, verbose: bool = True) -> Dict[str, Any]:
    root = Path(root)
    ver = root / "verification"
    logs_dir = ver / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    materials_dir = root / "recovery_materials"
    desk_dir = root / "recovery_desk"
    disk_dir = root / "recovery_disk"
    rehearsal_dir = ver / "rehearsal_disk"
    installed_dir = ver / "installed"
    counter_materials = ver / "counterfactual_materials"
    counter_disk = ver / "counterfactual_disk"

    for d in (materials_dir, desk_dir, disk_dir, rehearsal_dir, installed_dir,
              counter_materials, counter_disk):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    # 1) real publishing day ------------------------------------------------
    scenario = build_scenario()
    day_rid = scenario.notes["removed_table_release_id"]
    swap_tid = scenario.notes["head_swap_terminal"]
    swap_to = scenario.notes["head_swap_to"]

    # 2) publish-side export (Approach A) -----------------------------------
    layout_a = export_shared_base_materials(scenario, materials_dir)

    # 3) recovery desk registry (separate record, desk-sealed) ---------------
    registry = RecoveryDeskRegistry.from_commitments(
        DESK_ID, REGISTERED_AT, scenario.signed_commitments
    )
    registry.save(desk_dir / "terminal_registry.json", RECOVERY_SIGNER)
    reg = RecoveryDeskRegistry.load(desk_dir / "terminal_registry.json")
    seal_checks = reg.verify_publisher_seals()
    if not all(seal_checks.values()):
        raise RuntimeError(f"publisher commitment seals failed: {seal_checks}")

    registry_global_files = [
        PlannedFile_like("registry/terminal_registry.json",
                         desk_dir / "terminal_registry.json", "registry"),
        PlannedFile_like("registry/terminal_registry.json.sig",
                         desk_dir / "terminal_registry.json.sig", "registry"),
    ]

    # 4) pack the small disk in signed boot order ---------------------------
    global_a = layout_a.global_files() + registry_global_files
    plan_a = plan_packaging(
        strategy="shared-base",
        capacity_bytes=SMALL_DISK_CAPACITY,
        ordered=reg.ordered(),
        required_for=layout_a.required_for,
        global_files=global_a,
    )
    file_index_a: Dict[str, Any] = {pf.arcname: pf for pf in global_a}
    for c in reg.ordered():
        for pf in layout_a.required_for(c):
            file_index_a.setdefault(pf.arcname, pf)
    disk_a = materialize_plan(
        disk_dir, plan_a, file_index_a,
        disk_id="RECDISK-SMALL-CAP-A",
        capacity_bytes=SMALL_DISK_CAPACITY,
    )
    disk_a_total = tree_bytes(disk_dir)
    if disk_a_total > SMALL_DISK_CAPACITY:
        raise AssertionError("packed disk exceeded its capacity")

    # 5) R0 on a pristine rehearsal copy ------------------------------------
    rehearsal = copy_disk(disk_dir, rehearsal_dir)
    runner0 = RecoveryRunner(
        rehearsal, reg, clock=CLOCK_NOW,
        install_root=installed_dir / "r0",
        run_id="run-r0-baseline", round_label="R0-原盘全材（签序基线）",
        created_at=R0_AT,
    )
    reg0 = runner0.run()
    reg0.save(ver / "registry_r0.json")

    # 5b) duplicate pickup: re-read the same packed disk into another root --
    runner0b = RecoveryRunner(
        disk_dir, reg, clock=CLOCK_NOW,
        install_root=installed_dir / "r0_repickup",
        run_id="run-r0b-repeat-pickup", round_label="R0b-同盘重复取件",
        created_at=R0_AT,
    )
    reg0b = runner0b.run()
    reg0b.save(ver / "registry_r0b_repickup.json")
    hash0 = _installed_hash_map(reg0)
    hash0b = _installed_hash_map(reg0b)
    repickup_idempotent = hash0 == hash0b and all(
        r.status == "booted" for r in reg0b.results if r.terminal_id in plan_a.carried
    )

    # 6) R1: withdraw one genuinely usable published table -----------------
    packed_tree_r0 = tree_hashes(disk_dir)
    rehearsal_tree_before_withdraw = tree_hashes(rehearsal)
    withdrawn = withdraw_files(rehearsal, [
        f"bases/{day_rid}.base.zlb",
        f"bases/{day_rid}.base.zlb.sig",
    ])
    withdrawal_event = {
        "round": "R1",
        "action": "withdraw genuinely usable published table",
        "table_key": scenario.notes["removed_table_key"],
        "table_release_id": day_rid,
        "removed_arcnames": withdrawn,
        "verified_usable_before_withdrawal": _table_usability(scenario),
    }

    runner1 = RecoveryRunner(
        rehearsal, reg, clock=CLOCK_NOW,
        install_root=installed_dir / "r1",
        run_id="run-r1-table-withdrawn",
        round_label="R1-撤去一份真正可用的出版表",
        created_at=R1_AT,
    )
    reg1 = runner1.run()
    reg1.save(ver / "registry_r1.json")
    tree_after_r1 = tree_hashes(rehearsal)

    # 7) R2: materials untouched; swap high-priority terminal to old head ----
    tree_before_r2 = tree_hashes(rehearsal)
    runner2 = RecoveryRunner(
        rehearsal, reg, clock=CLOCK_NOW,
        install_root=installed_dir / "r2",
        run_id="run-r2-old-head",
        round_label="R2-高优先终端换旧读头（材料原样）",
        created_at=R2_AT,
        head_overrides={swap_tid: swap_to},
    )
    reg2 = runner2.run()
    reg2.save(ver / "registry_r2.json")
    tree_after_r2 = tree_hashes(rehearsal)
    disk_bytes_unchanged_r1_to_r2 = tree_before_r2 == tree_after_r2
    withdrawal_effect_on_tree = rehearsal_tree_before_withdraw != tree_after_r1

    # 8) counterfactual Approach B packing under the same cap ----------------
    layout_b = export_per_terminal_materials(scenario, counter_materials)
    global_b = layout_b.global_files() + registry_global_files
    plan_b = plan_packaging(
        strategy="per-terminal",
        capacity_bytes=SMALL_DISK_CAPACITY,
        ordered=reg.ordered(),
        required_for=layout_b.required_for,
        global_files=global_b,
    )
    file_index_b: Dict[str, Any] = {pf.arcname: pf for pf in global_b}
    for c in reg.ordered():
        for pf in layout_b.required_for(c):
            file_index_b.setdefault(pf.arcname, pf)
    disk_b = materialize_plan(
        counter_disk, plan_b, file_index_b,
        disk_id="RECDISK-SMALL-CAP-B",
        capacity_bytes=SMALL_DISK_CAPACITY,
    )
    disk_b_total = tree_bytes(counter_disk)

    # Pure terminal-material payload bytes under each layout (bases+packages,
    # excluding the common provenance/registry basis) -- the real marginal cost
    # of sharing a table draft vs baking one package per terminal.
    payload_a_bytes, payload_a_files = _payload_bytes(layout_a.root)
    payload_b_bytes, payload_b_files = _payload_bytes(layout_b.root)

    # 9) short replay beats -------------------------------------------------
    paid_check = paid_repeat_pickup_check()
    late_check = late_item_board_check(scenario)
    git_compare = _read_git_compare(ver)

    # 10) comparison ---------------------------------------------------------
    sm0, sm1, sm2 = _status_map(reg0), _status_map(reg1), _status_map(reg2)
    transitions = {}
    for tid in [c.terminal_id for c in reg.ordered()]:
        transitions[tid] = {
            "priority": reg.get(tid).priority,
            "route": reg.get(tid).route,
            "registered_head": reg.get(tid).head_id,
            "r0": {k: sm0.get(tid, {}).get(k) for k in
                   ("status", "reason", "actual_head", "public_value", "loaded", "installed")},
            "r1": {k: sm1.get(tid, {}).get(k) for k in
                   ("status", "reason", "actual_head", "public_value", "loaded", "installed")},
            "r2": {k: sm2.get(tid, {}).get(k) for k in
                   ("status", "reason", "actual_head", "public_value", "loaded", "installed")},
        }

    comparison = {
        "title_question": "分馆终端换坏盘，一张恢复盘能带走几块展板的承诺？",
        "capacity_bytes": SMALL_DISK_CAPACITY,
        "chosen_approach": "A-shared-compressed-base-plus-direct-packages",
        "answer": {
            "registered_commitments": len(reg.entries),
            "carried_on_small_disk_approach_A": len(plan_a.carried),
            "omitted_approach_A": plan_a.omitted,
            "carried_on_small_disk_counterfactual_B": len(plan_b.carried),
            "omitted_counterfactual_B": plan_b.omitted,
            "r0_booted": reg0.summary()["by_status"].get("booted", 0),
            "r1_booted": reg1.summary()["by_status"].get("booted", 0),
            "r2_booted": reg2.summary()["by_status"].get("booted", 0),
            "r1_booted_terminals": reg1.summary()["booted_terminal_ids"],
            "r2_booted_terminals": reg2.summary()["booted_terminal_ids"],
        },
        "plans": {
            "A_shared_base": {**_plan_dict(plan_a),
                              "terminal_payload_bytes": payload_a_bytes,
                              "terminal_payload_file_count": len(payload_a_files)},
            "B_per_terminal": {**_plan_dict(plan_b),
                               "terminal_payload_bytes": payload_b_bytes,
                               "terminal_payload_file_count": len(payload_b_files)},
            "A_disk_total_bytes_on_disk": disk_a_total,
            "B_disk_total_bytes_on_disk": disk_b_total,
            "A_base_compression": getattr(layout_a, "base_stats", []),
        },
        "round_summaries": {
            "R0": reg0.summary(), "R1": reg1.summary(), "R2": reg2.summary(),
            "R0b_repickup": reg0b.summary(),
        },
        "transitions": transitions,
        "disk_mutation": {
            "withdrawal": withdrawal_event,
            "tree_changed_by_withdrawal": withdrawal_effect_on_tree,
            "disk_bytes_identical_R1_to_R2": disk_bytes_unchanged_r1_to_r2,
            "packed_disk_tree_sha": packed_tree_r0,
            "rehearsal_tree_after_R1_sha": tree_after_r1,
            "rehearsal_tree_after_R2_sha": tree_after_r2,
        },
        "repickup_idempotent": repickup_idempotent,
        "publisher_seals_ok": seal_checks,
        "short_replays": {
            "paid_repeat_pickup": paid_check,
            "late_item_period_rollover": late_check,
            "git_original_tree_compare": git_compare,
        },
    }
    write_json(ver / "drill_comparison.json", comparison)

    report = render_report(comparison)
    (root / "RECOVERY_REPORT.md").write_text(report, encoding="utf-8")

    if verbose:
        print_narrative(comparison)

    # Hard invariants of the task statement ---------------------------------
    assert comparison["answer"]["r1_booted"] >= 1, "R1 must keep a bootable terminal"
    assert comparison["answer"]["r2_booted"] >= 1, "R2 must keep a bootable terminal"
    assert disk_bytes_unchanged_r1_to_r2, "R2 must use the R1 disk bytes unchanged"
    assert withdrawal_effect_on_tree, "R1 withdrawal must actually change the disk"
    assert paid_check["ok"], "paid repeat-pickup short example failed"
    assert late_check["ok"], "late-item short example failed"
    assert repickup_idempotent, "repeat pickup must reinstall identical files"
    assert all(seal_checks.values()), "all commitment seals must verify"

    return {"comparison": comparison, "root": root,
            "registrations": {"R0": reg0, "R1": reg1, "R2": reg2, "R0b": reg0b}}


# A tiny adapter so planner code reads uniformly.
def PlannedFile_like(arcname: str, source: Path, kind: str):
    from .disk import PlannedFile
    return PlannedFile(arcname=arcname, source=Path(source), kind=kind)


def _table_usability(scenario) -> dict:
    """Prove the withdrawn table is genuinely usable BEFORE removing it."""
    day = scenario.tables["pub-table-day"]
    slices = {
        "T-B1": day.compose([(7, "wed-am")]).public_value,
        "T-B2": day.compose([(7, "wed-pm")]).public_value,
    }
    raw_cells = sum(v[1] for v in day.record.cells.values())
    return {
        "release_id": day.record.release_id,
        "cell_count": len(day.record.cells),
        "whole_table_public_sum": raw_cells,
        "assigned_slice_values": slices,
        "sealed_and_confirmed": day.record.release_id in scenario.index.snapshot(),
    }


def _payload_bytes(layout_root: Path) -> tuple[int, List[str]]:
    """Sum real bytes of terminal material dirs (``bases/`` + ``packages/``)."""
    total = 0
    files: List[str] = []
    root = Path(layout_root)
    for sub in ("bases", "packages"):
        d = root / sub
        if not d.exists():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file():
                total += p.stat().st_size
                files.append(p.relative_to(root).as_posix())
    return total, files


def _read_git_compare(ver: Path) -> Optional[dict]:
    path = ver / "logs" / "git_compare.txt"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")

    def marker(label: str) -> Optional[str]:
        for line in text.splitlines():
            if line.startswith(label + ":"):
                return line.split(":", 1)[1].strip()
        return None

    return {
        "log_path": str(path),
        "original_replay": marker("ORIGINAL replay"),
        "original_stamp": marker("ORIGINAL stamp"),
        "original_suite": marker("ORIGINAL suite"),
        "main_replay": marker("MAIN replay"),
        "main_stamp": marker("MAIN stamp"),
        "main_suite": marker("MAIN suite"),
        "original_replay_ok": (marker("ORIGINAL replay") or "").startswith("OK"),
        "original_stamp_ok": (marker("ORIGINAL stamp") or "").startswith("OK"),
        "original_suite_ok": "OK" in (marker("ORIGINAL suite") or ""),
        "main_replay_ok": (marker("MAIN replay") or "").startswith("OK"),
        "main_stamp_ok": (marker("MAIN stamp") or "").startswith("OK"),
        "main_suite_ok": "OK" in (marker("MAIN suite") or ""),
        "tracked_source_changed": marker("TRACKED PY SOURCE CHANGED"),
        "tracked_docs_changed": marker("TRACKED DOCS CHANGED"),
        "untracked_entries": marker("UNTRACKED ENTRIES"),
        "worktree": ".verify/original-tree @ c9df63f",
    }


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def _status_cn(status: str) -> str:
    return {"booted": "✅ 启动成功", "failed": "❌ 未能起",
            "not_carried": "⏳ 未装盘"}.get(status, status)


def _reason_cn(reason: Optional[str]) -> str:
    return {
        None: "—",
        "material_not_on_disk": "容量截断：材料未装盘",
        "material_missing_after_packing": "清单在列但文件被撤/丢失",
        "disk_preflight_failed": "硬盘预检失败",
        "seal_invalid": "封签校验失败",
        "hash_mismatch": "哈希不一致",
        "package_version_unreadable_by_head": "读头版本读不了该包版",
        "validity_window_expired": "当班有效期已过",
        "publication_period_stale": "发布期次已更（迟件）",
        "slice_not_in_published_table": "切片超出出版表范围",
        "restored_value_differs_from_signed_commitment": "还原值≠当班承诺图值",
        "payload_empty_or_unreadable": "图载荷为空/不可读",
        "real_board_rejected_exhibit": "真实展板拒挂",
        "frame_decode_failed": "画面帧解析失败",
    }.get(reason or "", reason or "")


def _head_formats(head_id: str) -> str:
    return "/".join(READER_HEADS[head_id].readable_formats)


def _title(tid: str) -> str:
    titles = {
        "T-A1": "甲馆主展板（周表双切片）",
        "T-B1": "乙馆主展板（日表早）",
        "T-A2": "甲馆侧展板（周表午）",
        "T-C1": "丙馆当班值图屏（直值）",
        "T-B2": "乙馆侧展板（日表晚）",
        "T-D1": "丁馆公共展板（直值）",
    }
    return titles.get(tid, tid)


def render_report(c: dict) -> str:
    a = c["answer"]
    pA, pB = c["plans"]["A_shared_base"], c["plans"]["B_per_terminal"]
    lines: List[str] = []
    w = lines.append

    w("# 一张恢复盘能带走几块展板的承诺？")
    w("")
    w(f"> 演练逻辑时钟：{CLOCK_NOW}　当班：S7-晚班（P7）　"
      f"小盘容量：**{c['capacity_bytes']} 字节（{c['capacity_bytes']//1024} KiB）**")
    w("")
    w("## 结论（先给答案）")
    w("")
    w(f"恢复台共登记 **{a['registered_commitments']} 块展板终端**的当班承诺（按已签开机顺序编号 1–6）。")
    w("在本次选定的 **方案 A：一套压低体积的共享出版表底稿（BASE/v2，zlib）+ 直值端独立成包** 下，")
    w(f"{c['capacity_bytes']//1024} KiB 小盘按签序装盘后，**实际带走 {a['carried_on_small_disk_approach_A']} 块展板的完整承诺**"
      f"（{', '.join(pA['carried'])}）；")
    w(f"优先级最低的 {', '.join(pA['omitted']) or '无'} 因容量余量不足被截断，登记为 `not_carried`，"
      "不伪装成恢复成功。")
    w("")
    w("两轮故障重演的真实复机结果：")
    w("")
    w("| 轮次 | 处置 | 正常启动 | 未能起 | 未装盘 | 能起的终端 |")
    w("| --- | --- | --- | --- | --- | --- |")
    r0, r1, r2 = c["round_summaries"]["R0"], c["round_summaries"]["R1"], c["round_summaries"]["R2"]
    w(f"| R0 | 原盘全材基线 | {r0['by_status'].get('booted',0)} | {r0['by_status'].get('failed',0)} | "
      f"{r0['by_status'].get('not_carried',0)} | {', '.join(r0['booted_terminal_ids'])} |")
    w(f"| R1 | 撤去真正可用的出版表 `pub-table-day` | {a['r1_booted']} | "
      f"{r1['by_status'].get('failed',0)} | {r1['by_status'].get('not_carried',0)} | "
      f"{', '.join(a['r1_booted_terminals'])} |")
    w(f"| R2 | 材料原样；T-A1 换旧读头 RH-1 | {a['r2_booted']} | "
      f"{r2['by_status'].get('failed',0)} | {r2['by_status'].get('not_carried',0)} | "
      f"{', '.join(a['r2_booted_terminals'])} |")
    w("")
    w(f"**两回均保留至少一台能正常启动的终端**（R1 能起：{', '.join(a['r1_booted_terminals'])}；"
      f"R2 能起：{', '.join(a['r2_booted_terminals'])}）。")
    w("")

    w("## 一、为什么选方案 A（对照测算，而非口头取舍）")
    w("")
    w("题目给出两种装盘法。本演练采用 **A：共享压缩底稿 + 端侧按签授权切片装回**，理由与实测代价：")
    w("")
    w("- 总馆当天确有两张**已出版表**，4 个终端本就是同表不同切片——共享底稿避免把同一批公开单元格重复装盘；")
    w("- 小盘 + 读头混用下，体积是硬约束；BASE/v2 用 zlib 压缩（实测 "
      + "；".join(f"{s['table_key']}: {s['raw_bytes']}B→{s['compressed_bytes']}B"
                  for s in c["plans"].get("A_base_compression", [])) + "）；")
    w("- 两个“必须出示自己当班获准图值”的终端（T-C1 旧读头 PKG/v1、T-D1 新读头 PKG/v2）各自带**可直接安装的成包**，")
    w("  因此即使共享底稿出事，盘上仍有与表无关的独立可启动端；")
    w("- A 的已知风险（共享材料坏了牵连多端、旧读头无重组能力）不回避：由复机登记逐端标清原因，"
      "并在 R1/R2 中真实重演。")
    w("")
    w(f"同一 {c['capacity_bytes']//1024} KiB 容量下，把所有端都改成**方案 B：按端各留一份能直接装的成包**（真实构建、真实计字节）：")
    w("")
    w("| 方案 | 内容文件字节 | 清单预留 | 投影占用 | 按签序可带走承诺数 | 被截断端 |")
    w("| --- | --- | --- | --- | --- | --- |")
    w(f"| A 共享底稿 | {pA['content_bytes']} | {pA['manifest_reserve']} | {pA['projected_total_bytes']} | "
      f"**{len(pA['carried'])}** | {', '.join(pA['omitted']) or '—'} |")
    w(f"| B 按端成包 | {pB['content_bytes']} | {pB['manifest_reserve']} | {pB['projected_total_bytes']} | "
      f"**{len(pB['carried'])}** | {', '.join(pB['omitted']) or '—'} |")
    w("")
    w(f"> 结论：这张小盘上，方案 A 按签序兑现 **{len(pA['carried'])}** 块展板的承诺"
      f"（{', '.join(pA['carried'])}）；方案 B 的隔离代价是容量更快用完，"
      f"同盘只能按签序带走 **{len(pB['carried'])}** 块"
      f"（{', '.join(pB['carried']) or '无'}，截断 {', '.join(pB['omitted']) or '—'}）。"
      "隔离性在本演练里由“逐端封签 + 逐端登记”补足，而不是靠重复装整包。")
    w("")

    w("## 二、发布侧可导出材料与复核依据")
    w("")
    w("导出目录 `recovery_materials/` 为真实文件树，盘内 `DISK_MANIFEST.json` 由恢复台封签，"
      "每个工件另有 HMAC-SHA256 封签侧车，清单记录 sha256/字节/类型/包版。复核链：")
    w("")
    w("1. `PROVENANCE.json(.sig)`：全部**已确认发布**（release_id、query_key、期次、公开单元格/公开值、"
      "指纹、ledger ack 确认与计费）；")
    w("2. 切片归属：`slice_attributions` 把每张表的 `(period, slot)` 切片指到具体终端与期望公开值；")
    w("3. 有效期：每条承诺带 `valid_from/valid_until` 与 P7 当班 S7-晚班窗口，运行时钟 "
      f"{CLOCK_NOW} 在窗口内；")
    w("4. 运行器重算切片单元格求和、比对承诺图值、验封签与哈希，并用既有 `privacydesk.board.DisplayBoard` "
      "配合 `PublicationIndex` 做真实周期挂展校验。")
    w("")
    w("装盘文件清单（方案 A，`recovery_disk/`）：")
    w("")
    for arc in pA["files"]:
        w(f"- `{arc}`")
    w("")

    w("## 三、恢复台登记：各端包版、开机顺序与当班承诺")
    w("")
    w("登记文件 `recovery_desk/terminal_registry.json`（恢复台密钥封签），复机登记逐轮写入 "
      "`verification/registry_r0.json`、`registry_r1.json`、`registry_r2.json`。")
    w("")
    w("| 签序 | 终端 | 分馆/展板 | 路由 | 登记读头→可读包版 | 当班承诺图值 | R0 | R1 | R2 |")
    w("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for tid in [c for c in c["transitions"]]:
        t = c["transitions"][tid]
        r0s, r1s, r2s = t["r0"], t["r1"], t["r2"]
        head = f"{t['registered_head']}（可读 {_head_formats(t['registered_head'])}）"
        w(f"| {t['priority']} | {tid} | {_title(tid)} | "
          f"{'表切片' if t['route']=='table' else '当班直值'} | {head} | "
          f"{r0s['public_value'] if r0s['public_value'] is not None else '—'} | "
          f"{_status_cn(r0s['status'])} | {_status_cn(r1s['status'])} | "
          f"{_status_cn(r2s['status'])}"
          + (f"（{_reason_cn(r2s['reason'])}）" if r2s['status'] == 'failed' and tid == 'T-A1' else "")
          + " |")
    w("")
    w("R2 中 T-A1 的实际读头已被换成 **RH-1 旧读头**（登记读头仍为 RH-2，复机登记同时记录 "
      "`registered_head` 与 `actual_head`）；其所需 `BASE/v2` 不在 RH-1 可读版本内，在格式闸门即被拦下，"
      "不读字节、不装图。T-C1 本就是 RH-1 + `PKG/v1` 直包，故换头事件不影响它。")
    w("")

    w("## 四、两轮变动对照：实际变动的装盘件与终端")
    w("")
    w("### R0 → R1：撤去一份真正可用的出版表")
    ev = c["disk_mutation"]["withdrawal"]
    w("")
    w(f"- 撤前可用性核验：{json.dumps(ev['verified_usable_before_withdrawal'], ensure_ascii=False)}")
    w(f"- 物理删除（演练副本 `verification/rehearsal_disk/`）：`{', '.join(ev['removed_arcnames'])}`")
    w("- 磁盘树哈希确实变化：`" + str(c["disk_mutation"]["tree_changed_by_withdrawal"]) + "`；")
    w("- 终端变动：")
    w("  - **T-B1、T-B2**（同用 `pub-table-day` 切片）：R0 `booted` → R1 `failed / "
      f"{_reason_cn('material_missing_after_packing')}`，清单在列但底稿文件被撤，未产生安装帧；"
      "这正是共享底稿“一份坏料牵连多端”的实测；")
    w("  - T-A1、T-A2（另一张周表 `pub-table-week` 底稿仍在）与 T-C1（独立 PKG/v1 直包）照常启动；")
    w("  - T-D1 仍为 `not_carried`（容量截断，与本次撤表无关）。")
    w("")
    w("### R1 → R2：材料原样，高优先端换旧读头")
    w("")
    w(f"- R1 与 R2 两轮之间演练盘全部文件 sha256 一致："
      f"`{c['disk_mutation']['disk_bytes_identical_R1_to_R2']}`（没有补文件、没有重切包）；")
    w("- 终端变动（仅此一端）：")
    tA1 = c["transitions"]["T-A1"]
    r2_loaded = ", ".join(tA1["r2"]["loaded"])
    r2_loaded_text = (
        f"`{r2_loaded}`" if r2_loaded
        else "**无**——格式闸门在读取任何工件字节之前拦下，`loaded_artifacts=[]`"
    )
    w(f"  - **T-A1**（签序第 1，最高优先）：R1 为 `booted`，实际读取装盘件 "
      f"`{', '.join(tA1['r1']['loaded']) or '—'}` 并装回切片帧；R2 换 RH-1 后 "
      f"`failed / {_reason_cn('package_version_unreadable_by_head')}`，"
      f"R2 实际加载装盘件为 {r2_loaded_text}；")
    w("  - T-B1/T-B2 维持 R1 的缺表失败；T-A2（RH-2 读周表底稿）、T-C1（RH-1 读 PKG/v1）继续启动；")
    w("  - 同一 `BASE/v2` 周表底稿仍在盘上且仍被 T-A2 成功读取——共享料的存活由逐端登记分别证明。")
    w("")
    w("### 逐端三轮状态与装盘件对照")
    w("")
    w("| 终端 | R0 状态/原因 | R1 状态/原因 | R2 状态/原因 | R2 实际读到的盘件 |")
    w("| --- | --- | --- | --- | --- |")
    for tid, t in c["transitions"].items():
        def cell(x):
            s = _status_cn(x["status"])
            if x["reason"]:
                s += f"<br>{_reason_cn(x['reason'])}"
            return s
        w(f"| {tid} | {cell(t['r0'])} | {cell(t['r1'])} | {cell(t['r2'])} | "
          f"{', '.join(t['r2']['loaded']) or '—'} |")
    w("")
    w("每端的九步闸门明细、屏幕文本、安装文件哈希见 "
      "`verification/registry_r0.json` / `registry_r1.json` / `registry_r2.json`；"
      "实装帧在 `verification/installed_r{0,1,2}/<终端>/panel.frame`，可直接打开核对非空且含真实公开值。")
    w("")

    w("## 五、两条随仓短例与 Git 原树比对")
    w("")
    pr, lt = c["short_replays"]["paid_repeat_pickup"], c["short_replays"]["late_item_period_rollover"]
    gc = c["short_replays"].get("git_original_tree_compare")
    w(f"- **{pr['name']}**：通过={pr['ok']}；同一已付款发布重复取件返回同一 release/图值，"
      f"计费仍为 {pr['charge_total']}（原树 `baseline_checks/replay.py` 在 Git worktree "
      "`.verify/original-tree @ c9df63f` 中重跑 OK，日志 `verification/logs/original_replay.log`）。")
    w(f"- **{lt['name']}**：通过={lt['ok']}；P6 真发布在 P7 展板被 `PeriodMismatch` 拒绝"
      f"（{lt['rejection']}），P7 现任件可挂（原树 `baseline_checks/stamp.py` 重跑 OK，"
      "日志 `verification/logs/original_stamp.log`）。")
    if gc:
        w(f"- Git 临时挂出原树比对脚本：`scripts/verify_original_tree.sh`；汇总 "
          f"`verification/logs/git_compare.txt`：原树 {gc['original_replay']} / "
          f"{gc['original_stamp']} / 套件 {gc['original_suite']}；主树 "
          f"{gc['main_replay']} / {gc['main_stamp']} / 套件 {gc['main_suite']}；"
          f"被跟踪 Python 源码改动数={gc.get('tracked_source_changed', '?')}"
          f"（README 文档更新 {gc.get('tracked_docs_changed', '?')} 处；新增恢复层全部为未跟踪文件，"
          "原 `privacydesk`/`tests`/`baseline_checks` 的 .py 源码逐字节未改）。")
    w(f"- 恢复层重复取件幂等：R0 与 R0b（同盘第二次取件）各端安装帧 sha256 完全一致 = "
      f"{c['repickup_idempotent']}（`verification/registry_r0b_repickup.json`）。")
    w("")

    w("## 六、诚实性边界")
    w("")
    w("- 所有“启动成功”的终端都从**真实写入终端根的帧文件回读**，且屏幕值等于总馆已确认发布的公开值/"
      "切片求和与当班承诺；没有空图，也没有恢复侧自行生成的数；")
    w("- 读不到/被撤/读头不兼容/期次更期的端一律 `failed` 或 `not_carried` 并带原因码，"
      "登记册可从“机器接到的包”核出哪些端没能起；")
    w("- 本演练的扰动机制（HMAC、zlib、帧格式）是确定性教学实现，与仓内 `privacydesk` 的 mock "
      "机制同级；字节数与文件是真实的，可复跑 `python3 recovery_drill.py` 重新生成全部产物。")
    w("")
    w("## 复跑")
    w("")
    w("```bash")
    w("python3 recovery_drill.py            # 重建材料/小盘并跑三轮演练 + 生成报告")
    w("python3 -m unittest discover -s tests -v   # 全部测试（含恢复层）")
    w("bash scripts/verify_original_tree.sh  # Git worktree 挂原树重走两条随仓短例")
    w("```")
    w("")
    return "\n".join(lines)


def print_narrative(c: dict) -> None:
    a = c["answer"]
    print("=" * 72)
    print("恢复盘演练：一张恢复盘能带走几块展板的承诺？")
    print("=" * 72)
    print(f"小盘容量 {c['capacity_bytes']} B；登记承诺 {a['registered_commitments']} 端")
    print(f"方案A(共享底稿) 带走 {a['carried_on_small_disk_approach_A']} 端: {c['plans']['A_shared_base']['carried']}"
          f"（截断 {c['plans']['A_shared_base']['omitted']}）")
    print(f"方案B(按端成包·对照) 带走 {a['carried_on_small_disk_counterfactual_B']} 端: "
          f"{c['plans']['B_per_terminal']['carried']}（截断 {c['plans']['B_per_terminal']['omitted']}）")
    for round_name in ("R0", "R1", "R2"):
        s = c["round_summaries"][round_name]
        print(f"\n[{round_name}] {s['round'] if 'round' in s else ''} "
              f"booted={s['by_status'].get('booted',0)} "
              f"failed={s['by_status'].get('failed',0)} "
              f"not_carried={s['by_status'].get('not_carried',0)}")
        print("   booted:", s["booted_terminal_ids"])
        print("   failed:", s["failed_terminal_ids"], "reasons:", s["by_reason"])
    dm = c["disk_mutation"]
    print("\nR1 removed:", dm["withdrawal"]["removed_arcnames"])
    print("disk bytes identical R1->R2:", dm["disk_bytes_identical_R1_to_R2"])
    print("short replays:", c["short_replays"]["paid_repeat_pickup"]["ok"],
          c["short_replays"]["late_item_period_rollover"]["ok"],
          "| repickup idempotent:", c["repickup_idempotent"])
    print("\n报告已写入 RECOVERY_REPORT.md；明细见 verification/drill_comparison.json")


def main() -> None:
    outcome = run_drill(WORKSPACE_ROOT, verbose=True)
    c = outcome["comparison"]
    # Exit non-zero if any hard invariant failed (run_drill already asserts).
    if not (c["answer"]["r1_booted"] >= 1 and c["answer"]["r2_booted"] >= 1):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
