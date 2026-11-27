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

App defaults and site settings live in `config/app.yaml` and `config/settings.yaml`; run_alphafold flag definitions live in `config/run_alphafold_flags.yaml`.
New `run_alphafold` CLI flags: add a row to the flags YAML (no code change).

## Layout

- `src/af3_tui/` — Textual app + backend
- `config/` — app defaults, site settings, flag registry, and data tables
- `templates/job_run.sh.j2` — dsub script template
- `jobs/` — submitted job working directories
