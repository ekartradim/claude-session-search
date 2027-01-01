"""Writes small invented Claude Code session logs, in the format Claude Code itself uses."""
import json
import re
from pathlib import Path


def project_log_folder(home, project):
    """The folder in which Claude Code keeps the logs of sessions started in `project`."""
    return home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(project).resolve()))


def message(role, text, ts):
    """One typed or spoken message. Claude Code logs user text as a string, Claude's as blocks."""
    content = text if role == "user" else [{"type": "text", "text": text}]
    return {"type": role, "timestamp": ts, "message": {"role": role, "content": content}}


def tool_result(output, ts):
    block = {"type": "tool_result", "tool_use_id": "toolu_1", "content": output}
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": [block]}}


def queued_prompt(text, ts):
    """What the user typed while Claude was still working."""
    return {"type": "attachment", "timestamp": ts,
            "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": text}}


def generated_title(text):
    return {"type": "ai-title", "aiTitle": text}


def typed_title(text):
    return {"type": "custom-title", "customTitle": text}


def append(log, records, cwd=None):
    """Adds records to a log. Claude Code writes the working folder into every message record."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as file:
        file.writelines(json.dumps({**r, "cwd": str(cwd)} if cwd and "timestamp" in r else r, ensure_ascii=False) + "\n"
                        for r in records)
    return log
