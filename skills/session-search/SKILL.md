---
name: session-search
description: Search every past Claude Code conversation on this machine, across projects, through a fast local index. Use when the user refers to something from an earlier session ("we solved this before", "find the session where...", "what did we decide about..."), or when a task needs what an earlier conversation decided.
---

# Session search

The session logs are mostly tool output and can reach gigabytes. The index holds only the conversation, so go through the script for every history lookup, including follow-up reads of one session.

Script: `python3 ~/.claude/skills/session-search/session_search.py <search|show|raw>` (`--help` lists the filters). If this skill is installed elsewhere, the script is next to this file. It refreshes the index itself on each call; the first call builds it, which can take a minute on a long history.

## Steps

1. **Search** with 2 to 4 distinctive terms: names, products, libraries, ticket numbers.
   `search webhook retries stripe --since 2027-01-01`
   Terms are independent: sessions matching more of them rank first. Diacritics, case and word endings are handled, so give each word once. Quote a phrase to match it exactly.
   Done when a snippet shows the topic itself. A topic often spans several sessions, so collect every one whose snippet fits.

2. **Read around the hits** in each collected session.
   `show 7c1d0a52 webhook retries`
   Without terms it prints the session from the start. Raise `--chars` when the output says it was cut.
   Done when every collected session has been read around its hits.

3. **Answer** with the date and project of each session used. Where sessions disagree, the later one wins; say so. A session records what was true then, so check facts that may have changed against the current source.

## When search finds nothing

Go down this list and stop at the first hit:

1. Other words for the same thing: a synonym, the other language the user works in, the person instead of the topic.
2. `raw "<exact string>"` for text that only appeared in tool output, such as an ID or an error message. It reads all the logs (slow), so run it once with one rare string.

Report "not found" together with the terms tried.

## Scopes

The user can separate work that must not mix, such as two clients. Each scope has its own index, and the last line of output says which scope was searched. Use `--scope <name>` before the command (`--scope acme search ...`) only when the request is about that scope, and keep what you find inside that scope's work. From inside a scope's folder the script opens only that scope: when it refuses another one, tell the user instead of working around it.

Scopes are set by the user in `~/.config/claude-session-search/config.json`.
