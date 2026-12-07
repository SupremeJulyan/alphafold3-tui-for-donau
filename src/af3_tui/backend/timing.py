"""Timing summary shared by job history and detached submissions."""

from datetime import datetime
import re
from typing import Optional


TIMING_LINE = re.compile(
    r"AF3 timing: search=(?:\d+s|-) inference=(?:\d+s|-) "
    r"total=(?:(\d+)s|-) status=(?:success|failed)"
)


def _duration(info: Optional[dict]) -> Optional[int]:
    if info is None:
        return None
    try:
        seconds = float(info.get("wallclock_duration"))
        if seconds >= 0:
            return int(seconds)
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        start, end = (
            datetime.fromisoformat(info[key].replace("Z", "+00:00"))
            for key in ("start_time", "end_time")
        )
        return max(0, int((end - start).total_seconds()))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def format_timing(search: Optional[dict], inference: Optional[dict], *, succeeded: bool) -> str:
    stages = [(info, _duration(info)) for info in (search, inference)]
    total = None if any(info is not None and seconds is None for info, seconds in stages) else sum(
        seconds or 0 for _, seconds in stages
    )

    def field(seconds: Optional[int]) -> str:
        return "-" if seconds is None else f"{seconds}s"

    status = "success" if succeeded else "failed"
    return (
        f"AF3 timing: search={field(stages[0][1])} inference={field(stages[1][1])} "
        f"total={field(total)} status={status}"
    )
