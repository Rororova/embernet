"""Deploy one bounded supervisor for the explicitly authorized $50 total campaign."""

import modal

app = modal.App("embernet-budget")
image = modal.Image.debian_slim(python_version="3.12").add_local_python_source("embernet")
volume = modal.Volume.from_name("embernet-live-logs", create_if_missing=True)


@app.function(
    image=image,
    cpu=(0.125, 0.25),
    memory=(256, 512),
    timeout=6 * 3600 + 180,
    retries=0,
    max_containers=1,
    scaledown_window=2,
    serialized=True,
    volumes={"/runs": volume},
)
def supervise(campaign_id, previous_campaign=""):
    import json
    import re
    import time
    from pathlib import Path

    import modal

    from embernet.cloud_budget import (
        MAX_CAMPAIGN_SECONDS,
        SESSION_SECONDS,
        commands_requested_stop,
        reserve_next,
        session_reserve,
    )
    from embernet.cloud_sessions import launch_session

    if not re.fullmatch(r"budget-[0-9]{8}-[0-9a-f]{12}", campaign_id):
        raise ValueError("Invalid campaign ID")
    registry = modal.Dict.from_name("embernet-shared-control")
    key = "budget:" + campaign_id
    if not registry.put("budget-supervisor-lock", campaign_id, skip_if_exists=True):
        raise RuntimeError("A budget supervisor already holds the campaign lock")
    target = Path("/runs/campaigns") / campaign_id
    target.mkdir(parents=True, exist_ok=True)
    record = {
        "campaign_id": campaign_id,
        "total_cap_usd": 50,
        "paid_cap_usd": 20,
        "overhead_reserve_usd": 5,
        "reserved_floor_usd": 0,
        "sessions": [],
        "started_at": time.time(),
        "deadline": time.time() + MAX_CAMPAIGN_SECONDS,
        "state": "starting",
        "stop_requested": False,
    }
    sandbox = None

    def save():
        # Stop requests live in a separate key, avoiding lost updates to this record.
        record["updated_at"] = time.time()
        registry[key] = record
        (target / "checkpoint.json").write_text(json.dumps(record, indent=2))
        volume.commit()

    def billing():
        summary = modal.Workspace.from_context().billing.summary()
        metered, billed = float(summary.metered_cost), float(summary.billed_cost)
        # reserve_next validates finiteness on each allocation; validate monitoring too.
        import math

        if not all(math.isfinite(v) and v >= 0 for v in (metered, billed)):
            raise ValueError("Invalid billing evidence")
        record["billing"] = {"metered_usd": metered, "billed_usd": billed, "checked_at": time.time()}
        return metered, billed

    try:
        if previous_campaign:
            previous = registry["budget:" + previous_campaign]
            if not previous.get("ended_at") or previous["deadline"] <= time.time():
                raise ValueError("Previous campaign must have ended within its original deadline")
            record["previous_campaign"] = previous_campaign
            record["deadline"] = min(record["deadline"], previous["deadline"])
            record["reserved_floor_usd"] = previous["reserved_floor_usd"]
        config = registry["config"]
        if config.get("world") != "city" or config.get("gpu") != "RTX-PRO-6000":
            raise ValueError("This authorized campaign is the verified RTX PRO 6000 city")
        metered, billed = billing()
        record["reserved_floor_usd"] = max(metered, record["reserved_floor_usd"])
        active = registry.get("active")
        if active:
            try:
                candidate = modal.Sandbox.from_id(active["sandbox_id"])
                if candidate.poll() is None:
                    sandbox = candidate
                    record["reserved_floor_usd"] += session_reserve(config["gpu"])
            except modal.exception.NotFoundError:
                pass
        # A voucher cannot launch a second session while the supervisor owns allocation.
        registry.pop("ticket", None)
        while time.time() < record["deadline"]:
            if registry.get("budget-stop:" + campaign_id):
                record["state"] = "operator stopped"
                break
            if sandbox is None:
                metered, billed = billing()
                try:
                    record = reserve_next(record, metered, billed, config["gpu"])
                except RuntimeError as error:
                    record["state"] = "budget exhausted"
                    record["reason"] = str(error)
                    break
                record["state"] = "launch reserved"
                save()  # Persist the charge BEFORE GPU allocation; failures consume it.
                active = launch_session(config, {"duration": SESSION_SECONDS})
                registry["active"] = active
                sandbox = modal.Sandbox.from_id(active["sandbox_id"])
            record["active"] = active
            record["state"] = "running"
            if not any(s["run_id"] == active["run_id"] for s in record["sessions"]):
                record["sessions"].append(dict(active, downloaded=False))
            save()
            last_billing = 0
            while sandbox.poll() is None:
                if registry.get("budget-stop:" + campaign_id) or time.time() >= record["deadline"]:
                    record["state"] = (
                        "operator stopped" if registry.get("budget-stop:" + campaign_id) else "deadline"
                    )
                    break
                if time.time() - last_billing >= 60:
                    metered, billed = billing()
                    last_billing = time.time()
                    if metered >= 45 or billed >= 18:
                        record["state"] = "billing stop reserve"
                        break
                    save()
                time.sleep(15)
            if record["state"] != "running":
                break
            # Do not renew failed sessions or an operator's End action.
            time.sleep(10)
            commands = b"".join(volume.read_file(active["run_id"] + "/commands.jsonl"))
            if commands_requested_stop(commands.decode()):
                record["state"] = "operator stopped"
                break
            report = json.loads(b"".join(volume.read_file(active["run_id"] + "/report.json")))
            if not report:
                raise RuntimeError("Missing native report; automatic renewal disabled")
            record["sessions"][-1]["completed"] = True
            record.pop("active", None)
            sandbox = None
            record["state"] = "between sessions"
            save()
        else:
            record["state"] = "deadline"
    except BaseException as error:
        record["state"] = "stopped"
        record["reason"] = str(error)[:300]
        print(json.dumps({"campaign_id": campaign_id, "state": record["state"], "reason": record["reason"]}))
        raise
    finally:
        try:
            if sandbox is not None and sandbox.poll() is None:
                sandbox.terminate()
        except (modal.exception.Error, OSError) as error:
            # Every Sandbox still has its independent 1260-second hard limit.
            record["cleanup_error"] = type(error).__name__
        finally:
            record["ended_at"] = time.time()
            save()
            if registry.get("budget-supervisor-lock") == campaign_id:
                registry.pop("budget-supervisor-lock", None)
    return record
