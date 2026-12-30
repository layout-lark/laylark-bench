"""Cross-platform subprocess timing and independent Peak RSS measurement."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Mapping, Sequence


def read_loadavg() -> str:
    """Return Linux /proc/loadavg string when available, else empty string."""
    p = Path("/proc/loadavg")
    try:
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _parse_gnu_time_v(stderr_text: str) -> dict:
    rss_kb = None
    user_s = None
    sys_s = None
    major_pf = None
    for line in stderr_text.splitlines():
        if "Maximum resident set size" in line:
            m = re.search(r":\s*(\d+)", line)
            if m:
                rss_kb = int(m.group(1))
        elif "User time (seconds)" in line:
            m = re.search(r":\s*([0-9.]+)", line)
            if m:
                user_s = float(m.group(1))
        elif "System time (seconds)" in line:
            m = re.search(r":\s*([0-9.]+)", line)
            if m:
                sys_s = float(m.group(1))
        elif "Major (requiring I/O) page faults" in line:
            m = re.search(r":\s*(\d+)", line)
            if m:
                major_pf = int(m.group(1))
    return {
        "exact_rss_mb": round(rss_kb / 1024.0, 2) if rss_kb is not None else None,
        "user_s": user_s,
        "sys_s": sys_s,
        "major_page_faults": major_pf,
    }


def _parse_bsd_time_l(stderr_text: str) -> dict:
    rss_bytes = None
    user_s = None
    sys_s = None
    for line in stderr_text.splitlines():
        if "maximum resident set size" in line.lower():
            m = re.search(r"(\d+)", line)
            if m:
                rss_bytes = int(m.group(1))
        m_ts = re.search(r"([0-9.]+)\s+user\s+([0-9.]+)\s+sys", line)
        if m_ts:
            user_s = float(m_ts.group(1))
            sys_s = float(m_ts.group(2))
    return {
        "exact_rss_mb": round(rss_bytes / (1024.0 * 1024.0), 2) if rss_bytes is not None else None,
        "user_s": user_s,
        "sys_s": sys_s,
        "major_page_faults": None,
    }


def _time_wrapper() -> tuple[list[str], str]:
    sys_name = platform.system()
    time_bin = Path("/usr/bin/time")
    if sys_name == "Linux" and time_bin.is_file():
        return ([str(time_bin), "-v"], "gnu")
    if sys_name == "Darwin" and time_bin.is_file():
        return ([str(time_bin), "-l"], "bsd")
    return ([], "none")


def resolve_laylark_bin(explicit: str | Path | None = None) -> Path:
    """Resolve the Laylark CLI binary from --laylark-bin, LAYLARK_BIN, or PATH."""
    if explicit:
        p = Path(explicit)
        if not p.is_file():
            raise FileNotFoundError(f"Laylark binary not found: {p}")
        return p.resolve()
    env_bin = os.environ.get("LAYLARK_BIN")
    if env_bin:
        p = Path(env_bin)
        if not p.is_file():
            raise FileNotFoundError(f"LAYLARK_BIN does not exist: {p}")
        return p.resolve()
    found = shutil.which("laylark")
    if found:
        return Path(found).resolve()
    raise FileNotFoundError("Could not find `laylark` binary; pass --laylark-bin or set LAYLARK_BIN")


def run_timed_cmd(
    cmd: Sequence[str | Path],
    *,
    cwd: Path | None = None,
    timeout_s: int = 600,
    env: Mapping[str, str] | None = None,
) -> dict:
    """Run a command in an isolated subprocess with wall time and exact Peak RSS."""
    prefix, mode = _time_wrapper()
    argv = prefix + [str(c) for c in cmd]
    proc_env = dict(os.environ if env is None else env)
    if mode in ("gnu", "bsd"):
        proc_env["LC_ALL"] = "C"
    la_before = read_loadavg()
    t0 = time.perf_counter()
    popen_kwargs: dict = {
        "cwd": str(cwd) if cwd else None,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": proc_env,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(argv, **popen_kwargs)
    try:
        stdout_b, stderr_b = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        else:
            proc.kill()
        proc.communicate()
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "status": "timeout",
            "timeout_s": timeout_s,
            "wall_ms": wall_ms,
            "wall_s": round(wall_ms / 1000.0, 2),
            "exact_rss_mb": None,
            "loadavg_before": la_before,
            "loadavg_after": read_loadavg(),
        }

    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    stdout_text = stdout_b.decode("utf-8", "replace")
    stderr_text = stderr_b.decode("utf-8", "replace")

    if mode == "gnu":
        rss_info = _parse_gnu_time_v(stderr_text)
    elif mode == "bsd":
        rss_info = _parse_bsd_time_l(stderr_text)
    else:
        rss_info = {"exact_rss_mb": None, "user_s": None, "sys_s": None, "major_page_faults": None}

    stage_info = None
    bench_json = None
    for line in stdout_text.splitlines():
        if line.startswith("STAGE_JSON="):
            try:
                stage_info = json.loads(line[len("STAGE_JSON="):])
            except json.JSONDecodeError:
                pass
        elif line.startswith("BENCH_JSON="):
            try:
                bench_json = json.loads(line[len("BENCH_JSON="):])
            except json.JSONDecodeError:
                pass

    status = "ok" if proc.returncode == 0 else ("oom" if proc.returncode in (-9, 137) else "error")
    res: dict = {
        "ok": proc.returncode == 0,
        "status": status,
        "rc": proc.returncode,
        "wall_ms": wall_ms,
        "wall_s": round(wall_ms / 1000.0, 2),
        **rss_info,
    }
    if la_before:
        res["loadavg_before"] = la_before
        res["loadavg_after"] = read_loadavg()
    if stage_info is not None:
        res["stages"] = stage_info
    if bench_json is not None:
        res["bench"] = bench_json
    if proc.returncode != 0:
        err_lines = [
            ln
            for ln in stderr_text.splitlines()
            if not ln.startswith("\t")
            and "Command exited" not in ln
            and "Command being timed" not in ln
        ]
        res["error_tail"] = "\n".join(err_lines[-12:])[:600]
    return res


def detect_tool_versions(laylark_bin: Path | None = None, python_bin: str | None = None) -> dict:
    """Collect anonymized tool version metadata for benchmark reports."""
    versions: dict[str, str | None] = {
        "python": sys.version.splitlines()[0],
        "platform": f"{platform.system()} {platform.machine()}",
    }
    if laylark_bin is not None:
        try:
            out = subprocess.check_output([str(laylark_bin), "--version"], stderr=subprocess.STDOUT)
            versions["laylark"] = out.decode("utf-8", "replace").strip()
        except Exception as exc:
            versions["laylark"] = f"error ({type(exc).__name__})"

    py = python_bin or sys.executable
    probe = (
        "import importlib.metadata, json\n"
        "out = {}\n"
        "for pkg in ('klayout', 'gdstk', 'gdsfactory'):\n"
        "    try:\n"
        "        out[pkg] = importlib.metadata.version(pkg)\n"
        "    except Exception:\n"
        "        out[pkg] = None\n"
        "print(json.dumps(out))\n"
    )
    try:
        raw = subprocess.check_output([py, "-c", probe], stderr=subprocess.DEVNULL)
        versions.update(json.loads(raw.decode("utf-8")))
    except Exception:
        pass
    return versions


def save_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
