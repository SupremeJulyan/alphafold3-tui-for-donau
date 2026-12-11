"""Read BH launcher receipts to recover incomplete local history records."""

import json
import re
import shlex
from pathlib import Path
from typing import Dict, Iterable

from af3_tui.backend.models import job_name_error


def _request_input(script: str):
    for line in script.splitlines():
        if not line.startswith("exec python3 -m scripts.cli.lx execute <<< "):
            continue
        args = shlex.split(line)
        if len(args) != 7:
            return None
        config = json.loads(args[-1])["config"]
        name = re.match(r"input_name\s*=\s*(\"[^\n]*\")", config)
        path = re.search(r"(?m)^\[paths\]\s*\ninput\s*=\s*(\"[^\n]*\")", config)
        if name and path:
            return json.loads(name[1]), Path(json.loads(path[1]))
    return None


def recover_bh_receipts(job_dirs: Iterable[Path], receipt_root: Path) -> Dict[Path, dict]:
    """Match accepted receipts by exact job input directory, never by job name/time."""
    by_input = {(job_dir.resolve() / "input"): job_dir for job_dir in job_dirs}
    matches: Dict[Path, dict] = {}
    ambiguous = set()
    if not by_input:
        return matches
    for request in receipt_root.glob("request-*"):
        if not re.fullmatch(r"request-[0-9a-f]{32}", request.name) or request.is_symlink():
            continue
        try:
            metadata = json.loads((request / "metadata.json").read_text(encoding="utf-8"))
            source = _request_input(metadata["script"])
            if source is None:
                continue
            name, input_dir = source
            job_dir = by_input.get(input_dir)
            if job_dir is None or job_name_error(name) or not (input_dir / (name + ".json")).is_file():
                continue
            receipt = json.loads((request / "submission.json").read_text(encoding="utf-8"))
            job_id = str(receipt["data"]["jobId"])
            if (receipt.get("code") != "success" or not re.fullmatch(r"[0-9]+", job_id)
                    or job_id != str(metadata.get("job_id"))):
                continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if job_dir in matches:
            ambiguous.add(job_dir)
        matches[job_dir] = {
            "dsub_job_id": job_id, "name": name, "bh_log_dir": str(request.resolve()),
        }
    return {job_dir: data for job_dir, data in matches.items() if job_dir not in ambiguous}
