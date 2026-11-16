#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
HOME_DIR="${HOME:?HOME must be set}"
LAUNCHER="$HOME_DIR/.local/bin/af3-tui"

remove_path_block() {
  local rc_file="$1"
  local tmp_file
  [[ -f "$rc_file" ]] || return 0
  grep -Fqx '# >>> af3-tui PATH >>>' "$rc_file" || return 0

  tmp_file="$(mktemp "${rc_file}.af3-tui.XXXXXX")"
  if ! awk '
    $0 == "# >>> af3-tui PATH >>>" { inside = 1; next }
    $0 == "# <<< af3-tui PATH <<<" { inside = 0; next }
    !inside { print }
    END { if (inside) exit 2 }
  ' "$rc_file" > "$tmp_file"; then
    rm -f "$tmp_file"
    echo "Could not safely remove the af3-tui PATH block from $rc_file." >&2
    return 1
  fi
  cat "$tmp_file" > "$rc_file"
  rm -f "$tmp_file"
}

for rc_file in \
  "$HOME_DIR/.profile" \
  "$HOME_DIR/.bash_profile" \
  "$HOME_DIR/.bashrc" \
  "$HOME_DIR/.zprofile" \
  "$HOME_DIR/.zshrc"; do
  remove_path_block "$rc_file"
done

if [[ -e "$LAUNCHER" || -L "$LAUNCHER" ]]; then
  if grep -Fqx "# Project: $PROJECT_ROOT" "$LAUNCHER" 2>/dev/null; then
    rm -f "$LAUNCHER"
    echo "Removed $LAUNCHER"
  else
    echo "Refusing to remove $LAUNCHER; it was not installed from $PROJECT_ROOT." >&2
    exit 1
  fi
else
  echo "No af3-tui launcher found at $LAUNCHER"
fi

echo "Uninstalled af3-tui. Project files and Python packages were not removed."
