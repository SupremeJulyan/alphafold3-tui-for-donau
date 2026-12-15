#!/usr/bin/env bash
# Restore eapp access after adding or replacing project files.
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
exec python3 - "$PROJECT_ROOT" "$@" <<'PY'
import argparse
import grp
import os
from pathlib import Path
import stat
import sys

parser = argparse.ArgumentParser(
    description="补齐项目中 eapp 组的读取、目录访问和已有程序的执行权限。"
)
parser.add_argument("--dry-run", action="store_true", help="只预览，不修改权限")
parser.add_argument(
    "path", nargs="?", default=sys.argv[1],
    help="要递归更新权限的目录（默认：脚本所在目录；相对路径基于当前工作目录）",
)
args = parser.parse_args(sys.argv[2:])
try:
    root = Path(args.path).resolve(strict=True)
except (OSError, RuntimeError) as error:
    parser.exit(1, f"错误：无法访问目标路径 {args.path}: {error}\n")
if not root.is_dir():
    parser.exit(1, f"错误：目标路径不是目录：{root}\n")
try:
    gid = grp.getgrnam("eapp").gr_gid
except KeyError:
    parser.exit(1, "错误：系统中不存在 eapp 组。\n")

scanned = changed = skipped = errors = 0

def report_error(path, error):
    global errors
    errors += 1
    print(f"错误：{path}: {error}", file=sys.stderr)

def update(path):
    global scanned, changed, skipped
    try:
        info = path.lstat()
        # Never follow symbolic links or touch devices, sockets, etc.
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            skipped += 1
            return
        scanned += 1
        mode = stat.S_IMODE(info.st_mode)
        required = stat.S_IRGRP
        if stat.S_ISDIR(info.st_mode) or mode & 0o111:
            required |= stat.S_IXGRP
        target = mode | required
        if info.st_gid == gid and mode == target:
            return
        if args.dry_run:
            print(f"{path.relative_to(root)}: group={info.st_gid}->eapp "
                  f"mode={mode:04o}->{target:04o}")
        else:
            if info.st_gid != gid:
                os.chown(path, -1, gid, follow_symlinks=False)
            # chgrp may clear special bits; restore the intended mode afterwards.
            os.chmod(path, target)
        changed += 1
    except OSError as error:
        report_error(path, error)

update(root)
for directory, dirs, files in os.walk(root, followlinks=False,
                                      onerror=lambda error: report_error(error.filename, error)):
    for name in dirs + files:
        update(Path(directory) / name)

# Parent directories are outside the target directory's scope: report blockers only.
for parent in root.parents:
    try:
        info = parent.stat()
        bits = (info.st_mode >> 3) & 7 if info.st_gid == gid else info.st_mode & 7
        if not bits & 1:
            report_error(parent, "上级目录未向 eapp 开放路径访问；请目录所有者检查权限/ACL")
    except OSError as error:
        report_error(parent, error)

action = "待更新" if args.dry_run else "已更新"
print(f"扫描 {scanned} 项，{action} {changed} 项，跳过 {skipped} 项，错误 {errors} 项。")
sys.exit(1 if errors else 0)
PY
