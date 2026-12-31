"""Conservative, non-renewing campaign reservations; no provider credentials."""

import math

from .cloud_resources import rendering_resources

TOTAL_CAP_USD = 50.0
PAID_CAP_USD = 20.0
OVERHEAD_RESERVE_USD = 5.0
MAX_CAMPAIGN_SECONDS = 6 * 3600
SESSION_SECONDS = 1200


def session_reserve(gpu, seconds=SESSION_SECONDS):
    if not 30 <= seconds <= SESSION_SECONDS:
        raise ValueError("Sessions must remain bounded to 30–1200 seconds")
    profile = rendering_resources(gpu)
    # Sandboxes use non-preemptible CPU/memory prices, not Function prices.
    rate = profile["gpu_usd_second"] + profile["cpu"] * 0.00003942 + profile["memory"] / 1024 * 0.00000667
    return math.ceil(((seconds + 60) * rate * 1.25 + 0.25) * 100) / 100


def reserve_next(record, metered, billed, gpu):
    values = [metered, billed, record["reserved_floor_usd"]]
    if not all(math.isfinite(value) and value >= 0 for value in values):
        raise ValueError("Invalid billing evidence; campaign stopped")
    reserve = session_reserve(gpu)
    floor = max(metered, record["reserved_floor_usd"])
    # Retain reservations even when provider billing has not caught up.
    if floor + reserve > TOTAL_CAP_USD - OVERHEAD_RESERVE_USD:
        raise RuntimeError("Total campaign budget exhausted")
    # Treat all new reservation as potentially paid: stricter than credit estimates.
    if billed + reserve > PAID_CAP_USD:
        raise RuntimeError("Paid campaign budget exhausted")
    return dict(record, reserved_floor_usd=round(floor + reserve, 6))


def commands_requested_stop(payload):
    import json

    return any(json.loads(line).get("action") == "stop" for line in payload.splitlines() if line.strip())
