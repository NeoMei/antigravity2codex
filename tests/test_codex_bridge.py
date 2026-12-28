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
    mode = os.environ.get("FAKE_MODE", "ok")
    records = []
    thread = "01a2b5e1-0000-7000-8000-00000000abcd"
    for line in sys.stdin:
        msg = json.loads(line)
        records.append(msg)
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            resp = {"id": rid, "result": {"userAgent": "fake"}}
            print(json.dumps(resp), flush=True)
        elif method == "initialized":
            continue
        elif method == "thread/start":
            print(json.dumps({"id": rid, "result": {"thread": {"id": thread, "source": "vscode"}}}), flush=True)
        elif method == "thread/resume":
            thread = params["threadId"]
            print(json.dumps({"id": rid, "result": {"thread": {"id": thread, "source": "vscode"}}}), flush=True)
        elif method == "thread/name/set":
            print(json.dumps({"id": rid, "result": {}}), flush=True)
        elif method == "turn/start":
            with open(log, "a") as f:
                f.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                                    "codex_home": os.environ.get("CODEX_HOME"),
                                    "leak": [k for k in os.environ if k.startswith(("ANTIGRAVITY_", "CODEX_THREAD"))],
                                    "requests": records}) + "\\n")
            print(json.dumps({"id": rid, "result": {"turn": {"id": "turn-1", "status": "inProgress"}}}), flush=True)
            if mode == "slow":
                time.sleep(3)
            if mode == "approval":
                print(json.dumps({"id": 99, "method": "item/commandExecution/requestApproval",
                                  "params": {"command": "rm -rf /"}}), flush=True)
                reply = json.loads(sys.stdin.readline())
                with open(log, "a") as f:
                    f.write(json.dumps({"approval_reply": reply}) + "\\n")
            if mode == "fail":
                print(json.dumps({"method": "turn/completed", "params": {
                    "threadId": thread,
                    "turn": {"id": "turn-1", "status": "failed", "error": {"message": "boom"}}
                }}), flush=True)
                sys.exit(0)
            print(json.dumps({"method": "item/completed", "params": {
                "threadId": thread, "turnId": "turn-1",
                "item": {"id": "i1", "type": "commandExecution", "command": "ls"}
            }}), flush=True)
            print(json.dumps({"method": "item/completed", "params": {
                "threadId": thread, "turnId": "turn-1",
                "item": {"id": "i2", "type": "fileChange", "status": "completed",
                         "changes": [{"path": "a.txt", "diff": "", "kind": {"type": "add"}}]}
            }}), flush=True)
            print(json.dumps({"method": "item/completed", "params": {
                "threadId": thread, "turnId": "turn-1",
                "item": {"id": "i3", "type": "agentMessage", "phase": "final_answer", "text": "完成：已处理"}
            }}), flush=True)
            print(json.dumps({"method": "turn/completed", "params": {
                "threadId": thread,
                "turn": {"id": "turn-1", "status": "completed"}
            }}), flush=True)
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

    def request_by_method(self, call, method):
        for req in call["requests"]:
            if req.get("method") == method:
                return req
        return None

    def test_send_then_resume_same_thread(self):
        first = self.run_bridge("send", body="请检查项目")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Codex：\n完成：已处理", first.stdout)
        self.assertIn("codex://threads/01a2b5e1-0000-7000-8000-00000000abcd", first.stdout)
        self.assertIn("add a.txt", first.stdout)
        call = self.calls()[0]
        self.assertEqual(call["argv"], ["app-server", "--listen", "stdio://"])
        self.assertEqual(call["cwd"], str(self.work.resolve()))
        self.assertEqual(call["codex_home"], str(self.tmp / "home/.codex"))
        self.assertEqual(call["leak"], [])
        start = self.request_by_method(call, "thread/start")
        self.assertIsNotNone(start)
        self.assertEqual(start["params"]["sandbox"], "read-only")
        self.assertEqual(start["params"]["threadSource"], "user")
        name_req = self.request_by_method(call, "thread/name/set")
        self.assertEqual(name_req["params"]["name"], "请检查项目")
        turn = self.request_by_method(call, "turn/start")
        self.assertEqual(turn["params"]["sandboxPolicy"], {"type": "readOnly"})
        text = turn["params"]["input"][0]["text"]
        self.assertIn("请检查项目", text)
        self.assertIn("Antigravity 交互约定", text)

        second = self.run_bridge("send", body="继续")
        self.assertEqual(second.returncode, 0, second.stderr)
        call = self.calls()[1]
        resume = self.request_by_method(call, "thread/resume")
        self.assertIsNotNone(resume)
        self.assertEqual(resume["params"]["threadId"], "01a2b5e1-0000-7000-8000-00000000abcd")
        self.assertNotIn("sandbox", resume["params"])
        turn = self.request_by_method(call, "turn/start")
        self.assertNotIn("sandboxPolicy", turn["params"])
        self.assertNotIn("Antigravity 交互约定", turn["params"]["input"][0]["text"])

        third = self.run_bridge("send", "--new", "--write", body="新任务")
        call = self.calls()[2]
        start = self.request_by_method(call, "thread/start")
        self.assertEqual(start["params"]["sandbox"], "workspace-write")
        turn = self.request_by_method(call, "turn/start")
        self.assertEqual(turn["params"]["sandboxPolicy"],
                         {"type": "workspaceWrite", "writableRoots": [str(self.work.resolve())]})

    def test_explicit_sandbox_on_resume(self):
        self.run_bridge("send", body="a")
        self.run_bridge("send", "--write", body="b")
        call = self.calls()[1]
        resume = self.request_by_method(call, "thread/resume")
        self.assertEqual(resume["params"]["sandbox"], "workspace-write")
        turn = self.request_by_method(call, "turn/start")
        self.assertEqual(turn["params"]["sandboxPolicy"],
                         {"type": "workspaceWrite", "writableRoots": [str(self.work.resolve())]})

    def test_approval_request_is_declined(self):
        result = self.run_bridge("send", body="测试审批", FAKE_MODE="approval")
        self.assertEqual(result.returncode, 0, result.stderr)
        reply = self.calls()[1]["approval_reply"]
        self.assertEqual(reply, {"id": 99, "result": {"decision": "decline"}})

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
        self.assertIsNotNone(self.request_by_method(self.calls()[1], "thread/start"))

    def test_attachment_listed(self):
        note = self.tmp / "note.md"
        note.write_text("hello")
        image = self.tmp / "shot.png"
        image.write_bytes(b"\x89PNG")
        self.run_bridge("send", "--attach", str(note), "--attach", str(image), body="看附件")
        call = self.calls()[0]
        turn = self.request_by_method(call, "turn/start")
        self.assertIn(str(note.resolve()), turn["params"]["input"][0]["text"])
        self.assertIn({"type": "localImage", "path": str(image.resolve())}, turn["params"]["input"])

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
