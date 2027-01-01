#!/usr/bin/env python3
"""Creates a throwaway home folder with three invented sessions, to try the search without your own logs.

    python3 examples/demo_home.py /tmp/demo
    HOME=/tmp/demo python3 skills/session-search/session_search.py search webhook retries
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from fake_logs import append, generated_title, message, project_log_folder, tool_result

home = Path(sys.argv[1]).resolve()
if home.exists():
    sys.exit(f"{home} already exists")

SESSIONS = {
    ("work/shop", "7c1d0a52-3b1e-4f0a-9d53-0c6f1f0e2a11"): [
        generated_title("Webhook retries"),
        message("user", "Payment webhooks sometimes arrive twice. How should we handle retries?", "2027-01-04T09:12:00Z"),
        tool_result("ERROR duplicate key value violates unique constraint evt_id", "2027-01-04T09:13:00Z"),
        message("assistant", "Store the event id and ignore a webhook whose id is already there.", "2027-01-04T09:15:00Z"),
        message("user", "Agreed. Keep the ids for 30 days, then delete them.", "2027-01-04T09:17:00Z"),
        message("assistant", "Done: a unique event id column and a nightly cleanup.", "2027-01-04T09:31:00Z"),
    ],
    ("work/blog", "b2f4e9c0-51aa-4c1b-8a57-6a1d3c9e7f22"): [
        generated_title("RSS feed"),
        message("user", "Add an RSS feed, and a webhook that rebuilds the site.", "2027-01-06T14:02:00Z"),
        message("assistant", "The feed is at /feed.xml and the webhook calls the build.", "2027-01-06T14:20:00Z"),
    ],
    ("work/acme", "e85a7d13-9c44-4e6f-b0b8-2f7c5d8a1b33"): [
        generated_title("Acme webhook contract"),
        message("user", "Acme wants webhook retries with exponential backoff.", "2027-01-07T11:00:00Z"),
        message("assistant", "Five attempts, from one second up to sixteen.", "2027-01-07T11:05:00Z"),
    ],
}
for (project, session_id), records in SESSIONS.items():
    (home / project).mkdir(parents=True)
    append(project_log_folder(home, home / project) / f"{session_id}.jsonl", records, cwd=home / project)

config = home / ".config/claude-session-search/config.json"
config.parent.mkdir(parents=True)
config.write_text(json.dumps({"scopes": {"acme": ["~/work/acme"]}}, indent=2) + "\n")
print(f"demo home ready: {home}")
