"""Runs the script the way an agent does: as a command, in a throwaway home with invented logs."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fake_logs import (append, generated_title, message, project_log_folder, queued_prompt, tool_result,
                       typed_title)

SCRIPT = Path(__file__).parent.parent / "skills/session-search/session_search.py"
SHOP_ID = "11111111-aaaa-4aaa-8aaa-000000000001"
BLOG_ID = "22222222-bbbb-4bbb-8bbb-000000000002"
ACME_ID = "33333333-cccc-4ccc-8ccc-000000000003"


class SessionSearchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.shop, self.blog, self.acme = (self.home / "work" / n for n in ("shop", "blog", "acme"))
        for folder in (self.shop, self.blog, self.acme):
            folder.mkdir(parents=True)

    def log(self, project, session_id):
        return project_log_folder(self.home, project) / f"{session_id}.jsonl"

    def write(self, project, session_id, *records):
        return append(self.log(project, session_id), records, cwd=project)

    def configure(self, settings):
        file = self.home / ".config/claude-session-search/config.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(settings if isinstance(settings, str) else json.dumps(settings), encoding="utf-8")

    def command(self, *args, session_id=None):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SESSION_ID")}
        env.update(HOME=str(self.home), PYTHONIOENCODING="utf-8")
        if session_id:
            env["CLAUDE_CODE_SESSION_ID"] = session_id
        return [sys.executable, str(SCRIPT), *args], env

    def run_tool(self, *args, cwd=None, session_id=None):
        command, env = self.command(*args, session_id=session_id)
        return subprocess.run(command, cwd=cwd or self.home, env=env, capture_output=True, text=True, encoding="utf-8")

    def find(self, *args, **options):
        result = self.run_tool("search", *args, **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assertRefused(self, result, reason):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(reason, result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class IndexTest(SessionSearchTest):
    def test_only_the_conversation_is_indexed(self):
        self.write(
            self.shop, SHOP_ID,
            message("user", "Why is checkout slow? <system-reminder>walrus</system-reminder>", "2027-01-02T10:00:00Z"),
            tool_result("pelican stack trace", "2027-01-02T10:01:00Z"),
            {**message("user", "flamingo", "2027-01-02T10:02:00Z"), "isMeta": True},
            {**message("user", "ostrich", "2027-01-02T10:02:00Z"), "isCompactSummary": True},
            {**message("assistant", "toucan", "2027-01-02T10:02:00Z"), "isSidechain": True},
            message("assistant", "A missing database index.", "2027-01-02T10:03:00Z"),
            queued_prompt("Also look at the basket.", "2027-01-02T10:04:00Z"))
        for indexed in ("checkout", "database", "basket"):
            self.assertIn("1 sessions match", self.find(indexed), indexed)
        for left_out in ("walrus", "pelican", "flamingo", "ostrich", "toucan"):
            self.assertIn("0 sessions match", self.find(left_out), left_out)

    def test_subagent_logs_are_left_out(self):
        folder = project_log_folder(self.home, self.shop) / SHOP_ID / "subagents"
        append(folder / "agent-1.jsonl", [message("assistant", "pelican", "2027-01-02T10:00:00Z")])
        self.assertIn("0 sessions match", self.find("pelican"))

    def test_a_refresh_reads_only_what_was_appended(self):
        log = self.write(self.shop, SHOP_ID, message("user", "pelican", "2027-01-02T10:00:00Z"))
        self.find("pelican")
        # Same length, other content: a refresh that read the old bytes again would notice.
        log.write_bytes(log.read_bytes().replace(b"pelican", b"ostrich"))
        self.write(self.shop, SHOP_ID, message("assistant", "flamingo", "2027-01-02T10:01:00Z"))
        self.assertIn("1 sessions match", self.find("flamingo"))
        self.assertIn("1 sessions match", self.find("pelican"))
        self.assertIn("0 sessions match", self.find("ostrich"))

    def test_a_half_written_line_is_taken_once_it_is_complete(self):
        log = self.write(self.shop, SHOP_ID, message("user", "pelican", "2027-01-02T10:00:00Z"))
        line = json.dumps(message("assistant", "flamingo", "2027-01-02T10:01:00Z"))
        with log.open("a") as file:
            file.write(line[:-20])
        self.assertIn("0 sessions match", self.find("flamingo"))
        with log.open("a") as file:
            file.write(line[-20:] + "\n")
        self.assertIn("1 sessions match", self.find("flamingo"))

    def test_rewritten_and_deleted_logs_leave_no_old_text(self):
        log = self.write(self.shop, SHOP_ID, message("user", "a long message about a pelican", "2027-01-02T10:00:00Z"))
        self.find("pelican")
        log.unlink()
        self.write(self.shop, SHOP_ID, message("user", "ostrich", "2027-01-02T10:00:00Z"))
        self.assertIn("0 sessions match", self.find("pelican"))
        self.assertIn("1 sessions match", self.find("ostrich"))
        log.unlink()
        self.assertIn("0 sessions match", self.find("ostrich"))

    def test_broken_lines_are_skipped(self):
        log = self.log(self.shop, SHOP_ID)
        log.parent.mkdir(parents=True)
        log.write_text('not json\n[]\n{"type": "user"}\n')
        self.write(self.shop, SHOP_ID, message("user", "pelican", "2027-01-02T10:00:00Z"))
        self.assertIn("1 sessions match", self.find("pelican"))

    def test_two_agents_refreshing_at_once_index_each_message_once(self):
        self.write(self.shop, SHOP_ID, *(message("user", f"pelican {n}", "2027-01-02T10:00:00Z") for n in range(3000)))
        command, env = self.command("search", "pelican")
        agents = [subprocess.Popen(command, env=env, cwd=self.home, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                  for _ in range(4)]
        for agent in agents:
            self.assertIn(b"scope: general", agent.communicate()[1])
        self.assertIn("\n3000 messages", self.run_tool("show", "1111").stdout)

    def test_the_index_is_readable_by_its_owner_only(self):
        self.write(self.shop, SHOP_ID, message("user", "pelican", "2027-01-02T10:00:00Z"))
        self.find("pelican")
        index = self.home / ".cache/claude-session-search/general.db"
        self.assertEqual(index.stat().st_mode & 0o077, 0)
        self.assertEqual(index.parent.stat().st_mode & 0o077, 0)


class SearchTest(SessionSearchTest):
    def setUp(self):
        super().setUp()
        self.write(self.shop, SHOP_ID,
                   generated_title("Checkout speed"),
                   message("user", "The café page needs two migrations.", "2027-01-02T10:00:00Z"),
                   message("assistant", "Use a partial index on orders.", "2027-01-02T10:01:00Z"))
        self.write(self.blog, BLOG_ID,
                   message("user", "Index the orders page, but only a partial one.", "2027-02-03T10:00:00Z"))

    def test_sessions_matching_more_terms_come_first(self):
        output = self.find("orders", "café")
        self.assertIn("2 sessions match", output)
        self.assertLess(output.index(SHOP_ID[:8]), output.index(BLOG_ID[:8]))
        self.assertIn("matched: orders, café", output)

    def test_a_phrase_matches_only_in_that_order(self):
        self.assertIn("2 sessions match", self.find("partial", "index"))
        output = self.find("partial index")
        self.assertIn("1 sessions match", output)
        self.assertIn(SHOP_ID[:8], output)

    def test_diacritics_case_and_word_endings_do_not_matter(self):
        for term in ("cafe", "CAFÉ", "cafe\u0301", "migration"):
            self.assertIn("1 sessions match", self.find(term), term)

    def test_punctuation_is_never_query_syntax(self):
        for term in ('"', "orders AND", "orders*", "text:orders", "(orders", "partial-index"):
            self.assertNotIn("Traceback", self.run_tool("search", "--", term).stderr, term)
        self.assertIn("1 sessions match", self.find("partial-index"))
        self.assertRefused(self.run_tool("search", "--", "???"), "no searchable terms")

    def test_filters(self):
        self.assertIn(SHOP_ID[:8], self.find("orders", "--project", "work/shop"))
        self.assertIn("1 sessions match", self.find("orders", "--project", "work/shop"))
        self.assertIn(BLOG_ID[:8], self.find("orders", "--since", "2027-02-01"))
        self.assertIn("1 sessions match", self.find("orders", "--since", "2027-02-01"))
        self.assertIn("1 sessions match", self.find("orders", "--until", "2027-02-01"))
        self.assertIn("2 sessions match, showing 1", self.find("orders", "--limit", "1"))

    def test_the_session_that_asks_is_not_an_answer(self):
        output = self.find("orders", session_id=BLOG_ID)
        self.assertIn("1 sessions match", output)
        self.assertIn(SHOP_ID[:8], output)

    def test_a_typed_title_outranks_a_generated_one_and_is_searchable(self):
        self.write(self.shop, SHOP_ID, typed_title("Pelican project"), generated_title("Something else"))
        self.assertIn("title: Pelican project", self.find("pelican"))


class ShowTest(SessionSearchTest):
    def setUp(self):
        super().setUp()
        words = ["one", "two", "pelican", "four", "five", "six"]
        self.write(self.shop, SHOP_ID, *(message("user" if n % 2 else "assistant", word, f"2027-01-02T10:0{n}:00Z")
                                         for n, word in enumerate(words)))

    def test_a_whole_session(self):
        output = self.run_tool("show", "1111").stdout
        self.assertIn("6 messages", output)
        self.assertLess(output.index("one"), output.index("six"))

    def test_only_the_neighbourhood_of_a_term(self):
        output = self.run_tool("show", "1111", "pelican").stdout
        self.assertIn("3 messages", output)
        self.assertIn("\ntwo\n", output)
        self.assertIn("\nfour\n", output)
        self.assertNotIn("\nfive\n", output)

    def test_a_cut_is_announced(self):
        output = self.run_tool("show", "1111", "--chars", "4").stdout
        self.assertIn("[message cut: 2 more characters", output)
        self.assertIn("[cut: 4 more messages", output)

    def test_an_unknown_or_ambiguous_id_is_refused(self):
        self.write(self.blog, SHOP_ID.replace("0001", "0009"), message("user", "x", "2027-01-02T10:00:00Z"))
        self.assertRefused(self.run_tool("show", "1111"), "2 sessions match")
        self.assertRefused(self.run_tool("show", "9999"), "0 sessions match")


class RawTest(SessionSearchTest):
    def test_tool_output_is_searched_as_an_exact_string(self):
        log = self.write(self.shop, SHOP_ID, tool_result('KeyError: "pelican"\nat line 3', "2027-01-02T10:00:00Z"))
        self.log(self.blog, BLOG_ID).parent.mkdir(parents=True)
        self.log(self.blog, BLOG_ID).touch()
        self.assertEqual(self.run_tool("raw", 'KeyError: "pelican"\nat').stdout.strip(), str(log))
        self.assertIn("no match", self.run_tool("raw", "keyerror").stdout)

    def test_the_session_that_asks_is_skipped(self):
        self.write(self.shop, SHOP_ID, tool_result("pelican", "2027-01-02T10:00:00Z"))
        self.assertIn("no match", self.run_tool("raw", "pelican", session_id=SHOP_ID).stdout)


class ScopeTest(SessionSearchTest):
    def setUp(self):
        super().setUp()
        self.configure({"scopes": {"acme": ["~/work/acme"]}})
        self.write(self.shop, SHOP_ID, message("user", "pelican in the shop", "2027-01-02T10:00:00Z"))
        self.acme_log = self.write(self.acme, ACME_ID, message("user", "pelican at acme", "2027-01-02T10:00:00Z"))

    def test_the_general_scope_never_sees_a_scoped_session(self):
        result = self.run_tool("search", "pelican")
        self.assertIn("1 sessions match", result.stdout)
        self.assertIn("in the shop", result.stdout)
        self.assertIn("not searched: acme", result.stderr)
        self.assertRefused(self.run_tool("show", "3333"), "0 sessions match")
        self.assertNotIn(str(self.acme_log), self.run_tool("raw", "pelican").stdout)
        db = sqlite3.connect(self.home / ".cache/claude-session-search/general.db")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE text LIKE '%acme%'").fetchone(), (0,))

    def test_a_scope_is_opened_by_name(self):
        output = self.run_tool("--scope", "acme", "search", "pelican").stdout
        self.assertIn("1 sessions match", output)
        self.assertIn("at acme", output)
        self.assertEqual(self.run_tool("--scope", "acme", "raw", "pelican").stdout.strip(), str(self.acme_log))
        self.assertRefused(self.run_tool("--scope", "typo", "search", "pelican"), "no scope 'typo'")

    def test_inside_a_scope_everything_else_is_closed(self):
        subfolder = self.acme / "api"
        subfolder.mkdir()
        result = self.run_tool("search", "pelican", cwd=subfolder)
        self.assertIn("at acme", result.stdout)
        self.assertNotIn("in the shop", result.stdout)
        for command in (("search", "pelican"), ("show", "1111"), ("raw", "pelican")):
            self.assertRefused(self.run_tool("--scope", "general", *command, cwd=self.acme), "stay closed here")

    def test_a_new_scope_takes_its_sessions_out_of_the_general_index(self):
        self.configure({})
        self.assertIn("2 sessions match", self.find("pelican"))
        self.configure({"scopes": {"acme": ["~/work/acme"]}})
        self.assertIn("1 sessions match", self.find("pelican"))

    def test_the_innermost_scope_wins(self):
        self.configure({"scopes": {"work": ["~/work"], "acme": ["~/work/acme"]}})
        self.assertIn("in the shop", self.run_tool("--scope", "work", "search", "pelican").stdout)
        self.assertIn("at acme", self.run_tool("--scope", "acme", "search", "pelican").stdout)
        self.assertIn("0 sessions match", self.find("pelican"))

    def test_ignored_folders_are_in_no_scope(self):
        self.configure({"ignore": ["~/work/shop"]})
        output = self.find("pelican")
        self.assertIn("1 sessions match", output)
        self.assertIn("at acme", output)
        self.assertNotIn(str(self.log(self.shop, SHOP_ID)), self.run_tool("raw", "pelican").stdout)

    def test_a_config_mistake_stops_the_run(self):
        mistakes = {"{": "not valid JSON", '{"scope": {}}': "only these keys", '{"scopes": []}': "must map",
                    '{"scopes": {"acme": "~/work/acme"}}': "list of folder paths",
                    '{"scopes": {"general": []}}': "cannot be a scope name",
                    '{"scopes": {"../acme": []}}': "cannot be a scope name"}
        for settings, reason in mistakes.items():
            self.configure(settings)
            self.assertRefused(self.run_tool("search", "pelican"), reason)

    def test_folders_with_the_same_encoded_name_stay_apart(self):
        nested, dashed = self.home / "work/acme/tools", self.home / "work/acme-tools"
        nested.mkdir()
        dashed.mkdir()
        self.assertEqual(self.log(nested, "x").parent, self.log(dashed, "x").parent)
        self.write(nested, "44444444-nested", message("user", "flamingo nested", "2027-01-02T10:00:00Z"))
        self.write(dashed, "55555555-dashed", message("user", "flamingo dashed", "2027-01-02T10:00:00Z"))
        general, acme = self.find("flamingo"), self.find("flamingo", cwd=self.acme)
        self.assertIn("1 sessions match", general)
        self.assertIn("flamingo] dashed", general)
        self.assertIn("1 sessions match", acme)
        self.assertIn("flamingo] nested", acme)
        self.assertIn("flamingo] dashed", self.find("flamingo", cwd=dashed))

    def test_a_log_keeps_the_scope_it_was_started_in(self):
        append(self.acme_log, [message("user", "flamingo", "2027-01-02T11:00:00Z")], cwd=self.shop)
        self.assertIn("0 sessions match", self.find("flamingo"))
        self.assertIn("1 sessions match", self.find("flamingo", cwd=self.acme))

    def test_a_copied_log_counts_only_when_its_folder_name_is_exact(self):
        elsewhere = "D:/other-machine"
        append(self.log(self.acme, "66666666-exact"),
               [message("user", "flamingo exact", "2027-01-02T10:00:00Z")], cwd=elsewhere)
        append(self.log(self.home / "work/acme-tools", "77777777-unclear"),
               [message("user", "flamingo unclear", "2027-01-02T10:00:00Z")], cwd=elsewhere)
        general = self.run_tool("search", "flamingo")
        self.assertIn("0 sessions match", general.stdout)
        self.assertIn("1 logs left out", general.stderr)
        acme = self.find("flamingo", cwd=self.acme)
        self.assertIn("1 sessions match", acme)
        self.assertIn("flamingo] exact", acme)

    def test_a_cd_does_not_open_another_scope(self):
        # The session was started inside acme and moved out.
        result = self.run_tool("search", "pelican", cwd=self.shop, session_id=ACME_ID)
        self.assertIn("scope: acme", result.stderr)
        self.assertNotIn("in the shop", result.stdout)
        for command in (("search", "pelican"), ("show", "1111"), ("raw", "pelican")):
            self.assertRefused(self.run_tool("--scope", "general", *command, cwd=self.shop, session_id=ACME_ID),
                               "stay closed here")
        # And the other way: started outside, now working in acme.
        self.assertRefused(self.run_tool("--scope", "general", "search", "pelican", cwd=self.acme, session_id=SHOP_ID),
                           "stay closed here")

    def test_a_session_between_two_scopes_opens_nothing(self):
        self.configure({"scopes": {"acme": ["~/work/acme"], "blog": ["~/work/blog"]}})
        self.assertRefused(self.run_tool("search", "pelican", cwd=self.blog, session_id=ACME_ID), "nothing is opened")

    def test_a_session_without_a_log_opens_nothing_once_there_are_scopes(self):
        self.assertRefused(self.run_tool("search", "pelican", session_id="unknown"), "nothing is opened")
        self.configure({})
        self.assertIn("2 sessions match", self.find("pelican", session_id="unknown"))

    def test_a_folder_that_cannot_be_right_stops_the_run(self):
        for key in ({"scopes": {"acme": ["%s"]}}, {"ignore": ["%s"]}):
            for folder, reason in (("work/acme", "must be an absolute path"), ("~/work/acmee", "does not exist")):
                self.configure(json.dumps(key) % folder)
                self.assertRefused(self.run_tool("search", "pelican"), reason)

    def test_a_deleted_folder_keeps_its_scope_while_it_has_logs(self):
        self.acme.rmdir()
        self.assertIn("1 sessions match", self.find("pelican"))
        self.assertIn("at acme", self.run_tool("--scope", "acme", "search", "pelican").stdout)

    def test_one_folder_cannot_be_in_two_scopes(self):
        self.configure({"scopes": {"acme": ["~/work/acme"], "other": ["~/work/../work/acme"]}})
        self.assertRefused(self.run_tool("search", "pelican"), "is in two scopes")

    def test_a_differently_cased_path_stays_in_the_scope(self):
        # As logged on a file system that ignores case; here the folder is gone, so nobody can say.
        cased = self.home / "work/ACME/api"
        append(self.log(cased, "88888888-cased"), [message("user", "flamingo", "2027-01-02T10:00:00Z")], cwd=cased)
        if (self.home / "work/ACME").exists():
            self.assertTrue((self.home / "work/ACME").samefile(self.acme))
        self.assertIn("0 sessions match", self.find("flamingo"))
        self.assertIn("1 sessions match", self.find("flamingo", cwd=self.acme))


if __name__ == "__main__":
    unittest.main()
