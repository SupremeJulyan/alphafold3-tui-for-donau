"""Render job_run.sh from template + resolved CLI flags."""

from __future__ import annotations

import json
from pathlib import Path
from shlex import quote
from typing import Any, Dict, List, Mapping, Optional

from af3_tui.backend.config import load_defaults
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.models import JobSpec
from af3_tui.paths import templates_dir


def _render_simple(template: str, ctx: Mapping[str, Any]) -> str:
    rendered = template
    for key, val in ctx.items():
        rendered = rendered.replace("{{ " + key + " }}", str(val))
        rendered = rendered.replace("{{" + key + "}}", str(val))
    # Empty optional placeholders must not leave blank continuation lines.
    return "\n".join(
        line for line in rendered.split("\n") if line.strip() != "\\"
    )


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
        run_data_pipeline=not spec.run_inference,
        run_inference=spec.run_inference,
        overrides={
            name: value
            for name, value in spec.flag_overrides.items()
            if name not in {
                "run_data_pipeline", "run_inference", "use_cpu", "gpu_device",
                "flash_attention_implementation",
            }
        },
    )
    # CPU-only mode is enforced here so stale user/job settings cannot disable it.
    values.pop("gpu_device", None)
    values.pop("flash_attention_implementation", None)
    values["cpu_device"] = "localhost:0"
    values["use_cpu"] = True
    values.pop("run_data_pipeline", None)
    values.pop("run_inference", None)
    return registry.to_argv(values)


def job_template_path(spec: JobSpec) -> Path:
    relative_path = (
        "bh_version/local_run.sh.j2" if spec.uses_bh_launcher else "hw_version/job_run.sh.j2"
    )
    path = templates_dir() / relative_path
    if not path.is_file():
        raise FileNotFoundError(f"AF3 execution script {spec.af3_version} template missing: {path}")
    return path


def render_job_run_sh(
    spec: JobSpec,
    *,
    json_path: str = "./input/job.json",
    output_dir: str = "./output",
    tmp_base: str = "./local_af3_tmp",
    prepared_output: Optional[str] = None,
    registry: Optional[FlagRegistry] = None,
) -> str:
    output_dir = spec.output_dir or output_dir
    template_path = job_template_path(spec)
    if spec.uses_bh_launcher:
        flags = (registry or FlagRegistry.from_config()).resolve_defaults(spec.flag_overrides)
        databases = flags.get("db_dir") or []
        if isinstance(databases, str):
            databases = [databases]
        database = flags.get("pdb_database_path") or (databases[0] if databases else "")
        return _render_simple(
            template_path.read_text(encoding="utf-8"),
            {
                "dsub_queue": quote(spec.dsub.queue),
                "model_override": (
                    "export AF3_MODEL_DIR=" + quote(spec.model_dir) + "\n"
                    if spec.model_dir else ""
                ),
                "inference_model_dir": quote(str(spec.model_dir or flags.get("model_dir") or "")),
                "inference_pdb_database_path": quote(str(database)),
                "inference_use_cpu": "true",
                "inference_run_data_pipeline": "true",
                "inference_run_inference": str(spec.run_inference).lower(),
                "inference_save_embeddings": str(bool(flags.get("save_embeddings", False))).lower(),
                **{
                    "inference_" + name: (
                        "--set " + quote("model." + name + "=" + json.dumps(flags[name]))
                        if flags.get(name) not in (None, "") else ""
                    )
                    for name in ("num_diffusion_samples", "jackhmmer_n_cpu", "nhmmer_n_cpu")
                },
                "inference_max_template_date": quote('model.max_template_date="' + str(flags.get("max_template_date") or "2021-09-30") + '"'),
                "inference_json_path": quote(json_path),
                "inference_output_dir": quote(output_dir),
            },
        )

    defaults = load_defaults()
    model_dir = spec.model_dir or defaults.get("model_dir", "")
    af3_exec = defaults.get("af3_exec") or f"{model_dir}/run_alphafold"
    module = defaults.get("module") or {}
    dsub = spec.dsub

    needs_preparation = not spec.run_inference or spec.inferred_run_data_pipeline
    sharded = needs_preparation and spec.use_sharded_search and spec.can_use_sharded_search
    commands = []
    pipeline_args = []
    search_arguments = ""
    inference_arguments = ""
    inference_cli_args = []
    inference_input = json_path
    if needs_preparation:
        cli_args = build_cli_args(
            spec.model_copy(update={"run_inference": False}),
            json_path=json_path,
            output_dir=output_dir,
            model_dir=model_dir,
            registry=registry,
        )
        db_dirs = [
            arg.partition("=")[2] for arg in cli_args if arg.startswith("--db_dir=")
        ]
        if not db_dirs:
            raise ValueError("Data preparation requires database directories")
        source_json = Path(json_path)
        if spec.run_inference:
            inference_input = str(Path(tmp_base) / source_json.name)
        else:
            inference_input = prepared_output or str(Path(output_dir) / f"{source_json.stem}_data.json")
        pipeline_args = [
            str(templates_dir() / "run_data_pipline_from_shards.py"),
            "--input", json_path,
            "--output", inference_input,
        ]
        if sharded:
            pipeline_args.extend(["--cpus", "576"])
            for arg in cli_args:
                if arg.startswith("--shards_db_dir="):
                    pipeline_args.extend(["--shards-db-dir", arg.partition("=")[2]])
        for db_dir in db_dirs:
            pipeline_args.extend(["--db-dir", db_dir])
        pipeline_flags = {
            "--pdb_database_path": "--pdb-database-path",
            "--max_template_date": "--max-template-date",
            "--jackhmmer_n_cpu": "--jackhmmer-cpus",
            "--nhmmer_n_cpu": "--nhmmer-cpus",
        }
        for arg in cli_args:
            name, _, value = arg.partition("=")
            if name in pipeline_flags:
                pipeline_args.extend([pipeline_flags[name], value])
        search_arguments = " ".join(quote(part) for part in pipeline_args)
        commands.append(
            'run_stage search env PYTHONPATH="${AF3_PYTHON_PREFIX%/*}/src/af3_repo/src" '
            '"${AF3_PYTHON_PREFIX}/bin/python" '
            + " ".join(quote(part) for part in pipeline_args)
        )

    if spec.run_inference:
        cli_args = build_cli_args(
            spec,
            json_path=inference_input,
            output_dir=output_dir,
            model_dir=model_dir,
            registry=registry,
        )
        inference_cli_args = cli_args
        inference_arguments = " ".join(quote(arg) for arg in cli_args)
        commands.append(" ".join(["run_stage inference", quote(af3_exec), *(quote(arg) for arg in cli_args)]))

    ctx: Dict[str, Any] = {
        "commands": "\n".join(commands),
        "search_enabled": "true" if needs_preparation else "false",
        "inference_enabled": "true" if spec.run_inference else "false",
        "search_json_path": quote(json_path),
        "search_output_dir": quote(inference_input),
        "search_cpus": "--cpus 576" if sharded else "",
        "search_db_dir": " ".join(
            "--db-dir " + quote(value) for value in (db_dirs if needs_preparation else [])
        ),
        "search_shards_db_dir": " ".join(
            "--shards-db-dir " + quote(pipeline_args[index + 1])
            for index, arg in enumerate(pipeline_args) if arg == "--shards-db-dir"
        ),
        **{
            key: " ".join(option + " " + quote(pipeline_args[index + 1])
                for index, arg in enumerate(pipeline_args) if arg == option)
            for key, option in (
                ("search_pdb_database_path", "--pdb-database-path"),
                ("search_max_template_date", "--max-template-date"),
                ("search_jackhmmer_n_cpu", "--jackhmmer-cpus"),
                ("search_nhmmer_n_cpu", "--nhmmer-cpus"),
            )
        },
        "af3_exec": quote(af3_exec),
        **{
            "inference_" + name: " ".join(
                quote(arg) for arg in inference_cli_args
                if arg.partition("=")[0] in {"--" + name, "--no" + name}
            )
            for name in (registry or FlagRegistry.from_config()).defs
        },
        "dsub_name": dsub.name,
        "dsub_queue": dsub.queue,
        "dsub_nprocs": 576 if sharded else dsub.nprocs,
        "dsub_nnodes": 1 if sharded else dsub.nnodes,
        "dsub_exclusive": "#DSUB -x job\n" if sharded else "",
        "dsub_stdout": dsub.stdout,
        "dsub_stderr": dsub.stderr,
        "output_dir": quote(output_dir),
        "module_use": module.get("use", ""),
        "module_load": module.get("load", ""),
    }

    template = template_path.read_text(encoding="utf-8")
    return _render_simple(template, ctx)


def write_job_run_sh(spec: JobSpec, path: Path, **kwargs: Any) -> Path:
    text = render_job_run_sh(spec, **kwargs)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | 0o111)
    return path
