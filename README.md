# claude-session-search

A local SQLite FTS5 index over Claude Code session logs that indexes only the conversation, incrementally, so an agent can find what an earlier session decided.

Claude Code keeps a log of every session, but a new session knows nothing about the old ones. Searching the logs with grep works badly: most of their bytes are tool output, every line is a long JSON record, and the words you remember are rarely in the same message. This tool indexes only what you and Claude wrote to each other and ranks whole sessions, so the agent gets a short list of sessions and can read the right one.

![How it works: the refresh step reads new bytes from the session logs into one SQLite file per scope, and the search and show commands answer from that file. The raw command reads the logs directly. A session started inside one scope's folder cannot open another scope.](docs/diagrams/how-it-works.svg)

## Install

You need Python 3.9 or newer on Linux or macOS. There are no other dependencies.

As a Claude Code skill, so that Claude searches by itself when you say "we solved this before":

```sh
git clone https://github.com/ekartradim/claude-session-search
mkdir -p ~/.claude/skills
cp -r claude-session-search/skills/session-search ~/.claude/skills/
```

As a command for your own use, with [uv](https://docs.astral.sh/uv/) or pipx:

```sh
uv tool install git+https://github.com/ekartradim/claude-session-search
```

Both are the same single file, `session_search.py`, and share one index.

## Try it in a minute

The repository can create a throwaway home folder with three invented sessions, so you can look at the output without touching your own logs:

```sh
cd claude-session-search
python3 examples/demo_home.py /tmp/demo
alias demo='env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID HOME=/tmp/demo python3 skills/session-search/session_search.py'
demo search webhook retries
```

```
building the index for the first time...
2 sessions match, showing 2

7c1d0a52  2027-01-04..2027-01-04  -tmp-demo-work-shop
  title: Webhook retries  | matched: webhook, retries
   title: [Webhook] [retries]
  2027-01-04T09:12 user: Payment [webhooks] sometimes arrive twice. How should we handle [retries]?

b2f4e9c0  2027-01-06..2027-01-06  -tmp-demo-work-blog
  title: RSS feed  | matched: webhook
  2027-01-06T14:02 user: Add an RSS feed, and a [webhook] that rebuilds the site.
  2027-01-06T14:20 assistant: The feed is at /feed.xml and the [webhook] calls the build.

scope: general (not searched: acme), 0.0 s
```

Then read the session around the place that matched:

```sh
demo show 7c1d0a52 unique
```

```
/tmp/demo/.claude/projects/-tmp-demo-work-shop/7c1d0a52-3b1e-4f0a-9d53-0c6f1f0e2a11.jsonl
2 messages

--- 2027-01-04T09:17 user
Agreed. Keep the ids for 30 days, then delete them.

--- 2027-01-04T09:31 assistant
Done: a unique event id column and a nightly cleanup.

scope: general (not searched: acme), 0.0 s
```

On your own logs, run `claude-session-search search <terms>`, or ask Claude about something from an earlier session.

## Commands

| Command | What it does |
| --- | --- |
| `search <terms>` | Ranks sessions by how many of the terms they contain, then by how rare and frequent those terms are. Filters: `--project`, `--since`, `--until`, `--limit`. |
| `show <id> [terms]` | Prints one session, or only the messages with the terms and their neighbours. The start of the id is enough. `--chars` sets the length. |
| `raw <text>` | Lists logs that contain an exact string anywhere, tool output included. It reads every log in the scope, so it is slow. |

Matching ignores case and diacritics, so `cafe` finds `café`. A single word of five or more letters also loses up to two letters at the end and matches as a prefix, so `migrations` finds `migration`. A quoted phrase such as `"partial index"` matches those words in that order.

## Keep some work separate

If you work for several clients, a search in one client's project should not bring up another client's conversation. List their folders in `~/.config/claude-session-search/config.json`:

```json
{
  "scopes": {
    "acme": ["~/work/acme"],
    "globex": ["~/work/globex", "~/notes/globex"]
  },
  "ignore": ["~/work/nightly-bot"]
}
```

- Each scope gets its own index file. Everything not listed is in the scope `general`. Without a config file, everything is.
- A call from inside a scope's folder searches only that scope and refuses any other. The same holds for a Claude Code session that was started there and has since moved to another folder, and for one started elsewhere that works there now. If those are two different scopes, nothing is opened.
- A call from anywhere else searches `general`. To search a scope from there, name it: `claude-session-search --scope acme search webhook`.
- Folders under `ignore` are not indexed at all.
- After you change the file, the next call in each scope moves the sessions. You do not have to rebuild anything.
- Folders must be absolute or start with `~/`. A mistake in the file stops the run, because a silently ignored scope would mix the sessions. So does a folder that does not exist and has no logs.

In the demo above, one of the three sessions belongs to the scope `acme`. That is why the search found two sessions and its last line says `not searched: acme`.

## How it works

1. Every call lists `~/.claude/projects/*/*.jsonl` (or the same under `CLAUDE_CONFIG_DIR`) and picks the logs of one scope. It compares the working folder written in the log with your configured folders, because the name of a log folder is ambiguous: `acme-tools` and `acme/tools` look the same in it.
2. For each log it compares the file size with the number of bytes already indexed and reads only the rest. A half-written last line waits for the next call. Logs that were deleted disappear from the index too. The refresh holds a database lock, so several agents can search at the same time.
3. From each record it keeps the text you typed, the text Claude wrote and the session title. It drops tool calls and results, images, thinking, compaction summaries, and the reminders that Claude Code injects into messages.
4. Terms are matched per message but scored per session, because the words of one topic are usually spread over several messages. A term that few sessions contain weighs more.
5. The session that runs the search is left out of its own results.

On my machine, 6,700 logs with 6.3 GB build in about 17 seconds into a 130 MB index. After that a search takes about 0.1 seconds, and `raw` over all logs about 6 seconds.

The index is in `~/.cache/claude-session-search/`, readable only by you. You can delete it at any time; the next call builds it again. Nothing is sent over the network.

## Limits

- Claude Code deletes old logs, by default after 30 days, and the index follows. Raise `cleanupPeriodDays` in Claude Code's `settings.json` if you want a longer memory.
- The log format is internal to Claude Code and can change in any release. This version was checked against Claude Code 2.1.358.
- Search is by words, not by meaning. It does not find a synonym.
- Scopes prevent accidents. They are not a security boundary: an agent that can read your home folder can read the logs and the index files directly, change the config file, or unset the variable described below. From outside every scope, any scope can be opened by name.
- To know where a session was started, the tool relies on `CLAUDE_CODE_SESSION_ID`, which Claude Code 2.1.358 sets for the commands it runs. In a shell without it, only the current folder counts. If it is set but the session has no log, a setup with scopes refuses to search.
- A session belongs to the folder it was started in, even if it later worked elsewhere.
- A log copied from another machine names folders that do not exist here. It goes to a scope only if its log folder name is exactly that of a scope's folder. If it only might belong to one, it is left out and the output says how many were.
- Subagent logs are not indexed. What a subagent reported is found only as far as the main conversation repeats it.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests run the script as a command in a temporary home folder with invented logs. They never read your own.

## License

MIT
