"""Decide whether the cloud run should refresh today, without a local machine."""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, time
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
EARLIEST_IST = time(11, 0)
STATUS_URL = "https://sushilsharma-art.github.io/fg-inventory-bot/status.json"


def plan_refresh(
    now: datetime, event: str, requested_date: str = "", live: dict | None = None
) -> tuple[date, bool, str]:
    local = now.astimezone(IST)
    target = date.fromisoformat(requested_date) if event == "workflow_dispatch" and requested_date else local.date()
    if event in {"schedule", "push"} and local.time() < EARLIEST_IST:
        return target, False, "Cloud recovery starts at 11:00 AM IST; no early or delayed prior-day rebuild."
    if event == "schedule" and live:
        if (
            live.get("report_date") == target.isoformat()
            and live.get("status") in {"success", "already-current"}
            and re.fullmatch(r"[a-fA-F0-9]{64}", str(live.get("payload_sha256")))
        ):
            return target, False, "The public snapshot is already current."
    return target, True, "Attempt a refresh from exact-date operational exports."


def read_public_status(now: datetime) -> dict:
    request = Request(
        f"{STATUS_URL}?schedule_check={int(now.timestamp())}",
        headers={"Cache-Control": "no-cache", "User-Agent": "fg-inventory-cloud-refresh"},
    )
    try:
        with urlopen(request, timeout=12) as response:
            value = json.load(response)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def main() -> None:
    now = datetime.now(IST)
    event = os.environ["GITHUB_EVENT_NAME"]
    requested_date = os.getenv("INPUT_RUN_DATE", "").strip()
    live = read_public_status(now) if event == "schedule" and now.time() >= EARLIEST_IST else {}
    run_date, should_build, reason = plan_refresh(now, event, requested_date, live)
    print(f"{run_date:%Y-%m-%d} IST: {reason}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"run_date={run_date:%Y-%m-%d}\nshould_build={str(should_build).lower()}\n")


if __name__ == "__main__":
    main()
