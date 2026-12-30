"""Unit and smoke tests for laylark-bench suites, synthetic generators, and hygiene audit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common.gds_verify import gds_digest_and_framing
from common.runner import resolve_laylark_bin
import scripts.audit_repo as audit_repo
from suites.gen_1gib import run as gen_run
from suites.gen_1gib import workloads as gen_workloads
from suites.micro import run as micro_run
from suites.micro import workloads as micro_workloads
from suites.view_gds import make_synth_gds
from suites.view_gds import run as view_run


def _maybe_laylark_bin() -> Path | None:
    try:
        return resolve_laylark_bin(os.environ.get("LAYLARK_BIN"))
    except FileNotFoundError:
        return None


class RepoAuditTests(unittest.TestCase):
    def test_repo_passes_clean_hygiene_audit(self):
        errors = audit_repo.audit_tree(ROOT)
        self.assertEqual(errors, [], f"Audit errors: {errors}")

    def test_audit_catches_injected_leaks_and_binaries(self):
        missing = ROOT / "nonexistent_dir_for_audit_test"
        self.assertTrue(any("does not exist" in e for e in audit_repo.audit_tree(missing)))

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "clean.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
            self.assertEqual(audit_repo.audit_tree(t), [])

            cases = [
                ("bad_win.txt", "path " + "C:" + "\\Users\\example\\work\n", "windows-abs-path"),
                ("bad_win_fwd.txt", "path " + "E:" + "/scratch/data\n", "windows-abs-path"),
                ("bad_posix.txt", "path " + "/" + "home/alice/project\n", "posix-user-path"),
                ("bad_ip.txt", "host " + ".".join(("10", "20", "30", "40")) + "\n", "ipv4-address"),
                ("bad_url.md", "https://" + "github.com/private-user/private-repo\n", "unexpected GitHub URL"),
                ("bad_org_url.md", "https://" + "github.com/layout-lark/secret-repo\n", "unexpected GitHub URL"),
                ("bad_crlf.txt", "a\r\nb\r\n", "CRLF"),
                ("bad_nul.txt", "hello\x00world\n", "NUL byte"),
            ]
            for name, payload, expected in cases:
                p = t / name
                p.write_bytes(payload.encode("utf-8"))
                try:
                    errs = audit_repo.audit_tree(t)
                    self.assertTrue(
                        any(expected in e for e in errs),
                        f"Expected {expected!r} in {errs}",
                    )
                finally:
                    p.unlink()

            for bin_name in ("leak.gds", "Tool.AppImage"):
                bad_bin = t / bin_name
                bad_bin.write_bytes(b"\x00\x06\x00\x02\x02\x58")
                try:
                    errs = audit_repo.audit_tree(t)
                    self.assertTrue(any("forbidden binary" in e for e in errs), errs)
                finally:
                    bad_bin.unlink()


class SyntheticGeneratorsTests(unittest.TestCase):
    def test_pure_python_g2_macro_and_synth_gds_framing(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            macro_path = t / "macro_0.gds"
            gen_workloads._write_macro_gds_pure_python(macro_path, 0, 8)
            info = gds_digest_and_framing(macro_path)
            self.assertTrue(info["valid"], info)
            self.assertTrue(info["header_ok"])
            self.assertTrue(info["endlib_ok"])

            synth_path = t / "synth_tiny.gds"
            stats = make_synth_gds.generate_synthetic_gds(synth_path, blocks=2, tiles_side=12, layers=4)
            self.assertGreater(stats["size_bytes"], 1024)
            s_info = gds_digest_and_framing(synth_path)
            self.assertTrue(s_info["valid"], s_info)


class CliGuardsTests(unittest.TestCase):
    def test_gen_1gib_rejects_unknown_tool_and_nonempty_work_dir(self):
        with self.assertRaises(SystemExit) as ctx:
            gen_run.main(["--tools", "klayou"])
        self.assertNotEqual(ctx.exception.code, 0)

        with self.assertRaises(SystemExit) as ctx2:
            gen_run.main(["--tools", "laylark", "--keep-outputs"])
        self.assertNotEqual(ctx2.exception.code, 0)

        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp) / "work"
            g1_dir = w / "g1"
            g1_dir.mkdir(parents=True)
            sentinel = g1_dir / "keep_me.txt"
            sentinel.write_text("user data\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Refusing to overwrite non-empty directory"):
                gen_run._prep_fresh_dir(g1_dir)
            self.assertTrue(sentinel.is_file())

    def test_micro_rejects_unknown_tool(self):
        with self.assertRaises(SystemExit) as ctx:
            micro_run.main(["--tools", "unknown_tool"])
        self.assertNotEqual(ctx.exception.code, 0)

    def test_view_gds_precision_choices(self):
        for p in ("0", "1", "2", "16", "64", "254"):
            with self.assertRaises(FileNotFoundError):
                view_run.main(["--harness", "missing_harness", "--gds", "missing.gds", "--precision", p])
        with self.assertRaises(SystemExit) as ctx:
            view_run.main(["--harness", "missing_harness", "--gds", "missing.gds", "--precision", "99"])
        self.assertNotEqual(ctx.exception.code, 0)


class LiveLaylarkSmokeTests(unittest.TestCase):
    def test_gen_1gib_mini_smoke_and_c2_determinism(self):
        laylark_bin = _maybe_laylark_bin()
        if laylark_bin is None:
            self.skipTest("laylark binary not found on PATH or LAYLARK_BIN")

        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp) / "work"
            sdir = Path(tmp) / "spill"
            wdir.mkdir()
            sdir.mkdir()

            r1 = gen_run.run_g1(
                work_dir=wdir, spill_dir=sdir, nx=20, ny=20,
                tools=["laylark"], laylark_bin=laylark_bin, python_bin=sys.executable,
                timeout_s=60, check_c2=True, keep_outputs=False,
            )
            self.assertTrue(r1["runs"]["laylark_default_256MiB"]["ok"], r1)
            self.assertTrue(r1["c2_md5_exact_match"], r1)
            self.assertEqual(r1["runs"]["laylark_default_256MiB"]["residual_spill_files"], 0)

            r2 = gen_run.run_g2(
                work_dir=wdir, spill_dir=sdir, count=2, tiles_side=12, pitch_um=100,
                tools=["laylark"], laylark_bin=laylark_bin, python_bin=sys.executable,
                timeout_s=60, check_c2=True, keep_outputs=False,
            )
            self.assertTrue(r2["runs"]["laylark_passthrough_256MiB"]["ok"], r2)
            self.assertTrue(r2["runs"]["laylark_reencode_256MiB"]["ok"], r2)
            self.assertTrue(r2["c2_md5_exact_match"], r2)

            r3 = gen_run.run_g3(
                work_dir=wdir, spill_dir=sdir, n_banks=2,
                tools=["laylark"], laylark_bin=laylark_bin, python_bin=sys.executable,
                timeout_s=60, check_c2=True, keep_outputs=False,
            )
            self.assertTrue(r3["runs"]["laylark_default_256MiB"]["ok"], r3)
            self.assertTrue(r3["c2_md5_exact_match"], r3)

    def test_g3_cross_tool_geometry_equivalence(self):
        laylark_bin = _maybe_laylark_bin()
        if laylark_bin is None:
            self.skipTest("laylark binary not found on PATH or LAYLARK_BIN")
        try:
            import klayout.db as kdb  # type: ignore
        except ImportError:
            self.skipTest("klayout.db not installed")

        available = ["klayout", "klayout_tuned"]
        for opt_tool, mod in (("gdstk", "gdstk"), ("gdsfactory", "gdsfactory")):
            try:
                __import__(mod)
                available.append(opt_tool)
            except ImportError:
                pass

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lyk = t / "g3.lyk"
            worker = t / "g3_worker.py"
            gen_workloads.write_g3_lyk(lyk, 2)
            gen_workloads.write_g3_worker_py(worker)

            lay_gds = t / "g3_laylark.gds"
            p = subprocess.run(
                [str(laylark_bin), "build", str(lyk), "-o", str(lay_gds), "--no-cache", "--force"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p.returncode, 0, p.stderr)

            def _sig(gds_path: Path) -> tuple:
                ly = kdb.Layout()
                ly.read(str(gds_path))
                top = ly.cell("G3_ZERO_REUSE_TOP")
                tb = top.bbox()
                stage0 = ly.cell("STAGE_0")
                sb = stage0.bbox()
                total_shapes = 0
                total_insts = 0
                for ci in range(ly.cells()):
                    c = ly.cell(ci)
                    total_insts += c.child_instances()
                    for li in ly.layer_indices():
                        total_shapes += c.shapes(li).size()
                stage0_rects = {}
                for li in ly.layer_indices():
                    info = ly.get_info(li)
                    boxes = sorted(
                        (s.bbox().left, s.bbox().bottom, s.bbox().right, s.bbox().top)
                        for s in stage0.shapes(li).each()
                    )
                    if boxes:
                        stage0_rects[(info.layer, info.datatype)] = boxes
                return (
                    ly.cells(),
                    total_shapes,
                    total_insts,
                    (tb.left, tb.bottom, tb.right, tb.top),
                    (sb.left, sb.bottom, sb.right, sb.top),
                    stage0_rects,
                )

            ref = _sig(lay_gds)
            for tool in available:
                out_gds = t / f"g3_{tool}.gds"
                p2 = subprocess.run(
                    [sys.executable, str(worker), tool, "2", str(out_gds)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(p2.returncode, 0, f"{tool}: {p2.stderr}")
                self.assertEqual(_sig(out_gds), ref, f"G3 geometry mismatch for {tool}")

    def test_micro_runner_and_real_m4a_spill_verification(self):
        laylark_bin = _maybe_laylark_bin()
        if laylark_bin is None:
            self.skipTest("laylark binary not found on PATH or LAYLARK_BIN")

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            out_json = t / "micro.json"
            rc = micro_run.main([
                "--tools", "laylark",
                "--rounds", "1",
                "--bool-side", "4",
                "--m4-cells", "20",
                "--m4-shapes", "20",
                "--laylark-bin", str(laylark_bin),
                "--out", str(out_json),
            ])
            self.assertEqual(rc, 0)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(data["ok"], data)
            for cid in ("M1", "M2a", "M2b", "M2c", "M3", "M4a", "M4b"):
                entry = data["cases"][cid]["laylark"]
                self.assertTrue(entry["ok"], f"{cid}: {entry}")
                self.assertTrue(entry["gds"]["valid"], f"{cid}: {entry}")

            # Verify default M4a (500x4000 @ 24 MiB) exercises real spill (passes with spill, aborts with --no-spill)
            m4_lyk = t / "m4a_default.lyk"
            m4_lyk.write_text(micro_workloads.make_m4a_lyk(500, 4000), encoding="utf-8", newline="\n")
            sdir = t / "m4a_spill"
            sdir.mkdir()
            gds_ok = t / "m4a_ok.gds"
            p_ok = subprocess.run(
                [
                    str(laylark_bin), "build", str(m4_lyk), "-o", str(gds_ok),
                    "--no-cache", "--force", "--max-steps", "400000000",
                    "--max-memory", str(24 * 1024 * 1024), "--spill-dir", str(sdir),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
            self.assertTrue(gds_digest_and_framing(gds_ok)["valid"])
            self.assertEqual(list(sdir.rglob("*")), [])

            gds_no = t / "m4a_nospill.gds"
            p_no = subprocess.run(
                [
                    str(laylark_bin), "build", str(m4_lyk), "-o", str(gds_no),
                    "--no-cache", "--force", "--max-steps", "400000000",
                    "--max-memory", str(24 * 1024 * 1024), "--no-spill",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_no.returncode, 2, f"Expected --no-spill abort, got rc={p_no.returncode}")


if __name__ == "__main__":
    unittest.main()
