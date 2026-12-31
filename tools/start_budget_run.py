"""Start/status/stop the fixed $50 total ieirodov14 campaign; never prints invites."""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from embernet.cloud_budget import reserve_next


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "resume", "status", "stop"))
    parser.add_argument("--campaign-id", default="")
    args = parser.parse_args()
    if os.environ.get("MODAL_PROFILE") != "ieirodov14":
        raise ValueError("This campaign is authorized only on ieirodov14")
    registry = modal.Dict.from_name("embernet-shared-control")
    if args.action not in ("start", "resume"):
        campaign_id = args.campaign_id or registry.get("budget-supervisor-lock")
        if not campaign_id:
            raise RuntimeError("No active campaign; pass its saved ID for history")
        if args.action == "stop":
            registry["budget-stop:" + campaign_id] = True
        print(json.dumps(registry.get("budget:" + campaign_id), indent=2))
        return
    if registry.get("budget-supervisor-lock"):
        raise RuntimeError("An existing campaign must finish or be stopped first")
    summary = modal.Workspace.from_context().billing.summary()
    previous_campaign = ""
    floor = 0
    if args.action == "resume":
        previous_campaign = args.campaign_id
        previous = registry["budget:" + previous_campaign]
        if not previous.get("ended_at") or previous["deadline"] <= time.time():
            raise ValueError("Previous campaign must have ended within its original deadline")
        floor = previous["reserved_floor_usd"]
    reserve_next(
        {"reserved_floor_usd": floor}, float(summary.metered_cost), float(summary.billed_cost), "RTX-PRO-6000"
    )
    campaign_id = "budget-20261101-" + uuid.uuid4().hex[:12]
    target = ROOT / "artifacts/embernet/cloud" / campaign_id
    target.mkdir(parents=True, exist_ok=False)
    call = modal.Function.from_name("embernet-budget", "supervise").spawn(campaign_id, previous_campaign)
    metadata = {
        "campaign_id": campaign_id,
        "function_call_id": call.object_id,
        "profile": "ieirodov14",
        "total_cap_usd": 50,
        "paid_cap_usd": 20,
        "started_at": time.time(),
        "watch_url": "https://ieirodov14--embernet-live-gateway.us-east.modal.run",
    }
    (target / "campaign.json").write_text(json.dumps(metadata, indent=2))
    with (target / "log-watch.log").open("w") as output:
        watcher = subprocess.Popen(
            [sys.executable, str(ROOT / "tools/watch_budget_logs.py"), campaign_id],
            cwd=ROOT,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    metadata["log_watch_pid"] = watcher.pid
    (target / "campaign.json").write_text(json.dumps(metadata, indent=2))
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
