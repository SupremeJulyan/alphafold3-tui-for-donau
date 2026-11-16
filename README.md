# AlphaFold3 TUI for Donau

Terminal UI that mirrors [AlphaFold Server](https://alphafoldserver.com/) workflow
and submits inference jobs to Donau via `dsub`, using the same shape as
`job_run.sh` + `run_alphafold`.

## Install

```bash
cd /home/share/zhuyuan/projects/alphafold3-tui-for-donau
pip3 install -e .
# or: pip3 install -e ".[dev]"
```

## Run

```bash
af3-tui
# or
python3 -m af3_tui
```

Config lives in `config/defaults.yaml` and `config/run_alphafold_flags.yaml`.
New `run_alphafold` CLI flags: add a row to the flags YAML (no code change).

## Layout

- `src/af3_tui/` — Textual app + backend
- `config/` — defaults and flag registry
- `templates/job_run.sh.j2` — dsub script template
- `jobs/` — submitted job working directories
