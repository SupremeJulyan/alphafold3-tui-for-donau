"""HBM inspection must not mistake NUMA availability for hardware identity."""
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "templates/check_hbm.py"))


def test_node_ranges_and_mixed_mapping_pages():
    assert MODULE["node_list"]("4,6-7") == {4, 6, 7}
    assert MODULE["page_counts"]("N0=2 N4=3\nN4=5 kernelpagesize_kB=64") == {0: 2, 4: 8}
    with pytest.raises(ValueError):
        MODULE["node_list"]("7-4")


def test_memory_only_candidate_is_not_confirmed_hbm(monkeypatch, capsys):
    inspect = MODULE["inspect"]
    monkeypatch.setitem(inspect.__globals__, "read_nodes", lambda: {
        0: {"cpus": "0", "total_kib": 1024, "free_kib": 512},
        1: {"cpus": "", "total_kib": 1024, "free_kib": 512},
    })
    original = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda path, *a, **k:
                        "Mems_allowed_list: 0-1\n" if str(path) == "/proc/self/status"
                        else original(path, *a, **k))
    args = SimpleNamespace(hbm_nodes=None, pid=None, probe=False)
    assert inspect(args) == 0
    assert "尚未确认" in capsys.readouterr().out
    args.hbm_nodes = "1"
    assert inspect(args) == 0


def test_probe_rejects_pages_on_wrong_node(monkeypatch, capsys):
    inspect = MODULE["inspect"]
    monkeypatch.setitem(inspect.__globals__, "read_nodes", lambda: {
        1: {"cpus": "", "total_kib": 1024, "free_kib": 512},
    })
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: "Mems_allowed_list: 0-1\n")
    monkeypatch.setattr(MODULE["shutil"], "which", lambda name: "/usr/bin/numactl")
    monkeypatch.setattr(MODULE["subprocess"], "run", lambda *a, **k:
                        SimpleNamespace(returncode=0, stdout='{"pages": {"0": 4096}}'))
    args = SimpleNamespace(hbm_nodes="1", pid=None, probe=True, size_mib=16)
    assert inspect(args) == 1
    assert "失败" in capsys.readouterr().out


def test_queue_dry_run_forwards_probe_without_recursive_submission(capsys):
    args = SimpleNamespace(queue="q_app_cache", hbm_nodes="4-7", probe=True,
                           size_mib=16, dry_run=True)
    assert MODULE["submit_queue"](args) == 0
    script = capsys.readouterr().out
    assert "#DSUB -q q_app_cache" in script
    command = script.split("exec ", 1)[1]
    assert "--hbm-nodes 4-7" in command and "--probe" in command
    assert "--queue" not in command
    args.queue = "queue\nmalicious"
    with pytest.raises(ValueError):
        MODULE["submit_queue"](args)


def test_submitted_script_survives_dsub_return(tmp_path, monkeypatch):
    submit = MODULE["submit_queue"]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(MODULE["shutil"], "which", lambda name: "/opt/batch/cli/bin/dsub")
    scripts = []
    def run(command, **kwargs):
        path = Path(command[-1])
        assert path.is_relative_to(tmp_path)
        assert path.is_file()
        assert path.stat().st_mode & 0o111
        scripts.append(path)
        return SimpleNamespace(returncode=0, stdout="Submit job <12345> successfully", stderr="")
    monkeypatch.setattr(MODULE["subprocess"], "run", run)
    args = SimpleNamespace(queue="q_app_flat", hbm_nodes=None, probe=True,
                           size_mib=16, dry_run=False)
    assert submit(args) == 0
    assert scripts[0].is_file()
    assert "--probe" in scripts[0].read_text()
