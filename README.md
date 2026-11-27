# af3-tui for Donau

An independent terminal client for submitting AlphaFold 3 jobs to Donau via
`dsub`. It can import AlphaFold Server job JSON. This project has no affiliation
with or endorsement from Google DeepMind.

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
