"""Non-interactive job submission and inspection."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.json_builder import build_af3_dict, import_any_json
from af3_tui.backend.script import render_job_run_sh


def _job_from_args(args):
    job = import_any_json(Path(args.json).expanduser())
    if any(seed < 0 or seed > 2147483647 for seed in job.model_seeds):
        raise ValueError("Seeds must be between 0 and 2147483647")
    if args.version:
        job.af3_version = args.version
    if args.queue:
        job.dsub.queue = args.queue
    if args.jobs_root:
        job.jobs_root = args.jobs_root
    if args.model_dir:
        job.model_dir = args.model_dir
        job.flag_overrides["model_dir"] = args.model_dir
    for name in ("db_dir", "shards_db_dir"):
        value = getattr(args, name)
        if value:
            job.flag_overrides[name] = value
    if args.sharded_search is not None:
        job.use_sharded_search = args.sharded_search
    return job


def main(argv=None):
    parser = argparse.ArgumentParser(description="AF3 Donau command-line tools")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command, help_text in (
        ("submit", "Submit a job to Donau"),
        ("dry-run", "Write job files without submitting"),
        ("show-json", "Print AF3 input JSON"),
        ("show-script", "Print the submission script"),
    ):
        p = sub.add_parser(command, help=help_text)
        p.add_argument("--json", required=True, help="Import AF3/Server JSON, including all seeds and entities")
        p.add_argument("--version", "--af3-version", choices=("hw", "bh"))
        p.add_argument("--queue")
        p.add_argument("--db-dir", action="append", help="Repeat for multiple database roots")
        p.add_argument("--shards-db-dir", action="append", help="Repeat for multiple shard roots")
        p.add_argument("--model-dir")
        p.add_argument("--jobs-root")
        p.add_argument("--sharded-search", action=argparse.BooleanOptionalAction, default=None)
        if command == "submit":
            p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        job = _job_from_args(args)
        if not job.entities:
            raise ValueError("Input JSON contains no entities")
        if args.cmd == "show-json":
            print(json.dumps(build_af3_dict(job), indent=2))
            return 0
        if args.cmd == "show-script":
            print(render_job_run_sh(job))
            return 0
        result = DsubSubmitter().submit(
            job, dry_run=args.cmd == "dry-run" or getattr(args, "dry_run", False),
        )
        print(result.message)
        print(f"job_dir: {result.job_dir}")
        print(f"job_id: {result.dsub_job_id or '-'}")
        return 0 if result.ok else 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; already submitted scheduler jobs remain active.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
