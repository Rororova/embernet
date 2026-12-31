import json
from types import SimpleNamespace

import pytest

from embernet.cloud_budget import commands_requested_stop, reserve_next, session_reserve
from embernet.cloud_sessions import launch_session


def test_reserve_covers_sandbox_not_function_rates_and_cleanup():
    rate = 0.000842 + 12 * 0.00003942 + 64 * 0.00000667
    assert session_reserve("RTX-PRO-6000") >= (1200 + 60) * rate * 1.25 + 0.25
    with pytest.raises(ValueError):
        session_reserve("RTX-PRO-6000", 1201)


def test_lagging_billing_cannot_reuse_committed_reservations():
    record = {"reserved_floor_usd": 1}
    for _ in range(100):
        before = record["reserved_floor_usd"]
        try:
            record = reserve_next(record, 1, 0, "RTX-PRO-6000")
        except RuntimeError:
            break
        assert record["reserved_floor_usd"] > before
        assert record["reserved_floor_usd"] <= 45
    else:
        pytest.fail("Stale billing allowed unbounded allocations")


@pytest.mark.parametrize("metered,billed,floor", [(44, 0, 0), (0, 19, 0), (0, 0, 44)])
def test_either_actual_or_reserved_total_and_paid_limits_stop_allocation(metered, billed, floor):
    with pytest.raises(RuntimeError):
        reserve_next({"reserved_floor_usd": floor}, metered, billed, "RTX-PRO-6000")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1])
def test_unverifiable_billing_fails_closed(value):
    with pytest.raises(ValueError):
        reserve_next({"reserved_floor_usd": 0}, value, 0, "RTX-PRO-6000")


def test_native_end_is_terminal_and_malformed_command_logs_cannot_renew():
    assert commands_requested_stop(json.dumps({"action": "stop"}) + "\n")
    assert not commands_requested_stop(json.dumps({"action": "pause"}))
    with pytest.raises(json.JSONDecodeError):
        commands_requested_stop('{"action":')


def test_native_launch_limits_cpu_memory_time_and_shares_named_world(monkeypatch):
    import modal

    calls = []
    monkeypatch.setattr(modal.App, "lookup", lambda name: name)
    monkeypatch.setattr(modal.Image, "from_id", lambda value: value)
    monkeypatch.setattr(modal.Volume, "from_name", lambda name, **kwargs: name)
    sandbox = SimpleNamespace(
        object_id="sb-test", tunnels=lambda: {8000: SimpleNamespace(url="https://example.invalid/")}
    )
    monkeypatch.setattr(
        modal.Sandbox, "create", lambda *args, **kwargs: calls.append((args, kwargs)) or sandbox
    )
    result = launch_session(
        {"gpu": "RTX-PRO-6000", "world": "city", "image_id": "im-test", "control_hash": "hash"},
        {"duration": 1200},
    )
    _, options = calls[0]
    assert options["cpu"] == (12, 12)
    assert options["memory"] == (65536, 65536)
    assert options["timeout"] == 1260
    assert options["name"] == "shared-swarm"
    assert options["env"] == {"EMBERNET_CONTROL_HASH": "hash"}
    assert result["url"] == "https://example.invalid"
