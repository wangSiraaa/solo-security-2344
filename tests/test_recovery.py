"""Tests for the branch recovery-disk layer.

These tests pin every promise in the task brief:

* publishing-side exports are real sealed files whose publication fingerprints
  and slice sums can be re-checked from the export basis;
* the small disk is packed in signed boot order under a real byte cap, and the
  per-terminal layout fits strictly fewer commitments;
* the two-incident rehearsal (withdraw a usable table, then swap the
  high-priority terminal to an old head) produces the exact registry deltas,
  while each round keeps at least one terminal booting;
* tampering / bad heads / stale periods / value mismatches are marked with
  explicit reasons and never reported as recovery success;
* the two repo-shipped short examples still run as scripts.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from privacydesk.board import DisplayBoard, PeriodMismatch, PublicationIndex
from privacydesk.core import Exhibit, _fingerprint

from recoverydesk.canon import (
    PUBLISH_SIGNER,
    Signer,
    canonical_bytes,
    write_json,
    write_seal_sidecar,
)
from recoverydesk.disk import (
    DiskFull,
    DiskImage,
    PlannedFile,
    materialize_plan,
    plan_packaging,
    preflight_disk,
    tree_bytes,
)
from recoverydesk.drill import (
    late_item_board_check,
    paid_repeat_pickup_check,
    run_drill,
)
from recoverydesk.frame import FRAME_MAGIC, PanelFrame, render_frame
from recoverydesk.models import (
    REASON_COMMITMENT_MISMATCH,
    REASON_FORMAT_UNREADABLE,
    REASON_HASH_MISMATCH,
    REASON_MATERIAL_MISSING,
    REASON_PERIOD_STALE,
    STATUS_BOOTED,
    STATUS_FAILED,
    STATUS_NOT_CARRIED,
    Validity,
)
from recoverydesk.publisher import (
    export_per_terminal_materials,
    export_shared_base_materials,
    _write_direct_package,
)
from recoverydesk.registry import RecoveryDeskRegistry
from recoverydesk.runner import RecoveryRunner
from recoverydesk.scenario import (
    CLOCK_NOW,
    SMALL_DISK_CAPACITY,
    build_scenario,
)


def build_packed_world(tmp: Path):
    """Scenario + sealed export + desk registry + packed small A-disk."""
    scenario = build_scenario()
    mat = tmp / "materials"
    desk = tmp / "desk"
    disk = tmp / "disk"
    layout = export_shared_base_materials(scenario, mat)
    registry = RecoveryDeskRegistry.from_commitments(
        "recovery-desk-01", "2026-12-06T20:40:00+08:00",
        scenario.signed_commitments,
    )
    registry.save(desk / "terminal_registry.json")
    registry = RecoveryDeskRegistry.load(desk / "terminal_registry.json")

    globals_files = layout.global_files() + [
        PlannedFile("registry/terminal_registry.json",
                    desk / "terminal_registry.json", "registry"),
        PlannedFile("registry/terminal_registry.json.sig",
                    desk / "terminal_registry.json.sig", "registry"),
    ]
    plan = plan_packaging(
        strategy="shared-base",
        capacity_bytes=SMALL_DISK_CAPACITY,
        ordered=registry.ordered(),
        required_for=layout.required_for,
        global_files=globals_files,
    )
    index = {pf.arcname: pf for pf in globals_files}
    for c in registry.ordered():
        for pf in layout.required_for(c):
            index.setdefault(pf.arcname, pf)
    materialize_plan(disk, plan, index, disk_id="test-disk",
                     capacity_bytes=SMALL_DISK_CAPACITY)
    return scenario, registry, disk, plan, layout


def run_round(disk: Path, registry: RecoveryDeskRegistry, tmp: Path,
              label: str, overrides=None, clock: str = CLOCK_NOW):
    runner = RecoveryRunner(
        disk, registry, clock=clock,
        install_root=tmp / "installed" / label,
        run_id=f"run-{label}", round_label=label,
        created_at="2026-12-06T21:00:00+08:00",
        head_overrides=overrides or {},
    )
    return runner.run()


def result_map(registration):
    return {r.terminal_id: r for r in registration.results}


class CanonAndFrameTests(unittest.TestCase):
    def test_canonical_bytes_are_deterministic(self):
        a = canonical_bytes({"b": 1, "a": [1, 2, {"c": 3}]})
        b = canonical_bytes({"a": [1, 2, {"c": 3}], "b": 1})
        self.assertEqual(a, b)

    def test_seal_verifies_and_tamper_is_rejected(self):
        signer = Signer("k", "secret")
        seal = signer.seal_bytes(b"hello")
        self.assertTrue(signer.verify_bytes(b"hello", seal))
        self.assertFalse(signer.verify_bytes(b"hell0", seal))
        other = Signer("other", "secret")
        self.assertFalse(other.verify_bytes(b"hello", seal))

    def test_frame_roundtrip_and_render_is_non_empty(self):
        frame = render_frame(
            terminal_id="T-X", shift_id="S7", period=7, title="测试屏",
            exhibit_id="ex-1", lineage="rel-1", value=5,
            slots=[(7, "s1")], cells=[(7, "s1", 5)],
        )
        raw = frame.encode()
        self.assertTrue(raw.startswith(FRAME_MAGIC.encode()))
        back = PanelFrame.decode(raw)
        self.assertEqual(back.value, 5)
        self.assertEqual(back.cells, ((7, "s1", 5),))
        self.assertIn("VALUE = 5", back.screen_text())
        self.assertEqual(back.hash(), frame.hash())


class PublishingExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_tree_is_real_and_provenance_seal_valid(self):
        scenario = build_scenario()
        out = self.tmp / "materials"
        layout = export_shared_base_materials(scenario, out)
        self.assertTrue((out / "PROVENANCE.json").exists())
        self.assertTrue((out / "PROVENANCE.json.sig").exists())
        prov_raw = (out / "PROVENANCE.json").read_bytes()
        from recoverydesk.canon import read_seal_sidecar
        seal = read_seal_sidecar(out / "PROVENANCE.json")
        self.assertTrue(PUBLISH_SIGNER.verify_bytes(prov_raw, seal))
        # two compressed shared bases + the two direct packages
        self.assertEqual(len(list((out / "bases").glob("*.base.zlb"))), 2)
        self.assertEqual(len(list((out / "packages").glob("*.pkg.json"))), 2)
        self.assertEqual(layout.strategy, "shared-base")

    def test_every_publication_fingerprint_recomputes_from_export_basis(self):
        scenario = build_scenario()
        out = self.tmp / "materials"
        export_shared_base_materials(scenario, out)
        prov = json.loads((out / "PROVENANCE.json").read_text("utf-8"))
        for pub in prov["confirmed_publications"]:
            if pub["kind"] == "published-table":
                evidence = ":".join(
                    f"{p}:{s}={pert}" for p, s, pert, _public in sorted(pub["cells"])
                )
                public_total = sum(public for _p, _s, _pert, public in pub["cells"])
                self.assertEqual(public_total, pub["public_value"])
            else:
                evidence = str(pub["perturbation"])
                public_total = pub["public_value"]
            recomputed = _fingerprint(pub["salt"], pub["query_key"], evidence, public_total)
            self.assertEqual(recomputed, pub["release_id"],
                             f"fingerprint mismatch for {pub['query_key']}")

    def test_slice_attributions_match_table_cells(self):
        scenario = build_scenario()
        out = self.tmp / "materials"
        export_shared_base_materials(scenario, out)
        prov = json.loads((out / "PROVENANCE.json").read_text("utf-8"))
        cell_index = {}
        for pub in prov["confirmed_publications"]:
            if pub["kind"] == "published-table":
                for p, s, _pert, public in pub["cells"]:
                    cell_index[(pub["release_id"], p, s)] = public
        for attr in prov["slice_attributions"]:
            total = sum(cell_index[(attr["table_release_id"], p, s)]
                        for p, s in attr["slots"])
            self.assertEqual(total, attr["expected_value"])

    def test_registry_roundtrip_and_all_commitment_seals(self):
        scenario = build_scenario()
        desk = self.tmp / "desk"
        registry = RecoveryDeskRegistry.from_commitments(
            "recovery-desk-01", "2026-12-06T20:40:00+08:00",
            scenario.signed_commitments,
        )
        path = registry.save(desk / "terminal_registry.json")
        loaded = RecoveryDeskRegistry.load(path)
        self.assertEqual(
            loaded.activation_order,
            ["T-A1", "T-B1", "T-A2", "T-C1", "T-B2", "T-D1"],
        )
        self.assertTrue(all(loaded.verify_publisher_seals().values()))


class PackingPlanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_small_disk_packs_five_of_six_in_signed_order(self):
        scenario, registry, disk, plan, _layout = build_packed_world(self.tmp)
        self.assertEqual(
            plan.carried, ["T-A1", "T-B1", "T-A2", "T-C1", "T-B2"],
        )
        self.assertEqual(plan.omitted, ["T-D1"])
        self.assertLessEqual(tree_bytes(disk), SMALL_DISK_CAPACITY)
        preflight = preflight_disk(disk)
        self.assertTrue(preflight["manifest_seal_ok"])
        self.assertEqual(preflight["missing"], [])
        self.assertEqual(preflight["hash_mismatches"], [])
        # the lowest-priority direct package never reached the disk
        self.assertFalse((disk / "packages" / "T-D1.pkg.json").exists())
        self.assertTrue((disk / "registry" / "terminal_registry.json").exists())

    def test_per_terminal_layout_fits_fewer_commitments(self):
        scenario = build_scenario()
        mat_b = self.tmp / "materials_b"
        layout_b = export_per_terminal_materials(scenario, mat_b)
        desk = self.tmp / "desk"
        registry = RecoveryDeskRegistry.from_commitments(
            "recovery-desk-01", "2026-12-06T20:40:00+08:00",
            scenario.signed_commitments,
        )
        registry.save(desk / "terminal_registry.json")
        globals_files = layout_b.global_files() + [
            PlannedFile("registry/terminal_registry.json",
                        desk / "terminal_registry.json", "registry"),
            PlannedFile("registry/terminal_registry.json.sig",
                        desk / "terminal_registry.json.sig", "registry"),
        ]
        plan_b = plan_packaging(
            strategy="per-terminal",
            capacity_bytes=SMALL_DISK_CAPACITY,
            ordered=registry.ordered(),
            required_for=layout_b.required_for,
            global_files=globals_files,
        )
        # Recompute A plan for a fair same-cap comparison.
        mat_a = self.tmp / "materials_a"
        layout_a = export_shared_base_materials(scenario, mat_a)
        globals_a = layout_a.global_files() + globals_files[2:]
        plan_a = plan_packaging(
            strategy="shared-base",
            capacity_bytes=SMALL_DISK_CAPACITY,
            ordered=registry.ordered(),
            required_for=layout_a.required_for,
            global_files=globals_a,
        )
        self.assertGreater(len(plan_a.carried), len(plan_b.carried))
        self.assertEqual(plan_b.carried, ["T-A1"])

    def test_disk_enforces_hard_capacity(self):
        disk = DiskImage(self.tmp / "tiny", capacity_bytes=64, disk_id="tiny")
        disk.add_bytes("big.bin", b"x" * 500, kind="frame")
        with self.assertRaises(DiskFull):
            disk.write_manifest()


class DrillRehearsalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_full_drill_two_rounds_and_comparison(self):
        outcome = run_drill(self.root, verbose=False)
        c = outcome["comparison"]
        a = c["answer"]
        self.assertEqual(a["registered_commitments"], 6)
        self.assertEqual(a["carried_on_small_disk_approach_A"], 5)
        self.assertEqual(a["carried_on_small_disk_counterfactual_B"], 1)

        r0 = outcome["registrations"]["R0"]
        r1 = outcome["registrations"]["R1"]
        r2 = outcome["registrations"]["R2"]
        m0, m1, m2 = result_map(r0), result_map(r1), result_map(r2)

        self.assertEqual(
            {t: m0[t].status for t in m0},
            {"T-A1": STATUS_BOOTED, "T-B1": STATUS_BOOTED, "T-A2": STATUS_BOOTED,
             "T-C1": STATUS_BOOTED, "T-B2": STATUS_BOOTED, "T-D1": STATUS_NOT_CARRIED},
        )
        # R1: the withdrawn usable day-table takes T-B1/T-B2 down; 3 survive.
        self.assertEqual(m1["T-B1"].status, STATUS_FAILED)
        self.assertEqual(m1["T-B1"].reason, REASON_MATERIAL_MISSING)
        self.assertEqual(m1["T-B2"].reason, REASON_MATERIAL_MISSING)
        self.assertEqual(
            {t for t, r in m1.items() if r.status == STATUS_BOOTED},
            {"T-A1", "T-A2", "T-C1"},
        )
        self.assertGreaterEqual(a["r1_booted"], 1)

        # R2: materials unchanged; high-priority T-A1 on the old head is gated
        # at the format step and reads no artifact bytes.
        self.assertEqual(m2["T-A1"].status, STATUS_FAILED)
        self.assertEqual(m2["T-A1"].reason, REASON_FORMAT_UNREADABLE)
        self.assertEqual(m2["T-A1"].actual_head, "RH-1")
        self.assertEqual(m2["T-A1"].loaded_artifacts, [])
        self.assertEqual(m2["T-A1"].installed_files, [])
        self.assertTrue(any(s.step == "check_reader_format" and not s.ok
                            for s in m2["T-A1"].steps))
        self.assertEqual(
            {t for t, r in m2.items() if r.status == STATUS_BOOTED},
            {"T-A2", "T-C1"},
        )
        self.assertGreaterEqual(a["r2_booted"], 1)

        # disk evidence
        self.assertTrue(c["disk_mutation"]["tree_changed_by_withdrawal"])
        self.assertTrue(c["disk_mutation"]["disk_bytes_identical_R1_to_R2"])
        self.assertTrue(c["repickup_idempotent"])
        self.assertTrue(c["short_replays"]["paid_repeat_pickup"]["ok"])
        self.assertTrue(c["short_replays"]["late_item_period_rollover"]["ok"])

        # real installed frames exist and carry the signed public values
        scenario = build_scenario()
        for tid in ("T-A1", "T-A2", "T-C1"):
            frame_path = self.root / "verification" / "installed" / "r0" / tid / "panel.frame"
            self.assertTrue(frame_path.exists(), tid)
            frame = PanelFrame.decode(frame_path.read_bytes())
            self.assertEqual(frame.value, scenario.commitment(tid).expected_value)
            self.assertIn(f"VALUE = {frame.value}", frame.screen_text())

        # the report and machine-readable comparison were written
        self.assertTrue((self.root / "RECOVERY_REPORT.md").exists())
        report = (self.root / "RECOVERY_REPORT.md").read_text("utf-8")
        self.assertIn("5 块展板", report)
        self.assertTrue((self.root / "verification" / "drill_comparison.json").exists())


class RunnerGateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.scenario, self.registry, self.disk, _plan, _layout = build_packed_world(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def test_pristine_round_boots_five_in_signed_sequence(self):
        reg = run_round(self.disk, self.registry, self.tmp, "pristine")
        m = result_map(reg)
        booted = [r.terminal_id for r in reg.results if r.status == STATUS_BOOTED]
        self.assertEqual(booted, ["T-A1", "T-B1", "T-A2", "T-C1", "T-B2"])
        self.assertEqual([r.sequence for r in reg.results], [1, 2, 3, 4, 5, 6])
        c1 = m["T-C1"]
        self.assertEqual(c1.actual_head, "RH-1")
        self.assertIsNotNone(c1.screen)
        self.assertIn("T-C1", c1.screen)

    def test_old_head_swap_blocks_high_priority_without_reading(self):
        reg = run_round(self.disk, self.registry, self.tmp, "headswap",
                        overrides={"T-A1": "RH-1"})
        m = result_map(reg)
        self.assertEqual(m["T-A1"].reason, REASON_FORMAT_UNREADABLE)
        self.assertEqual(m["T-A1"].loaded_artifacts, [])
        # the old-head direct terminal still works with its PKG/v1 package
        self.assertEqual(m["T-C1"].status, STATUS_BOOTED)
        # new-head table terminals on the week table still work
        self.assertEqual(m["T-A2"].status, STATUS_BOOTED)

    def test_tampered_frame_is_marked_hash_mismatch_not_success(self):
        bad = self.tmp / "bad_disk"
        shutil.copytree(self.disk, bad)
        frame = bad / "packages" / "T-C1.panel.frame"
        raw = bytearray(frame.read_bytes())
        raw[-1] ^= 0xFF
        frame.write_bytes(bytes(raw))
        reg = run_round(bad, self.registry, self.tmp, "tamper-frame")
        m = result_map(reg)
        self.assertEqual(m["T-C1"].status, STATUS_FAILED)
        self.assertEqual(m["T-C1"].reason, REASON_HASH_MISMATCH)
        self.assertEqual(m["T-A1"].status, STATUS_BOOTED)  # isolation per terminal

    def test_tampered_package_seal_is_rejected(self):
        bad = self.tmp / "bad_disk_seal"
        shutil.copytree(self.disk, bad)
        pkg = bad / "packages" / "T-C1.pkg.json"
        pkg.write_bytes(pkg.read_bytes() + b" ")
        reg = run_round(bad, self.registry, self.tmp, "tamper-seal")
        m = result_map(reg)
        self.assertEqual(m["T-C1"].reason, "seal_invalid")

    def test_value_mismatch_against_registry_commitment_refused(self):
        # The package is genuine, but the desk registry promises a different
        # value for T-C1: recovery must refuse rather than show anything.
        changed_entries = dict(self.registry.entries)
        rc = changed_entries["T-C1"]
        fake_commitment = replace(rc.commitment, expected_value=999)
        changed_entries["T-C1"] = type(rc)(commitment=fake_commitment,
                                          publisher_seal=rc.publisher_seal)
        fake_reg = RecoveryDeskRegistry(
            self.registry.desk_id, self.registry.shift_id,
            self.registry.current_period, self.registry.registered_at,
            entries=changed_entries,
            activation_order=list(self.registry.activation_order),
        )
        reg = run_round(self.disk, fake_reg, self.tmp, "value-mismatch")
        m = result_map(reg)
        self.assertEqual(m["T-C1"].status, STATUS_FAILED)
        self.assertEqual(m["T-C1"].reason, REASON_COMMITMENT_MISMATCH)

    def test_late_period_package_is_refused_by_runner_and_real_board(self):
        scenario = build_scenario()
        late_validity = Validity(
            period=6, shift_id="S6-早班",
            valid_from="2026-12-06T18:00:00+08:00",
            valid_until="2026-12-07T02:00:00+08:00",
        )
        old = scenario.old_record
        late_c = type(scenario.signed_commitments[0][0])(
            terminal_id="T-LATE", branch="旧馆", panel_title="P6迟件屏",
            priority=9, head_id="RH-2", route="direct", validity=late_validity,
            expected_value=old.public_value, fingerprint=old.fingerprint, period=6,
            release_id=old.release_id, query_key="pub-old-p6",
        )
        seal = PUBLISH_SIGNER.seal_object(late_c.to_dict())
        mat = self.tmp / "late_materials"
        mat.mkdir()
        scenario.direct_records["T-LATE"] = old
        _write_direct_package(scenario, late_c, mat, seal)

        disk = DiskImage(self.tmp / "late_disk", capacity_bytes=1 << 20,
                         disk_id="late")
        pkg = mat / "packages" / "T-LATE.pkg.json"
        frame = mat / "packages" / "T-LATE.panel.frame"
        write_seal_sidecar(pkg, PUBLISH_SIGNER)
        sig = mat / "packages" / "T-LATE.pkg.json.sig"
        disk.add_file(PlannedFile("packages/T-LATE.pkg.json", pkg, "package", "PKG/v2"))
        disk.add_file(PlannedFile("packages/T-LATE.pkg.json.sig", sig, "package"))
        disk.add_file(PlannedFile("packages/T-LATE.panel.frame", frame, "frame"))
        disk.write_manifest()

        late_reg = RecoveryDeskRegistry.from_commitments(
            "recovery-desk-01", "2026-12-06T20:40:00+08:00", [(late_c, seal)]
        )
        # The recovery desk is already on period 7 / shift S7 when the P6 late
        # item arrives.
        late_reg.current_period = 7
        late_reg.shift_id = "S7-晚班"
        reg = run_round(disk.root, late_reg, self.tmp, "late")
        m = result_map(reg)
        self.assertEqual(m["T-LATE"].status, STATUS_FAILED)
        self.assertIn(m["T-LATE"].reason, {REASON_PERIOD_STALE, "validity_window_expired"})

        # the same late exhibit is refused by the real privacydesk board
        check = late_item_board_check(scenario)
        self.assertTrue(check["ok"])
        board = DisplayBoard(current_period=7, index=scenario.index)
        with self.assertRaises(PeriodMismatch):
            board.mount(Exhibit.from_record(old))

    def test_counterfactual_b_packages_are_self_contained_slices(self):
        scenario = build_scenario()
        out = self.tmp / "b_full"
        layout_b = export_per_terminal_materials(scenario, out)
        # T-B1's B package bakes its own wed-am slice; no base is needed.
        pkg_path = out / "packages" / "T-B1.pkg.json"
        from recoverydesk.canon import read_seal_sidecar
        self.assertTrue(PUBLISH_SIGNER.verify_bytes(
            pkg_path.read_bytes(), read_seal_sidecar(pkg_path)))
        pkg = json.loads(pkg_path.read_text("utf-8"))
        self.assertEqual(pkg["package_kind"], "table-slice-direct")
        self.assertEqual([(p, s) for p, s, _v in pkg["cells"]], [(7, "wed-am")])
        self.assertEqual(sum(v for _p, _s, v in pkg["cells"]),
                         scenario.commitment("T-B1").expected_value)
        frame = PanelFrame.decode((out / "packages" / "T-B1.panel.frame").read_bytes())
        self.assertEqual(frame.value, scenario.commitment("T-B1").expected_value)
        index = PublicationIndex()
        index.register(pkg["exhibit"]["lineage"], 7)
        board = DisplayBoard(current_period=7, index=index)
        ex = Exhibit(**{**pkg["exhibit"], "slots": [tuple(s) for s in pkg["exhibit"]["slots"]]})
        board.mount(ex)
        self.assertEqual(len(board.exhibits()), 1)


class ShippedShortExampleScriptTests(unittest.TestCase):
    """The two 随仓短例 must keep running from the main tree as scripts."""

    def test_replay_script(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "baseline_checks" / "replay.py")],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK", proc.stdout + proc.stderr)

    def test_stamp_script(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "baseline_checks" / "stamp.py")],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
