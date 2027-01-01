#!/usr/bin/env python3
"""Search past Claude Code sessions through a small local full-text index.

Raw session logs are mostly tool output, attachments and images. Only what the user and
Claude wrote to each other is indexed, so a query reads megabytes instead of gigabytes.
Every call first indexes just the bytes appended since the last call, so no background
service is needed.

Work that must not mix (for example two clients) can be split into scopes in the config file.
Each scope has its own index file and one call only ever opens one index.

Standard library only, plain output: the reader is an agent and there is no venv to set up.
"""
import argparse
import json
import math
import mmap
import os
import re
import sqlite3
import sys
import time
import unicodedata
from pathlib import Path

PROJECTS_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
INDEX_DIR = Path.home() / ".cache/claude-session-search"
CONFIG_FILE = Path.home() / ".config/claude-session-search/config.json"
CONFIG_KEYS = {"scopes", "ignore"}
GENERAL_SCOPE = "general"
SCOPE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
INJECTED_BLOCK = re.compile(r"<(system-reminder|task-notification|local-command-\w+)\b.*?</\1>", re.S)
CPU_NICENESS = 10
RAW_SEARCH_TIMEOUT_SECONDS = 90
LOCK_TIMEOUT_SECONDS = 60
SNIPPET_TOKENS = 28
SNIPPETS_PER_SESSION = 2
MIN_STEM_LENGTH = 4
MAX_ENDING_LENGTH = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
    path TEXT PRIMARY KEY, id TEXT, project TEXT, title TEXT, title_rank INTEGER DEFAULT 0,
    first_ts TEXT, last_ts TEXT, indexed_bytes INTEGER DEFAULT 0);
CREATE VIRTUAL TABLE IF NOT EXISTS messages USING fts5(
    text, session UNINDEXED, ts UNINDEXED, role UNINDEXED,
    tokenize="unicode61 remove_diacritics 2");
"""


def encode_path(path):
    """Claude Code names a project's log folder by replacing non-alphanumerics with '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def is_inside(encoded_path, encoded_folder):
    return encoded_path == encoded_folder or encoded_path.startswith(encoded_folder + "-")


class Config:
    """Which folders belong to which scope, and which are not indexed at all.

    A mistake here would silently put separated work into the general index, so anything
    unexpected in the file stops the run.
    """

    def __init__(self, file):
        settings = {}
        if file.exists():
            try:
                settings = json.loads(file.read_text(encoding="utf-8"))
            except ValueError as error:
                sys.exit(f"{file} is not valid JSON: {error}")
            if not isinstance(settings, dict) or settings.keys() - CONFIG_KEYS:
                sys.exit(f"{file}: expected an object with only these keys: {', '.join(sorted(CONFIG_KEYS))}")

        def encoded_folders(folders, key):
            if not isinstance(folders, list) or not all(isinstance(f, str) and f for f in folders):
                sys.exit(f"{file}: {key} must be a list of folder paths")
            return [encode_path(Path(f).expanduser().resolve()) for f in folders]

        scopes = settings.get("scopes", {})
        if not isinstance(scopes, dict):
            sys.exit(f"{file}: scopes must map a scope name to a list of folder paths")
        for name in scopes:
            if name == GENERAL_SCOPE or not SCOPE_NAME.fullmatch(name):
                sys.exit(f"{file}: {name!r} cannot be a scope name")
        self.scope_folders = {name: encoded_folders(folders, name) for name, folders in scopes.items()}
        self.ignored_folders = encoded_folders(settings.get("ignore", []), "ignore")

    def scope_of(self, encoded_path):
        # The longest folder wins, so a scope may sit inside another scope's folder.
        matches = [(len(folder), name) for name, folders in self.scope_folders.items()
                   for folder in folders if is_inside(encoded_path, folder)]
        return max(matches)[1] if matches else GENERAL_SCOPE

    def session_files(self, scope):
        # One level deep on purpose: subagent logs sit deeper and only repeat their parent's work.
        return [p for p in PROJECTS_DIR.glob("*/*.jsonl")
                if self.scope_of(p.parent.name) == scope
                and not any(is_inside(p.parent.name, folder) for folder in self.ignored_folders)]


def message_text(record):
    if (record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain")
            or not record.get("timestamp")):
        return ""
    content = (record.get("message") or {}).get("content")
    attachment = record.get("attachment") or {}
    # What the user types while Claude is working is logged as an attachment, not a message.
    if attachment.get("type") == "queued_command" and attachment.get("commandMode") == "prompt":
        content = attachment.get("prompt")
    if isinstance(content, list):
        content = "\n".join(b.get("text") or "" for b in content
                            if isinstance(b, dict) and b.get("type") == "text")
    return INJECTED_BLOCK.sub("", content or "").strip()


def update_index(db, files):
    # Taken before the offsets are read: two agents refreshing at once would otherwise both
    # index the same new bytes.
    db.execute("BEGIN IMMEDIATE")
    known = dict(db.execute("SELECT path, indexed_bytes FROM sessions"))
    current = {str(p): p for p in files}

    def forget(path):
        db.execute("DELETE FROM messages WHERE session = ?", (path,))
        db.execute("DELETE FROM sessions WHERE path = ?", (path,))

    for path in known.keys() - current.keys():
        forget(path)

    for path, file in current.items():
        try:
            size = file.stat().st_size
            offset = known.get(path, 0)
            if size == offset:
                continue
            if size < offset:  # the log was rewritten, so the stored offset means nothing
                forget(path)
                offset = 0
            with file.open("rb") as log:
                db.execute("INSERT OR IGNORE INTO sessions(path, id, project) VALUES (?,?,?)",
                           (path, file.stem, file.parent.name))
                log.seek(offset)
                for line in log:
                    if not line.endswith(b"\n"):  # still being written; take it next time
                        break
                    offset += len(line)
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    kind = record.get("type")
                    title = record.get("customTitle") or record.get("aiTitle")
                    if title:
                        # Stored as a message too, so that titles are searchable.
                        if db.execute("SELECT title IS NOT ? FROM sessions WHERE path=?", (title, path)).fetchone()[0]:
                            db.execute("INSERT INTO messages VALUES (?,?,?,?)",
                                       (title, path, record.get("timestamp") or "", "title"))
                        # A title typed by the user outranks a generated one.
                        rank = 2 if kind == "custom-title" else 1
                        db.execute("UPDATE sessions SET title=?, title_rank=? WHERE path=? AND title_rank<=?",
                                   (title, rank, path, rank))
                    if kind not in ("user", "assistant", "attachment"):
                        continue
                    text = message_text(record)
                    if text:
                        ts = record["timestamp"]
                        db.execute("INSERT INTO messages VALUES (?,?,?,?)",
                                   (text, path, ts, "user" if kind == "attachment" else kind))
                        db.execute("UPDATE sessions SET first_ts=COALESCE(first_ts,?), last_ts=? WHERE path=?",
                                   (ts, ts, path))
            db.execute("UPDATE sessions SET indexed_bytes=? WHERE path=?", (offset, path))
        except OSError as error:
            print(f"skipped {path}: {error}", file=sys.stderr)
    db.commit()


def open_index(config, scope):
    INDEX_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    index_path = INDEX_DIR / f"{scope}.db"
    if not index_path.exists():
        print("building the index for the first time...", file=sys.stderr)
        index_path.touch(mode=0o600)
    db = sqlite3.connect(index_path, timeout=LOCK_TIMEOUT_SECONDS)
    db.executescript(SCHEMA)
    update_index(db, config.session_files(scope))
    return db


def match_expression(term):
    """Turn one search term into an FTS5 expression that tolerates word endings.

    'migrations' must also find 'migration', so long words lose their ending and match as a
    prefix. A term with several words is an exact phrase.
    """
    words = re.findall(r"\w+", unicodedata.normalize("NFC", term))
    if len(words) != 1:
        return '"' + " ".join(words) + '"' if words else None
    word = words[0]
    if any(c.isdigit() for c in word) or len(word) < MIN_STEM_LENGTH:
        return f'"{word}"'
    ending = min(MAX_ENDING_LENGTH, len(word) - MIN_STEM_LENGTH)
    return f'"{word[:len(word) - ending]}"*'


def search(db, args):
    expressions = {t: e for t in args.terms if (e := match_expression(t))}
    if not expressions:
        sys.exit("no searchable terms")
    sessions = {row[0]: row[1:] for row in db.execute(
        "SELECT path, id, project, title, first_ts, last_ts FROM sessions WHERE first_ts IS NOT NULL")}
    current_session = os.environ.get("CLAUDE_CODE_SESSION_ID")

    def wanted(path):
        if path not in sessions:
            return False
        session_id, project, _, first_ts, last_ts = sessions[path]
        return (session_id != current_session
                and (not args.project or encode_path(args.project).lower() in project.lower())
                and (not args.since or last_ts[:10] >= args.since)
                and (not args.until or first_ts[:10] <= args.until))

    # Terms rarely share one message, so they are combined per session: rare terms weigh more.
    scores, matched = {}, {}
    for term, expression in expressions.items():
        hits = db.execute("SELECT session, count(*) FROM messages WHERE messages MATCH ? GROUP BY session",
                          (expression,)).fetchall()
        rarity = math.log(1 + len(sessions) / (1 + len(hits)))
        for path, count in hits:
            if wanted(path):
                scores[path] = scores.get(path, 0) + rarity * (1 + math.log(count))
                matched.setdefault(path, []).append(term)
    ranked = sorted(scores, key=lambda p: (len(matched[p]), scores[p]), reverse=True)
    print(f"{len(ranked)} sessions match, showing {min(len(ranked), args.limit)}")
    any_term = " OR ".join(expressions.values())
    for path in ranked[:args.limit]:
        session_id, project, title, first_ts, last_ts = sessions[path]
        print(f"\n{session_id[:8]}  {first_ts[:10]}..{last_ts[:10]}  {project}\n"
              f"  title: {title or '-'}  | matched: {', '.join(matched[path])}")
        for ts, role, snippet in db.execute(
                "SELECT ts, role, snippet(messages, 0, '[', ']', '…', ?) FROM messages "
                "WHERE messages MATCH ? AND session = ? ORDER BY rank LIMIT ?",
                (SNIPPET_TOKENS, any_term, path, SNIPPETS_PER_SESSION)):
            print(f"  {ts[:16]} {role}: {' '.join(snippet.split())}")


def show(db, args):
    paths = [r[0] for r in db.execute("SELECT path FROM sessions WHERE id LIKE ? || '%'", (args.session,))]
    if len(paths) != 1:
        sys.exit(f"{len(paths)} sessions match id {args.session!r}")
    messages = db.execute("SELECT rowid, ts, role, text FROM messages WHERE session = ? ORDER BY rowid",
                          paths).fetchall()
    expressions = [e for t in args.terms if (e := match_expression(t))]
    if expressions:
        hits = {r[0] for r in db.execute("SELECT rowid FROM messages WHERE messages MATCH ? AND session = ?",
                                         (" OR ".join(expressions), paths[0]))}
        # Neighbours are kept because the question and its answer rarely share a keyword.
        keep = {i + d for i, m in enumerate(messages) if m[0] in hits for d in (-1, 0, 1)}
        messages = [m for i, m in enumerate(messages) if i in keep]
    print(f"{paths[0]}\n{len(messages)} messages")
    remaining = args.chars
    for position, (_, ts, role, text) in enumerate(messages):
        if remaining <= 0:
            print(f"\n[cut: {len(messages) - position} more messages; narrow the terms or raise --chars]")
            break
        clipped = text[:remaining]
        print(f"\n--- {ts[:16]} {role}\n{clipped}")
        if len(clipped) < len(text):
            print(f"[message cut: {len(text) - len(clipped)} more characters; raise --chars]")
        remaining -= len(clipped)


def raw(files, args):
    if not args.text:
        sys.exit("nothing to search for")
    # Logs hold JSON, so a quote or a newline in the text is stored escaped.
    needle = json.dumps(args.text, ensure_ascii=False)[1:-1].encode()
    current_session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    deadline = time.monotonic() + RAW_SEARCH_TIMEOUT_SECONDS
    found = 0
    for position, file in enumerate(files):
        if time.monotonic() > deadline:
            sys.exit(f"raw search stopped after {RAW_SEARCH_TIMEOUT_SECONDS} s, {len(files) - position} logs not read")
        if file.stem == current_session:
            continue
        try:
            with file.open("rb") as log:
                if not os.fstat(log.fileno()).st_size:  # an empty file cannot be mapped
                    continue
                with mmap.mmap(log.fileno(), 0, access=mmap.ACCESS_READ) as content:
                    if content.find(needle) >= 0:
                        found += 1
                        print(file)
        except OSError as error:
            print(f"skipped {file}: {error}", file=sys.stderr)
    if not found:
        print("no match")


def run():
    config = Config(CONFIG_FILE)
    parser = argparse.ArgumentParser(prog="claude-session-search", description=__doc__.splitlines()[0])
    parser.add_argument("--scope", help="search this scope only (default: the scope of the current folder)")
    commands = parser.add_subparsers(dest="command", required=True)
    find = commands.add_parser("search", help="rank sessions by terms; quote a phrase to match it exactly")
    find.add_argument("terms", nargs="+")
    find.add_argument("--project", help="part of the project folder path")
    find.add_argument("--since", help="YYYY-MM-DD")
    find.add_argument("--until", help="YYYY-MM-DD")
    find.add_argument("--limit", type=int, default=8)
    read = commands.add_parser("show", help="read one session, optionally only around the terms")
    read.add_argument("session", help="session id or its beginning")
    read.add_argument("terms", nargs="*")
    read.add_argument("--chars", type=int, default=20000)
    exact = commands.add_parser("raw", help="list logs containing an exact string, tool output included (slow)")
    exact.add_argument("text")
    args = parser.parse_args()

    working_scope = config.scope_of(encode_path(os.getcwd()))
    inside_a_scope = working_scope != GENERAL_SCOPE
    if inside_a_scope and args.scope not in (None, working_scope):
        sys.exit(f"working in scope {working_scope}: other sessions stay closed here")
    if args.scope not in (None, GENERAL_SCOPE, *config.scope_folders):
        sys.exit(f"no scope {args.scope!r}, known scopes: {', '.join((GENERAL_SCOPE, *config.scope_folders))}")
    scope = args.scope or working_scope
    os.nice(CPU_NICENESS)
    started = time.monotonic()
    if args.command == "raw":
        raw(config.session_files(scope), args)
    else:
        db = open_index(config, scope)
        search(db, args) if args.command == "search" else show(db, args)
    unsearched = [s for s in (GENERAL_SCOPE, *config.scope_folders) if s != scope]
    # Inside a scope even the names of the others stay out of the output.
    note = "" if not unsearched else " (other scopes closed)" if inside_a_scope else f" (not searched: {', '.join(unsearched)})"
    sys.stdout.flush()  # so that the scope line stays last when both streams share a pipe
    print(f"\nscope: {scope}{note}, {time.monotonic() - started:.1f} s", file=sys.stderr)


def main():
    try:
        run()
    except (sqlite3.Error, OSError) as error:
        sys.exit(f"session search failed: {error}")


if __name__ == "__main__":
    main()
