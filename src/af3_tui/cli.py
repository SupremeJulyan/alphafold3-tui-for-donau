"""Non-interactive CLI helpers for smoke tests and scripting."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.json_builder import build_af3_dict, import_any_json
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.script import render_job_run_sh
from af3_tui.state import new_job_spec


def _job_from_args(args: argparse.Namespace) -> JobSpec:
    if args.json:
        return import_any_json(Path(args.json))
    job = new_job_spec()
    if args.name:
        job.name = args.name
    if args.sequence:
        job.entities.append(
            EntitySpec(
                entity_type=EntityType.PROTEIN,
                sequence=args.sequence,
                copies=args.copies,
            )
        )
    if args.ligand:
        job.entities.append(
            EntitySpec(
                entity_type=EntityType.LIGAND,
                ccd_code=args.ligand,
                copies=1,
            )
        )
    if args.ion:
        job.entities.append(
            EntitySpec(entity_type=EntityType.ION, ccd_code=args.ion, copies=1)
        )
    if args.no_pipeline:
        job.run_data_pipeline = False
    if args.seed is not None:
        job.model_seeds = [args.seed]
    return job


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AF3 Donau TUI helpers")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dry = sub.add_parser("dry-run", help="Materialize job dir without dsub")
    p_dry.add_argument("--json", help="Import AF3/Server JSON")
    p_dry.add_argument("--name", default="cli_job")
    p_dry.add_argument("--sequence", help="Protein sequence")
    p_dry.add_argument("--copies", type=int, default=1)
    p_dry.add_argument("--ligand", help="Ligand CCD code")
    p_dry.add_argument("--ion", help="Ion CCD code")
    p_dry.add_argument("--seed", type=int)
    p_dry.add_argument("--no-pipeline", action="store_true")

    p_show = sub.add_parser("show-json", help="Print alphafold3 JSON")
    p_show.add_argument("--json", help="Import AF3/Server JSON")
    p_show.add_argument("--name", default="cli_job")
    p_show.add_argument("--sequence")
    p_show.add_argument("--copies", type=int, default=1)
    p_show.add_argument("--ligand")
    p_show.add_argument("--ion")
    p_show.add_argument("--seed", type=int)
    p_show.add_argument("--no-pipeline", action="store_true")

    p_script = sub.add_parser("show-script", help="Print job_run.sh")
    p_script.add_argument("--json")
    p_script.add_argument("--name", default="cli_job")
    p_script.add_argument("--sequence")
    p_script.add_argument("--copies", type=int, default=1)
    p_script.add_argument("--ligand")
    p_script.add_argument("--ion")
    p_script.add_argument("--seed", type=int)
    p_script.add_argument("--no-pipeline", action="store_true")

    args = parser.parse_args(argv)
    job = _job_from_args(args)
    if not job.entities:
        print("No entities: pass --sequence/--ligand/--ion or --json", file=sys.stderr)
        return 2

    if args.cmd == "dry-run":
        result = DsubSubmitter().submit(job, dry_run=True)
        print(result.message)
        print(result.job_dir)
        return 0 if result.ok else 1
    if args.cmd == "show-json":
        print(json.dumps(build_af3_dict(job), indent=2))
        return 0
    if args.cmd == "show-script":
        print(render_job_run_sh(job))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
