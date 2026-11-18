"""Shared mutable job draft for the TUI session."""

from __future__ import annotations

from af3_tui.backend.config import load_defaults
from af3_tui.backend.models import DsubResources, JobSpec


def new_job_spec() -> JobSpec:
    defaults = load_defaults()
    dsub_cfg = defaults.get("dsub") or {}
    return JobSpec(
        name="af3_job",
        entities=[],
        run_data_pipeline=None,
        run_inference=True,
        model_dir=defaults.get("model_dir"),
        dialect=(defaults.get("json") or {}).get("dialect", "alphafold3"),
        version=int((defaults.get("json") or {}).get("version", 1)),
        dsub=DsubResources(
            name=dsub_cfg.get("name", "af3"),
            queue=dsub_cfg.get("queue", "q_app_cache"),
            nprocs=int(dsub_cfg.get("nprocs", 576)),
            nnodes=int(dsub_cfg.get("nnodes", 1)),
            stdout=dsub_cfg.get("stdout", "af3_out_%J.log"),
            stderr=dsub_cfg.get("stderr", "af3_err_%J.log"),
        ),
        flag_overrides={
            name: value
            for name, value in (defaults.get("flags") or {}).items()
            if name not in {
                "run_inference",
                "run_data_pipeline",
                "gpu_device",
                "use_cpu",
                "flash_attention_implementation",
            }
        },
    )
