"""Detached entry point for a materialized two-stage submission."""

import sys
from pathlib import Path

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.store import JobStore


def main() -> int:
    job_dir, preparation_dir, prepared_input = map(Path, sys.argv[1:4])
    store = JobStore(root=preparation_dir.parent)
    submitter = DsubSubmitter(store)
    submitter.dsub_bin, submitter.djob_bin = sys.argv[4:6]
    return submitter.run_workflow(store, job_dir, preparation_dir, prepared_input)


if __name__ == "__main__":
    raise SystemExit(main())
