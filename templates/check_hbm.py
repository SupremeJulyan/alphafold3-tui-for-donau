#!/usr/bin/env python3
"""Check CPU-side HBM exposure and NUMA page placement (Linux, Python 3.9+).

Run on the allocated compute node, not just the login node:
  python3 templates/check_hbm.py
  python3 templates/check_hbm.py --queue q_app_cache --probe
  python3 templates/check_hbm.py --queue q_app_cache --dry-run
  python3 templates/check_hbm.py --hbm-nodes 4-7 --probe
  python3 templates/check_hbm.py --hbm-nodes 4-7 --pid 12345

Default is read-only. --probe allocates and touches 16 MiB per tested node in
a short-lived numactl child. It does not change the target process policy.
Memory-only NUMA nodes are candidates, not proof of physical HBM identity.
Cache-mode HBM may not appear as separate NUMA memory; absence is inconclusive.
Exit codes: 0 requested checks passed; 1 requested nodes/probes failed;
2 no identifiable HBM candidates, unavailable evidence or an inspection error.
"""
import argparse
import ctypes
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import shlex
import tempfile
import socket
import subprocess
import sys


def node_list(text):
    result = set()
    for part in text.split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        if not match:
            raise ValueError("节点格式应为 4,5 或 4-7")
        start, end = int(match[1]), int(match[2] or match[1])
        if end < start or end > 65535:
            raise ValueError("NUMA 节点范围无效")
        result.update(range(start, end + 1))
    return result


def page_counts(text):
    counts = {}
    for node, count in re.findall(r"\bN(\d+)=(\d+)\b", text):
        node = int(node)
        counts[node] = counts.get(node, 0) + int(count)
    return counts


def read_nodes(root=Path("/sys/devices/system/node")):
    result = {}
    for path in sorted(root.glob("node[0-9]*")):
        node = int(path.name[4:])
        info = path.joinpath("meminfo").read_text()
        total = re.search(r"MemTotal:\s+(\d+)", info)
        free = re.search(r"MemFree:\s+(\d+)", info)
        result[node] = {
            "cpus": path.joinpath("cpulist").read_text().strip(),
            "total_kib": int(total[1]) if total else 0,
            "free_kib": int(free[1]) if free else 0,
        }
    return result


def probe_child(size_mib):
    size = size_mib * 1024 * 1024
    with mmap.mmap(-1, size) as memory:
        for offset in range(0, size, mmap.PAGESIZE):
            memory[offset] = 1
        address = ctypes.addressof(ctypes.c_char.from_buffer(memory))
        # Find the VMA containing this mapping, then match its numa_maps entry.
        start = None
        for line in Path("/proc/self/maps").read_text().splitlines():
            bounds = line.split()[0].split("-")
            if int(bounds[0], 16) <= address < int(bounds[1], 16):
                start = int(bounds[0], 16)
                break
        for line in Path("/proc/self/numa_maps").read_text().splitlines():
            if int(line.split()[0], 16) == start:
                print(json.dumps({"pages": page_counts(line), "mapping": line}))
                return 0
    raise RuntimeError("无法定位测试内存的 NUMA 落页")


def inspect(args):
    nodes = read_nodes()
    if not nodes:
        raise RuntimeError("sysfs 未提供 NUMA 节点信息")
    status = Path("/proc/self/status").read_text()
    allowed_text = re.search(r"^Mems_allowed_list:\s*(.*)$", status, re.M)[1].strip()
    allowed = node_list(allowed_text)
    candidates = {node for node, info in nodes.items() if not info["cpus"] and info["total_kib"]}
    confirmed = node_list(args.hbm_nodes) if args.hbm_nodes else set()
    selected = confirmed or candidates
    print("主机:", socket.gethostname())
    print("当前进程允许的内存节点:", allowed_text)
    print("HBM 节点来源:", "用户指定（需依据机器配置确认）" if confirmed else "自动候选（无 CPU 的内存节点）")
    print("节点  CPU列表  总内存MiB  空闲MiB  允许分配  分类")
    for node, info in sorted(nodes.items()):
        label = "指定HBM" if node in confirmed else "HBM候选" if node in candidates else "未分类"
        print(node, info["cpus"] or "-", info["total_kib"] // 1024,
              info["free_kib"] // 1024, "是" if node in allowed else "否", label)
    if not selected:
        print("结论: 未识别到独立 HBM NUMA 节点，不能据此断言硬件未开启 HBM。")
        print("请在计算节点运行，或用 --hbm-nodes 指定经过机器配置确认的节点。")
        return 2
    invalid = selected - {node for node, info in nodes.items() if info["total_kib"] > 0}
    blocked = selected - allowed
    if invalid or blocked:
        print("无有效内存的节点:", sorted(invalid), "当前进程不允许分配的节点:", sorted(blocked))
        return 1
    print("HBM身份:", "按用户指定的节点检查" if confirmed else "尚未确认；内存节点也可能属于其他内存类型")
    print("系统暴露/当前权限: 指定或候选节点有内存，且在当前进程允许列表内。")
    if args.pid is not None:
        text = Path("/proc") .joinpath(str(args.pid), "numa_maps").read_text()
        counts = page_counts(text)
        resident = sum(counts.get(node, 0) for node in selected)
        print("目标PID:", args.pid, "各节点驻留页数:", json.dumps(counts, sort_keys=True))
        print("HBM指定/候选节点驻留页数:", resident)
        print("进程使用结论:", "观察到驻留页" if resident else "本次采样未观察到驻留页")
        print("注意: 页数为快照，不等于字节数；不同映射可能使用不同页大小。")
    if args.probe:
        if not shutil.which("numactl"):
            raise RuntimeError("--probe 需要 numactl")
        for node in sorted(selected):
            command = ["numactl", "--membind=" + str(node), sys.executable,
                       str(Path(__file__).resolve()), "--probe-child", str(args.size_mib)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            if result.returncode:
                print("节点", node, "绑定测试失败:", result.stderr.strip() or result.stdout.strip())
                return 1
            report = json.loads(result.stdout)
            counts = {int(key): value for key, value in report["pages"].items()}
            passed = counts.get(node, 0) > 0 and all(key == node or value == 0 for key, value in counts.items())
            print("节点", node, "实际落页:", counts, "测试:", "通过" if passed else "失败")
            if not passed:
                return 1
        print("分配测试通过: 测试内存实际落在所指定/候选节点上。")
    else:
        print("未执行分配测试；加 --probe 验证是否真正可分配。")
    # Successful inspection does not imply confirmed hardware identity.
    return 0


def submit_queue(args):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.queue):
        raise ValueError("队列名仅支持字母、数字、下划线、点和短横线")
    command = [sys.executable, str(Path(__file__).resolve()), "--size-mib", str(args.size_mib)]
    if args.hbm_nodes:
        node_list(args.hbm_nodes)
        command.extend(["--hbm-nodes", args.hbm_nodes])
    if args.probe:
        command.append("--probe")
    script = (
        "#!/usr/bin/env bash\n"
        "#DSUB -n hbm-check\n"
        f"#DSUB -q {args.queue}\n"
        "#DSUB -nn 1\n"
        "#DSUB -rpn 1\n"
        "#DSUB -o hbm_out_%J.log\n"
        "#DSUB -e hbm_err_%J.log\n"
        "set -euo pipefail\n"
        f"cd -- {shlex.quote(str(Path.cwd()))}\n"
        f"exec {shlex.join(command)}\n"
    )
    if args.dry_run:
        print(script, end="")
        return 0
    binary = shutil.which("dsub")
    if not binary:
        fallback = Path("/opt/batch/cli/bin/dsub")
        binary = str(fallback) if fallback.is_file() else None
    if not binary:
        raise RuntimeError("未找到 dsub，请在 Donau 登录节点加载调度环境")
    # Donau reads --script on the compute node after queueing. Keep the
    # script in the shared submit directory, rather than login-node /tmp.
    directory = Path(tempfile.mkdtemp(prefix=".hbm-check-", dir=Path.cwd()))
    path = directory / "check_hbm.sh"
    path.write_text(script)
    path.chmod(0o755)
    print("提交脚本（保留供计算节点读取）:", path)
    result = subprocess.run([binary, "--script", str(path)], capture_output=True,
                            text=True, timeout=30)
    if result.stdout:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip(), file=sys.stderr)
    if result.returncode:
        return 1
    print("已提交到队列:", args.queue)
    print("检测结果见提交目录下 hbm_out_<作业ID>.log / hbm_err_<作业ID>.log")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queue", help="通过 Donau 提交到指定队列，在计算节点检测")
    parser.add_argument("--dry-run", action="store_true", help="配合 --queue，只打印提交脚本")
    parser.add_argument("--hbm-nodes", help="经硬件配置确认的 HBM NUMA 节点，如 4-7")
    parser.add_argument("--pid", type=int, help="查看该进程在 HBM 节点上的驻留页")
    parser.add_argument("--probe", action="store_true", help="逐节点绑定分配并核对实际落页")
    parser.add_argument("--size-mib", type=int, default=16, help="每次分配大小，1–256 MiB，默认16")
    parser.add_argument("--probe-child", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.size_mib <= 256 or (args.pid is not None and args.pid <= 0):
        parser.error("size-mib 应为 1–256，pid 必须大于0")
    if args.probe_child is not None and not 1 <= args.probe_child <= 256:
        parser.error("测试内存大小无效")
    if args.dry_run and not args.queue:
        parser.error("--dry-run 需要 --queue")
    if args.queue and (args.pid is not None or args.probe_child is not None):
        parser.error("--queue 不能与 --pid 或内部子进程参数同时使用")
    try:
        if args.queue:
            return submit_queue(args)
        return probe_child(args.probe_child) if args.probe_child is not None else inspect(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print("检测失败:", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
