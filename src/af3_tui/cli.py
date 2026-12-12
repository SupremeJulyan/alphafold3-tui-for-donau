"""Non-interactive job submission and inspection."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.json_builder import build_af3_dict, import_any_json
from af3_tui.backend.script import render_job_run_sh


def _queue_name(value):
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError("Queue must not be empty")
    return value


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
    if args.output is not None:
        if not args.output.strip():
            raise ValueError("Output directory must not be empty")
        job.output_dir = str(Path(args.output).expanduser().resolve())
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
        p = sub.add_parser(
            command, help=help_text, description=help_text,
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=(
                "Directory defaults:\n"
                "  HW model: <project>/resources/model\n"
                "  BH model: release default (model.safetensors)\n"
                "  database: <project>/resources/public_databases\n"
                "  shards:   <project>/resources/public_databases_shards_64\n"
                "HW and database defaults come from config/run_alphafold_flags.yaml.\n"
                "Saved user flag overrides in ~/.af3_tui/config/overrides.yaml take\n"
                "precedence over system values; explicit CLI paths override both.\n"
                "Queue must always be supplied explicitly, including for dry runs.\n\n"
                "Examples:\n"
                "  af3-tui submit --json input.json --queue YOUR_QUEUE\n"
                "  af3-tui submit --json input.json --queue YOUR_QUEUE --version bh\n"
                "  af3-tui submit --json input.json --queue YOUR_QUEUE --dry-run\n"
            ),
        )
        required = p.add_argument_group("required arguments")
        optional = p
        required.add_argument(
            "--json", required=True, metavar="FILE",
            help="AF3 or AlphaFold Server input JSON; imports entities and seeds",
        )
        required.add_argument(
            "--queue", required=True, type=_queue_name, metavar="QUEUE",
            help="Donau queue name; no default and no configuration fallback",
        )
        optional.add_argument(
            "--version", "--af3-version", choices=("hw", "bh"),
            help="AlphaFold backend (default: hw)",
        )
        optional.add_argument(
            "--db-dir", action="append", metavar="DIR",
            help="Complete database root; repeat for multiple roots. "
                 "Omit to use configured database defaults (see below)",
        )
        optional.add_argument(
            "--shards-db-dir", action="append", metavar="DIR",
            help="Sharded database root; repeat for multiple roots. "
                 "Omit to use configured shard defaults (see below)",
        )
        optional.add_argument(
            "--model-dir", metavar="DIR",
            help="Model weights directory; omit to use the configured model default (see below)",
        )
        optional.add_argument(
            "--output", metavar="DIR",
            help="Result output directory; created if missing. Relative paths use the "
                 "current working directory (default: <job_dir>/output)",
        )
        optional.add_argument(
            "--jobs-root", metavar="DIR",
            help="Job storage root for input, scripts and logs; output is stored here unless --output is set "
                 "(default: ~/.af3_tui/jobs for the current user)",
        )
        optional.add_argument(
            "--sharded-search", action=argparse.BooleanOptionalAction, default=None,
            help="Enable/disable sharded MSA search (default: enabled). "
                 "Search runs only when required by the input",
        )
        if command == "submit":
            optional.add_argument(
                "--dry-run", action="store_true",
                help="Write job files without submitting scheduler jobs "
                     "(default: disabled; jobs are submitted)",
            )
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
