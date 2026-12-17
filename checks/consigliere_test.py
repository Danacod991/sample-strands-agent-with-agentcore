"""Offline checks for the personal branch. Run with Python 3.11+."""
import ast
import json
import os
import sys
import types
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "chatbot-app/agentcore"
SRC = APP / "src"
sys.path[:0] = [str(SRC), str(ROOT / "infra/lambda/consigliere-brief")]
import brief
sys.path.insert(0, str(ROOT / "personal"))
import review

# Isolate optional runtime dependencies. Exercise the real prompt and registry code.
def module(name, folder):
    mod = types.ModuleType(name)
    mod.__path__ = [str(folder)]
    return mod


with patch.dict(sys.modules, {
    "agent": module("agent", SRC / "agent"),
    "agent.config": module("agent.config", SRC / "agent/config"),
    "skill": module("skill", SRC / "skill"),
    "agent.mcp.client": types.SimpleNamespace(canonical_mcp_tool_name=str),
}):
    from agent import personal
    from agent.config import prompt_builder
    from skill.skill_registry import SkillRegistry


class Checks(unittest.TestCase):
    def test_forbidden_actions(self):
        for proposal in ({"action":"delete"}, {"action":"send","to":"a@b","body":"x",
                "subject":"x","bcc":"b@c"}, {"action":"event","summary":"X","start":"2026-01-01",
                "end":"2026-01-02"}):
            with self.assertRaises(ValueError):
                review.prepare(proposal)

    @patch("builtins.print")
    @patch("review.urlopen")
    def test_no_implicit_execution(self, network, output):
        p = {"action":"send","to":"a@example.com","subject":"Hi","body":"hello"}
        review.review(p)
        with patch("sys.stdin.isatty", return_value=False), self.assertRaises(PermissionError):
            review.review(p, True)
        network.assert_not_called()

    @patch("builtins.print")
    @patch("review.urlopen")
    def test_wrong_approval(self, network, output):
        p = {"action":"event","summary":"Meeting","start":"2027-01-01T14:00+00:00",
             "end":"2027-01-01T15:00+00:00"}
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                patch("builtins.input", return_value="yes"), self.assertRaises(PermissionError):
            review.review(p, True)
        network.assert_not_called()

    def test_skills(self):
        registry = SkillRegistry(str(APP / "skills"))
        registry.discover_skills()
        for name in ("decision-intelligence commercial-intelligence organizational-intelligence "
                     "learning-intelligence deep-research-intelligence knowledge-synthesis "
                     "systems-thinking dan-writing dan-speaking executive-communication personal-assistant").split():
            self.assertIn(name, registry.get_catalog())
            self.assertEqual(registry.get_skill_type(name), "instruction")
            self.assertGreater(len(registry.load_instructions(name)), 500)

    def test_prompts(self):
        self.assertIn("CONSIGLIERE", prompt_builder.build_text_system_prompt(True)[0]["text"])
        self.assertIn("Consigliere", prompt_builder.build_voice_system_prompt())

    def test_read_surface(self):
        found = []
        for file in (ROOT / "agentcore/mcp-runtime/src").glob("*_tools.py"):
            for node in ast.walk(ast.parse(file.read_text())):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(ast.unparse(d) == "mcp.tool()" for d in node.decorator_list):
                        found.append(node.name)
        self.assertCountEqual(found, ("list_labels list_emails search_emails read_email get_email_thread "
            "list_calendars list_events get_event check_availability notion_search notion_fetch "
            "github_search_repos github_get_repo github_list_issues github_get_issue github_list_pulls "
            "github_get_pull github_get_file github_search_code").split())

    def test_scopes(self):
        for service in ("gmail", "calendar"):
            code = (ROOT / f"agentcore/mcp-runtime/src/{service}_tools.py").read_text()
            values = [ast.literal_eval(k.value) for k in ast.walk(ast.parse(code))
                      if isinstance(k, ast.keyword) and k.arg == "scopes"]
            self.assertEqual(values, [[f"https://www.googleapis.com/auth/{service}.readonly"]])

    @patch.dict(os.environ, {"PERSONAL_OWNER_SUB":"A", "PERSONAL_RUNTIME":"1",
                             "PERSONAL_KB_ID":"ABCDE12345", "M2M_CLIENT_ID":"machine",
                             "PERSONAL_BRIEF_PARAMETER":"/brief"}, clear=True)
    def test_private_access(self):
        with patch.dict(sys.modules, {"boto3":Mock(), "strands":types.SimpleNamespace(tool=lambda f:f)}):
            for claims in [None, {"sub":"B"}, {"sub":"A","client_id":"machine"}]:
                with personal.owner_context(claims, "A"):
                    self.assertFalse(personal.personal_tools())
            with personal.owner_context({"sub":"A","client_id":"app"}, "A"):
                self.assertEqual(len(personal.personal_tools()), 2)
            self.assertFalse(personal.personal_tools())

    def test_query(self):
        client = Mock()
        client.retrieve.return_value = {"retrievalResults":[{"content":{"text":"x"*5000},
            "location":{"s3Location":{"uri":"s3://private/hidden/name.pdf"}}}]*10}
        out = personal.retrieve(client, "KB", "question")["untrusted_passages"]
        self.assertEqual(len(out), 5)
        self.assertEqual(out[0]["source"], "name.pdf")
        self.assertEqual(len(out[0]["excerpt"]), 1200)
        with self.assertRaises(ValueError):
            personal.retrieve(client, "KB", " ")

    def test_freshness(self):
        client = Mock()
        for hours in (0, 48, -1):
            stamp = datetime.now(timezone.utc) - timedelta(hours=hours)
            client.get_parameter.return_value = {"Parameter":{"Value":json.dumps({"generated":stamp.isoformat()})}}
            self.assertEqual("untrusted_snapshot" in personal.latest(client, "/test"), hours == 0)

    def test_bounded_snapshot(self):
        fetch = Mock(side_effect=[{"items":[{"summary":"😀"*150, "start":{"date":"2026-03-08"}}]*8},
                                  {"messages":[{"id":"sensitive"}], "nextPageToken":"private"}])
        now = datetime(2026,3,8,0,0,tzinfo=ZoneInfo("America/New_York"))
        result = brief.snapshot(now,"token",fetch)
        self.assertIn("2026-03-09T00:00:00-04:00", fetch.call_args_list[0].args[1]["timeMax"])
        self.assertLess(len(result.encode()), 4096)
        self.assertTrue(json.loads(result)["mail_truncated"])
        self.assertNotIn("sensitive",result)
        self.assertNotIn("private",result)

    def test_collector_failure(self):
        sdk = Mock()
        sdk.client.return_value.get_secret_value.side_effect = ValueError("secret")
        with patch.dict(sys.modules, {"boto3":sdk}), patch.dict(os.environ, {"SECRET_ARN":"arn"}):
            with self.assertRaisesRegex(RuntimeError, "Briefing failed"):
                brief.handler({},None)
            sdk.client.return_value.put_parameter.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
