# Repository Guidelines

## Project Structure

The Textual terminal application and its workflow screens are in `src/af3_tui/`; job creation, JSON handling, Donau submission, configuration, and export logic live in `src/af3_tui/backend/`. Site defaults, language settings, and the `run_alphafold` flag registry are under `config/`. The Donau submission script is `templates/job_run.sh.j2`. Example inputs and associated MSA/template files are under `example/`; browser reference captures are under `docs/web-shots/`. Tests belong in `tests/`.

## Install, Run, and Test

- `./install.sh` installs or updates the application using the repository's supported installer. Use this instead of pip or editable installs.
- `af3-tui` launches the terminal interface; `python3 -m af3_tui` is useful from a configured environment.
- `af3-tui-cli --help` shows command-line utilities.
- `python3 -m pytest` runs the test suite when tests are present. Run focused tests with `python3 -m pytest tests/test_backend.py`.

## Code Style

Use four spaces for Python indentation and keep functions focused. Follow existing naming: `snake_case` for functions, variables, and modules; `PascalCase` for classes; uppercase constants for fixed values. Keep UI labels translated through `src/af3_tui/i18n.py`. Add new CLI options to `config/run_alphafold_flags.yaml` with a type, group, visibility, default, and concise help text; avoid duplicating flag metadata in code. Preserve YAML formatting and quote values where their type could be ambiguous.

## Testing Changes

Add tests under `tests/` named `test_*.py`. Cover backend serialization and configuration persistence as well as relevant UI interactions. For UI changes, verify keyboard navigation, empty values, and save/reopen behavior. Run targeted tests first, then `python3 -m pytest` before proposing a change.

## Commits and Pull Requests

Recent commits use short imperative summaries, often in Chinese (for example, `修复导入异常解析pairedMSA`). Keep commits focused and describe the user-visible behavior. Pull requests should explain the change, list validation commands and outcomes, link related issues when applicable, and include terminal screenshots for layout changes.

## Configuration and Data Safety

User state belongs under `~/.af3_tui/`; do not commit personal settings, job outputs, credentials, or large database files. Install and update through `./install.sh`. Keep example fixtures small and intentional, and do not alter job history while testing.
