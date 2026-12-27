"""Offline tests for codex_bridge.py using a fake codex binary."""
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "codex_bridge.py"

FAKE = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    args = sys.argv[1:]
    log = os.environ["FAKE_LOG"]
    with open(log, "a") as f:
        f.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                            "codex_home": os.environ.get("CODEX_HOME"),
                            "leak": [k for k in os.environ if k.startswith(("ANTIGRAVITY_", "CODEX_THREAD"))],
                            "stdin": sys.stdin.read()}) + "\\n")
    out = args[args.index("-o") + 1]
    thread = args[-2] if "resume" in args else "01a2b5e1-0000-7000-8000-00000000abcd"
    mode = os.environ.get("FAKE_MODE", "ok")
    print(json.dumps({"type": "thread.started", "thread_id": thread}), flush=True)
    if mode == "slow":
        time.sleep(3)
    if mode == "fail":
        print(json.dumps({"type": "turn.failed", "error": {"message": "boom"}}), flush=True)
        sys.exit(1)
    print(json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}}))
    print(json.dumps({"type": "item.completed", "item": {"type": "file_change",
          "changes": [{"path": "a.txt", "kind": "add"}]}}))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "完成：已处理"}}))
    print(json.dumps({"type": "turn.completed"}))
    open(out, "w").write("完成：已处理")
    """)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "codex"
        self.fake.write_text(FAKE)
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IEXEC)
        self.work = self.tmp / "work dir"
        self.work.mkdir()
        self.log = self.tmp / "calls.jsonl"
        self.env = {**os.environ, "CODEX_BRIDGE_BIN": str(self.fake),
                    "CODEX_BRIDGE_STATE": str(self.tmp / "state"),
                    "CODEX_BRIDGE_HOME": str(self.tmp / "home/.codex"),
                    "ANTIGRAVITY_CONVERSATION_ID": "conv-0001", "ANTIGRAVITY_CSRF_TOKEN": "secret",
                    "CODEX_THREAD_ID": "should-not-leak", "FAKE_LOG": str(self.log)}

    def run_bridge(self, *args, body=None, **env):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=self.work,
                              input=body, text=True, capture_output=True,
                              env={**self.env, **env}, timeout=60)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_send_then_resume_same_thread(self):
        first = self.run_bridge("send", body="请检查项目")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Codex：\n完成：已处理", first.stdout)
        self.assertIn("codex://threads/01a2b5e1-0000-7000-8000-00000000abcd", first.stdout)
        self.assertIn("add a.txt", first.stdout)
        call = self.calls()[0]
        self.assertNotIn("resume", call["argv"])
        self.assertIn("read-only", call["argv"])
        self.assertEqual(call["cwd"], str(self.work.resolve()))
        self.assertEqual(call["codex_home"], str(self.tmp / "home/.codex"))
        self.assertEqual(call["leak"], [])
        self.assertIn("请检查项目", call["stdin"])
        self.assertIn("Antigravity 交互约定", call["stdin"])

        second = self.run_bridge("send", body="继续")
        self.assertEqual(second.returncode, 0, second.stderr)
        call = self.calls()[1]
        self.assertIn("resume", call["argv"])
        self.assertEqual(call["argv"][-2], "01a2b5e1-0000-7000-8000-00000000abcd")
        self.assertNotIn("-c", call["argv"])
        self.assertNotIn("Antigravity 交互约定", call["stdin"])

        third = self.run_bridge("send", "--new", "--write", body="新任务")
        call = self.calls()[2]
        self.assertNotIn("resume", call["argv"])
        self.assertIn("workspace-write", call["argv"])

    def test_explicit_sandbox_on_resume(self):
        self.run_bridge("send", body="a")
        self.run_bridge("send", "--write", body="b")
        call = self.calls()[1]
        self.assertIn('sandbox_mode="workspace-write"', call["argv"])

    def test_failure_reports_error(self):
        result = self.run_bridge("send", body="x", FAKE_MODE="fail")
        self.assertEqual(result.returncode, 1)
        self.assertIn("boom", result.stdout)

    def test_wait_timeout_then_receive(self):
        result = self.run_bridge("send", "--wait", "0", body="慢任务", FAKE_MODE="slow")
        self.assertEqual(result.returncode, 75, result.stderr)
        ticket = result.stderr.split("票据 ")[1].split()[0]
        busy = self.run_bridge("send", body="插队")
        self.assertEqual(busy.returncode, 1)
        self.assertIn("仍有任务在运行", busy.stderr)
        received = self.run_bridge("receive", ticket, "--wait", "20")
        self.assertEqual(received.returncode, 0, received.stdout + received.stderr)
        self.assertIn("完成：已处理", received.stdout)
        default = self.run_bridge("receive")
        self.assertIn("完成：已处理", default.stdout)

    def test_context_progress_reset(self):
        self.run_bridge("send", body="a")
        context = json.loads(self.run_bridge("context").stdout)
        self.assertEqual(context["codex_thread"], "codex://threads/01a2b5e1-0000-7000-8000-00000000abcd")
        self.assertIn("completed", self.run_bridge("progress").stdout)
        self.assertIn("已解除绑定", self.run_bridge("reset").stdout)
        self.run_bridge("send", body="b")
        self.assertNotIn("resume", self.calls()[1]["argv"])

    def test_attachment_listed(self):
        note = self.tmp / "note.md"
        note.write_text("hello")
        image = self.tmp / "shot.png"
        image.write_bytes(b"\x89PNG")
        self.run_bridge("send", "--attach", str(note), "--attach", str(image), body="看附件")
        call = self.calls()[0]
        self.assertIn(str(note.resolve()), call["stdin"])
        self.assertIn(str(image.resolve()), call["argv"])

    def test_chat_mode(self):
        rule = self.tmp / "GEMINI.md"
        rule.write_text("# Rules\n\n- keep me\n")
        env = {"CODEX_BRIDGE_RULE_FILE": str(rule)}
        self.assertEqual(self.run_bridge("mode", "status", **env).stdout.strip(), "antigravity")
        enabled = self.run_bridge("mode", "enable", **env)
        self.assertEqual(enabled.returncode, 0, enabled.stderr)
        self.assertEqual(self.run_bridge("mode", **env).stdout.strip(), "codex")
        other = self.run_bridge("mode", ANTIGRAVITY_CONVERSATION_ID="conv-0002", **env)
        self.assertEqual(other.stdout.strip(), "antigravity")
        text = rule.read_text()
        self.assertIn("- keep me", text)
        self.assertEqual(text.count("CODEX_CHAT_MODE_START"), 1)
        self.run_bridge("mode", "setup", **env)
        self.assertEqual(rule.read_text(), text)
        self.run_bridge("mode", "disable", **env)
        self.assertEqual(self.run_bridge("mode", **env).stdout.strip(), "antigravity")
        self.run_bridge("mode", "uninstall", **env)
        self.assertNotIn("CODEX_CHAT_MODE", rule.read_text())
        self.assertIn("- keep me", rule.read_text())
        no_conv = self.run_bridge("mode", "enable", ANTIGRAVITY_CONVERSATION_ID="", **env)
        self.assertEqual(no_conv.returncode, 1)

    def test_rejects_empty_body(self):
        result = self.run_bridge("send", body="  ")
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
