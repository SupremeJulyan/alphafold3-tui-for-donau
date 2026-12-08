# af3-tui for Donau

An independent terminal client for submitting AlphaFold 3 jobs to Donau via
`dsub`. It can import AlphaFold Server job JSON. 

## Install

```bash
./install.sh
```

## Run

```bash
af3-tui
# or
python3 -m af3_tui
```

System defaults come from `config/app.yaml` and `config/job.yaml`. To add a
`run_alphafold` flag, define it in `config/run_alphafold_flags.yaml`.
Changes in the project config take effect at the next launch.

User preferences are stored in `~/.af3_tui/config/overrides.yaml`.
Empty database directory fields inherit the system defaults. The first launch
migrates settings from legacy files and leaves those files in place.
Submitted jobs record the resolved flags and model directory in `meta.json`.

## Layout

- `src/af3_tui/` — Textual app + backend
- `config/` — app defaults, site settings, flag registry, and data tables
- `templates/job_run.sh.j2` — dsub script template
- `jobs/` — submitted job working directories

## Command-line submission

Run without arguments to open the TUI. Submit without opening the interface:

```bash
af3-tui submit --json input.json --version bh --queue q_app_cache
af3-tui submit --json input.json --version hw --queue q_app_cache
af3-tui submit --json input.json --queue q_app_cache --dry-run
af3-tui submit --help
```

The CLI requires an explicit --queue for every job, including dry runs; it does not use a default queue.
Names, sequences, ligands, copies, and all seeds are read from the input JSON.
Use --db-dir and --shards-db-dir to override database roots (repeat for multiple
roots), --model-dir for weights, and --jobs-root for job storage.
Use --output DIR to write results to a specific directory (created if missing).
Relative output paths are resolved from the current working directory; omitted
--output keeps results in the job directory's output/ subdirectory.
For example: af3-tui submit --json input.json --queue YOUR_QUEUE --output ./results
BH preprocessing and inference submission continue in a background workflow.
Interrupting the CLI does not cancel scheduler jobs already submitted.
