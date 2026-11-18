# AlphaFold3 TUI for Donau

Terminal UI that mirrors [AlphaFold Server](https://alphafoldserver.com/) workflow
and submits inference jobs to Donau via `dsub`, using the same shape as
`job_run.sh` + `run_alphafold`.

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
