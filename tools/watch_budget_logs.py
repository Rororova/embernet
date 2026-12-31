"""Bounded local log downloader; the campaign itself runs independently in Modal."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import modal


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign_id")
    args = parser.parse_args()
    if os.environ.get("MODAL_PROFILE") != "ieirodov14" or not re.fullmatch(
        r"budget-[0-9]{8}-[0-9a-f]{12}", args.campaign_id
    ):
        raise ValueError("Invalid account or campaign")
    root = Path(__file__).resolve().parents[1]
    output = root / "artifacts/embernet/cloud" / args.campaign_id
    output.mkdir(parents=True, exist_ok=True)
    registry = modal.Dict.from_name("embernet-shared-control")
    deadline = time.monotonic() + 6 * 3600 + 600
    while time.monotonic() < deadline:
        try:
            record = registry.get("budget:" + args.campaign_id)
            if record:
                (output / "checkpoint.json").write_text(json.dumps(record, indent=2))
                for session in record["sessions"]:
                    run_id = session["run_id"]
                    manifest = root / "artifacts/embernet/cloud" / run_id / "download-manifest.json"
                    if not manifest.exists() and (session.get("completed") or record.get("ended_at")):
                        subprocess.run(
                            [sys.executable, str(root / "tools/download_live_logs.py"), run_id],
                            cwd=root,
                            timeout=300,
                            check=True,
                        )
                if record.get("ended_at"):
                    print(
                        json.dumps(
                            {
                                "campaign_id": args.campaign_id,
                                "state": record["state"],
                                "logs_downloaded": True,
                            }
                        ),
                        flush=True,
                    )
                    return
        except (modal.exception.ConnectionError, OSError, subprocess.SubprocessError) as error:
            print(json.dumps({"retrying_log_download": type(error).__name__}), flush=True)
        time.sleep(45)
    raise TimeoutError("Log watch reached its bounded deadline; logs remain in Modal Volume")


if __name__ == "__main__":
    main()
