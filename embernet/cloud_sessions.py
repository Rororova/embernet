"""Shared native launch path, with one named world and fixed resource ceilings."""


def launch_session(config, ticket):
    import time
    import uuid

    import modal

    from .cloud_resources import rendering_resources

    duration = ticket["duration"]
    if not 30 <= duration <= 1200 or config.get("world", "city") not in ("city", "wildland"):
        raise ValueError("Invalid bounded session")
    resources = rendering_resources(config.get("gpu", "L40S"))
    run_id = "live-" + uuid.uuid4().hex[:12]
    sandbox = modal.Sandbox.create(
        "python",
        "-m",
        "embernet.isaac.city_live",
        "--run-id",
        run_id,
        "--duration",
        str(duration),
        "--world",
        config.get("world", "city"),
        "--render-hz",
        "5" if config.get("world") == "wildland" else "15",
        app=modal.App.lookup("embernet-live"),
        name="shared-swarm",
        image=modal.Image.from_id(config["image_id"]),
        gpu=resources["gpu"],
        cpu=(resources["cpu"], resources["cpu"]),
        memory=(resources["memory"], resources["memory"]),
        timeout=duration + 60,
        encrypted_ports=[8000],
        volumes={
            "/runs": modal.Volume.from_name("embernet-live-logs", create_if_missing=True),
            "/opt/nvidia-wildland": modal.Volume.from_name("embernet-wildland-assets"),
        },
        env={"EMBERNET_CONTROL_HASH": config["control_hash"]},
    )
    return {
        "sandbox_id": sandbox.object_id,
        "run_id": run_id,
        "url": sandbox.tunnels()[8000].url.rstrip("/"),
        "expires_at": time.time() + duration + 60,
    }
