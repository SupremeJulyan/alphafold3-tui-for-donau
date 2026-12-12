"""Entry point embedded in the BH executable for one allocated Donau node."""
import argparse
import os
import sys
from dataclasses import asdict
from pathlib import Path

release = Path(sys.prefix).parent
repo = release / "af3-torchneo"
sys.path.insert(0, str(repo))
os.environ["PYTHONPATH"] = str(repo)
os.environ["AF3_PYTHON"] = sys.executable

from scripts.cli import lx, lx_submit, options


def main():
    parser = argparse.ArgumentParser(prog="run_alphafold_bh", allow_abbrev=False)
    parser.add_argument("--json_path", required=True)
    parser.add_argument("--output_dir", required=True)
    parser.add_argument("--model_dir", default=os.getenv("AF3_MODEL_DIR") or
                        str(release.parent / "model" / release.name))
    parser.add_argument("--db_dir", action="append")
    args, forward = parser.parse_known_args()
    source = Path(args.json_path).expanduser().resolve()
    if not source.is_file() or source.suffix != ".json":
        parser.error(f"Missing input JSON: {source}")
    if not os.getenv("CCS_JOB_ID") or not os.getenv("CCS_ALLOC_FILE"):
        parser.error("A Donau allocation is required")

    opts = options.load(repo / "configs/920f-lx-16r.toml")
    opts.input_name = source.stem
    opts.paths.input = str(source.parent)
    opts.paths.output = str(Path(args.output_dir).expanduser().resolve())
    opts.paths.model = str(Path(args.model_dir).expanduser().resolve())
    if args.db_dir:
        opts.paths.database = [str(Path(p).expanduser().resolve()) for p in args.db_dir]
    cache = Path(os.environ.get("AF3_LX_CACHE_ROOT") or "cache").expanduser().resolve()
    opts.runtime.torchinductor_cache = str(cache / "inductor")
    for key, folder in {
        "VECOPS_CACHE_DIR": "vecops", "VECOPS_NUMA_CACHE_DIR": "numa-loader",
        "XDG_CACHE_HOME": "xdg", "TORCH_EXTENSIONS_DIR": "torch-extensions",
        "AF3_PREPARED_GRAPH_DIR": "af3-prepared-graphs",
    }.items():
        opts.runtime.env.setdefault(key, str(cache / folder))
    return lx.execute({
        "config": options.to_toml(opts),
        "allocation": asdict(lx_submit.allocation_for(opts, in_allocation=True)),
        "memory_profile": os.environ.get("AF3_LX_MEMORY_PROFILE", "auto"),
        "forward": forward, "preflight_only": False, "in_allocation": True,
    })


if __name__ == "__main__":
    sys.exit(main())
