#!/usr/bin/env python3
"""Run or inspect the three MFEM paper reproduction profiles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = REPO_ROOT / "paper" / "cases.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("unsupported paper case manifest schema")
    if not isinstance(payload.get("defaults"), dict):
        raise ValueError("manifest defaults must be an object")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("manifest cases must be a non-empty list")

    seen: set[str] = set()
    for case in cases:
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError("every case requires a non-empty id")
        if case_id in seen:
            raise ValueError(f"duplicate case id: {case_id}")
        seen.add(case_id)
        if not isinstance(case.get("executable"), str):
            raise ValueError(f"case {case_id} is missing its executable")
        profiles = case.get("profiles")
        if not isinstance(profiles, dict):
            raise ValueError(f"case {case_id} is missing profiles")
        for profile in ("smoke", "full"):
            args = profiles.get(profile)
            if not isinstance(args, list) or not all(
                isinstance(item, str) for item in args
            ):
                raise ValueError(f"case {case_id} profile {profile} is invalid")
    return payload


def selected_cases(
    manifest: dict[str, Any], requested: list[str]
) -> list[dict[str, Any]]:
    cases = manifest["cases"]
    if not requested:
        return cases
    by_id = {case["id"]: case for case in cases}
    unknown = sorted(set(requested) - set(by_id))
    if unknown:
        raise ValueError(f"unknown case id(s): {', '.join(unknown)}")
    return [by_id[case_id] for case_id in requested]


def resolve_mpiexec() -> str:
    override = os.environ.get("DG_IGR_MPIEXEC")
    if override:
        return override
    view_mpirun = REPO_ROOT / "spack-envs" / "cpu" / ".spack-env" / "view" / "bin" / "mpirun"
    if view_mpirun.is_file():
        return str(view_mpirun)
    found = shutil.which("mpirun")
    if found:
        return found
    raise RuntimeError(
        "mpirun was not found; build the Spack CPU environment or set DG_IGR_MPIEXEC"
    )


def resolve_mpicxx() -> str:
    view_mpicxx = (
        REPO_ROOT
        / "spack-envs"
        / "cpu"
        / ".spack-env"
        / "view"
        / "bin"
        / "mpicxx"
    )
    if view_mpicxx.is_file():
        return str(view_mpicxx)
    found = shutil.which("mpicxx")
    return found or "mpicxx"


def build_command(
    manifest: dict[str, Any],
    case: dict[str, Any],
    profile: str,
    ranks: int,
    mpiexec: str,
) -> list[str]:
    common_args = manifest["defaults"].get("common_args", [])
    executable = REPO_ROOT / case["executable"]
    return [
        mpiexec,
        "-np",
        str(ranks),
        str(executable),
        *common_args,
        *case["profiles"][profile],
    ]


def configured_ranks(
    manifest: dict[str, Any], case: dict[str, Any], profile: str
) -> list[int]:
    return case.get("ranks", {}).get(
        profile, manifest["defaults"]["ranks"][profile]
    )


def command_capture(command: list[str]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            command,
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"command": command, "returncode": None, "output": str(exc)}
    return {
        "command": command,
        "returncode": proc.returncode,
        "output": proc.stdout,
    }


def collect_environment(manifest_path: Path, manifest_sha256: str) -> dict[str, Any]:
    captures = {
        "git_head": command_capture(["git", "rev-parse", "HEAD"]),
        "git_status": command_capture(["git", "status", "--porcelain=v1"]),
        "git_submodules": command_capture(["git", "submodule", "status", "--recursive"]),
        "spack_version": command_capture(["spack", "--version"]),
        "spack_dag": command_capture(
            ["spack", "-e", str(REPO_ROOT / "spack-envs" / "cpu"), "find", "-dlv"]
        ),
        "mpicxx_version": command_capture([resolve_mpicxx(), "--version"]),
    }
    return {
        "captured_utc": utc_now(),
        "repository": str(REPO_ROOT),
        "manifest": str(manifest_path),
        "manifest_sha256": manifest_sha256,
        "python": sys.version,
        "platform": sys.platform,
        "environment": {
            "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
            "DG_IGR_MPIEXEC": os.environ.get("DG_IGR_MPIEXEC"),
        },
        "captures": captures,
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def default_output_dir() -> Path:
    token = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return REPO_ROOT / "paper-runs" / token


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--list", action="store_true", help="list cases and exit")
    parser.add_argument(
        "--profile", choices=("smoke", "full"), default="smoke"
    )
    parser.add_argument(
        "--case", action="append", default=[], help="case id (repeatable)"
    )
    parser.add_argument(
        "--ranks",
        action="append",
        type=int,
        default=[],
        help="override profile rank counts (repeatable)",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="execute commands; the default is a recorded dry run",
    )
    parser.add_argument(
        "--confirm-full",
        action="store_true",
        help="required with --profile full --execute",
    )
    parser.add_argument("--keep-going", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    manifest_path = args.manifest.resolve()
    manifest_bytes = manifest_path.read_bytes()
    manifest = load_manifest(manifest_path)
    cases = selected_cases(manifest, args.case)

    if args.list:
        for case in cases:
            figure = case["paper_figure"]
            print(
                f"{case['id']}: {case['title']} "
                f"[{', '.join(figure['fields'])}]"
            )
        return 0

    if args.execute and args.profile == "full" and not args.confirm_full:
        raise ValueError("full execution requires --confirm-full")

    mpiexec = resolve_mpiexec()
    plans: list[dict[str, Any]] = []
    for case in cases:
        executable = REPO_ROOT / case["executable"]
        if args.execute and not executable.is_file():
            raise FileNotFoundError(
                f"missing executable {executable}; run ./build.sh first"
            )
        ranks_list = args.ranks or configured_ranks(
            manifest, case, args.profile
        )
        if not ranks_list or any(rank < 1 for rank in ranks_list):
            raise ValueError("all rank counts must be positive")
        for ranks in ranks_list:
            command = build_command(
                manifest, case, args.profile, ranks, mpiexec
            )
            plans.append(
                {
                    "case_id": case["id"],
                    "title": case["title"],
                    "profile": args.profile,
                    "ranks": ranks,
                    "command": command,
                    "command_str": shlex.join(command),
                    "expected_dataset": (
                        str(REPO_ROOT / case["expected_dataset"])
                        if args.profile == "full"
                        else None
                    ),
                }
            )

    for plan in plans:
        print(
            f"[paper-runner] case={plan['case_id']} profile={plan['profile']} "
            f"ranks={plan['ranks']}"
        )
        print(f"[paper-runner] cmd={plan['command_str']}")

    out_dir = (args.output_dir or default_output_dir()).resolve()
    out_dir.mkdir(parents=True, exist_ok=False)
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    (out_dir / "cases.json").write_bytes(manifest_bytes)
    write_json(out_dir / "environment.json", collect_environment(manifest_path, manifest_sha256))

    local_lock = REPO_ROOT / "spack-envs" / "cpu" / "spack.lock"
    if local_lock.is_file():
        provenance_dir = out_dir / "provenance"
        provenance_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local_lock, provenance_dir / "spack.lock")

    if not args.execute:
        summary = {
            "schema_version": 1,
            "generated_utc": utc_now(),
            "dry_run": True,
            "profile": args.profile,
            "manifest_sha256": manifest_sha256,
            "runs": plans,
        }
        write_json(out_dir / "summary.json", summary)
        print(f"[paper-runner] dry-run record: {out_dir}")
        return 0

    run_env = os.environ.copy()
    run_env.update(manifest["defaults"].get("environment", {}))
    results: list[dict[str, Any]] = []
    failures = 0
    for index, plan in enumerate(plans, start=1):
        run_id = f"{index:02d}_{plan['case_id']}_{plan['profile']}_np{plan['ranks']}"
        log_path = out_dir / "logs" / f"{run_id}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        started_utc = utc_now()
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.run(
                plan["command"],
                cwd=REPO_ROOT,
                env=run_env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
        result = dict(plan)
        result.update(
            {
                "run_id": run_id,
                "started_utc": started_utc,
                "finished_utc": utc_now(),
                "duration_seconds": time.monotonic() - started,
                "returncode": proc.returncode,
                "log_path": str(log_path),
            }
        )
        results.append(result)
        if proc.returncode != 0:
            failures += 1
            print(
                f"[paper-runner] FAIL case={plan['case_id']} "
                f"ranks={plan['ranks']} rc={proc.returncode}"
            )
            if not args.keep_going:
                break

    summary = {
        "schema_version": 1,
        "generated_utc": utc_now(),
        "dry_run": False,
        "profile": args.profile,
        "manifest_sha256": manifest_sha256,
        "planned_runs": len(plans),
        "executed_runs": len(results),
        "failed_runs": failures,
        "runs": results,
    }
    write_json(out_dir / "summary.json", summary)
    print(f"[paper-runner] summary: {out_dir / 'summary.json'}")
    return 2 if failures else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"paper-runner: ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
