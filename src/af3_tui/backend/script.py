"""Render job_run.sh from template + resolved CLI flags."""

from __future__ import annotations

from pathlib import Path
from shlex import quote
from typing import Any, Dict, List, Mapping, Optional

from af3_tui.backend.config import load_defaults
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.models import JobSpec
from af3_tui.paths import project_root, templates_dir


def _render_simple(template: str, ctx: Mapping[str, Any]) -> str:
    rendered = template
    for key, val in ctx.items():
        rendered = rendered.replace("{{ " + key + " }}", str(val))
        rendered = rendered.replace("{{" + key + "}}", str(val))
    return rendered


def format_cli_args_block(cli_args: List[str]) -> str:
    if not cli_args:
        return "    --json_path=\"${JSON_PATH}\""
    lines: List[str] = []
    for i, arg in enumerate(cli_args):
        cont = " \\" if i < len(cli_args) - 1 else ""
        lines.append(f"    {arg}{cont}")
    return "\n".join(lines)


def build_cli_args(
    spec: JobSpec,
    *,
    json_path: str,
    output_dir: str,
    model_dir: str,
    registry: Optional[FlagRegistry] = None,
) -> List[str]:
    registry = registry or FlagRegistry.from_config()
    values = registry.resolve(
        json_path=json_path,
        output_dir=output_dir,
        model_dir=model_dir,
        run_data_pipeline=spec.inferred_run_data_pipeline or spec.use_sharded_search,
        run_inference=spec.run_inference,
        overrides={
            name: value
            for name, value in spec.flag_overrides.items()
            if name not in {"run_data_pipeline", "use_cpu", "gpu_device", "flash_attention_implementation"}
        },
    )
    # CPU-only mode is enforced here so stale user/job settings cannot disable it.
    values.pop("gpu_device", None)
    values.pop("flash_attention_implementation", None)
    values["cpu_device"] = "localhost:0"
    values["use_cpu"] = True
    return registry.to_argv(values)


def render_job_run_sh(
    spec: JobSpec,
    *,
    json_path: str = "./input/job.json",
    output_dir: str = "./output",
    tmp_base: str = "./local_af3_tmp",
    registry: Optional[FlagRegistry] = None,
) -> str:
    defaults = load_defaults()
    model_dir = spec.model_dir or defaults.get("model_dir", "")
    af3_exec = defaults.get("af3_exec") or f"{model_dir}/run_alphafold"
    module = defaults.get("module") or {}
    dsub = spec.dsub

    cli_args = build_cli_args(
        spec,
        json_path=json_path,
        output_dir=output_dir,
        model_dir=model_dir,
        registry=registry,
    )

    prepare_msa = ""
    if spec.use_sharded_search:
        if not spec.can_use_sharded_search:
            raise ValueError("No protein or RNA chains with automatic MSA search")
        db_dirs = [
            arg.partition("=")[2] for arg in cli_args if arg.startswith("--db_dir=")
        ]
        if not db_dirs:
            raise ValueError("Sharded search requires database directories")
        source_json = Path(json_path)
        prepared_json = str(source_json.parent / "sharded" / source_json.name)
        shard_count = 72
        shards = project_root() / f"resources/public_databases_shards_{shard_count}"
        command = [
            "python3", str(templates_dir() / "prepare_sharded_msa.py"),
            "--input", json_path, "--output", prepared_json,
            "--shards", str(shards), "--shard-count", str(shard_count), "--cpus", "576",
        ]
        for arg in cli_args:
            if arg.startswith("--nhmmer_n_cpu="):
                command.extend(["--nhmmer-cpus", arg.partition("=")[2]])
        for db_dir in db_dirs:
            command.extend(["--db-dir", db_dir])
        prepare_msa = " ".join(quote(part) for part in command) + " || exit $?"
        cli_args = [
            arg for arg in cli_args
            if not arg.startswith(("--json_path=", "--db_dir="))
        ]
        cli_args.extend([
            quote(f"--json_path={prepared_json}"),
            quote(f"--db_dir={','.join(db_dirs)}"),
        ])

    ctx: Dict[str, Any] = {
        "prepare_msa": prepare_msa,
        "dsub_name": dsub.name,
        "dsub_queue": dsub.queue,
        "dsub_nprocs": 576 if spec.use_sharded_search else dsub.nprocs,
        "dsub_nnodes": 1 if spec.use_sharded_search else dsub.nnodes,
        "dsub_exclusive": "#DSUB -x job\n" if spec.use_sharded_search else "",
        "dsub_stdout": dsub.stdout,
        "dsub_stderr": dsub.stderr,
        "json_path": json_path,
        "output_dir": output_dir,
        "model_dir": model_dir,
        "tmp_base": tmp_base,
        "af3_exec": af3_exec,
        "module_use": module.get("use", ""),
        "module_load": module.get("load", ""),
        "cli_args_block": format_cli_args_block(cli_args),
    }

    template_path = templates_dir() / "job_run.sh.j2"
    template = template_path.read_text(encoding="utf-8")
    return _render_simple(template, ctx)


def write_job_run_sh(spec: JobSpec, path: Path, **kwargs: Any) -> Path:
    text = render_job_run_sh(spec, **kwargs)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | 0o111)
    return path
