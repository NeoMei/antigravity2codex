"""Offline tests for codex_bridge.py using a fake codex binary."""
import io
import json
import os
from pathlib import Path
import sqlite3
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
    existing_projects = json.loads(os.environ.get("FAKE_PROJECTS", "[]"))
    records = []
    thread = os.environ.get("FAKE_THREAD", "01a2b5e1-0000-7000-8000-00000000abcd")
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
        elif method == "project/list":
            if mode == "no_projects_rpc":
                print(json.dumps({"id": rid, "error": {"code": -32601, "message": "Method not found"}}), flush=True)
            else:
                print(json.dumps({"id": rid, "result": {"data": existing_projects, "nextCursor": None}}), flush=True)
        elif method == "project/create":
            created = {"id": "01a2b5e1-0000-7000-8000-00000000proj", "name": params.get("name"), "roots": params.get("roots")}
            print(json.dumps({"id": rid, "result": {"project": created}}), flush=True)
        elif method == "thread/start":
            if mode == "reject_project_id" and "projectId" in params:
                print(json.dumps({"id": rid, "error": {"code": -32602, "message": "unknown field projectId"}}), flush=True)
            else:
                print(json.dumps({"id": rid, "result": {"thread": {"id": thread, "source": "vscode"}}}), flush=True)
        elif method == "thread/resume":
            if mode == "active_writer":
                print(json.dumps({"id": rid, "error": {"code": -32000, "message": f"thread {params['threadId']} already has an active writer"}}), flush=True)
            else:
                thread = params["threadId"]
                print(json.dumps({"id": rid, "result": {"thread": {"id": thread, "source": "vscode"}}}), flush=True)
        elif method == "thread/name/set":
            print(json.dumps({"id": rid, "result": {}}), flush=True)
        elif method == "turn/start":
            with open(log, "a") as f:
                f.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                                    "codex_home": os.environ.get("CODEX_HOME"),
                                    "originator": os.environ.get("CODEX_INTERNAL_ORIGINATOR_OVERRIDE"),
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
        self.assertEqual(call["originator"], "Codex Desktop")
        self.assertEqual(call["leak"], [])
        init = self.request_by_method(call, "initialize")
        self.assertEqual(init["params"]["clientInfo"]["name"], "codex_desktop")
        self.assertEqual(init["params"]["clientInfo"]["title"], "Codex Desktop")
        self.assertTrue(init["params"]["capabilities"]["experimentalApi"])
        created_proj = self.request_by_method(call, "project/create")
        self.assertIsNotNone(created_proj)
        self.assertEqual(created_proj["params"]["name"], "work dir")
        self.assertEqual(created_proj["params"]["roots"], [{"path": str(self.work.resolve())}])
        start = self.request_by_method(call, "thread/start")
        self.assertIsNotNone(start)
        self.assertEqual(start["params"]["sandbox"], "read-only")
        self.assertEqual(start["params"]["threadSource"], "user")
        self.assertEqual(start["params"]["projectId"], "01a2b5e1-0000-7000-8000-00000000proj")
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

    def test_matches_existing_project_without_creating(self):
        existing = [{"id": "01a20000-0000-7000-8000-000000001111", "name": "work",
                     "roots": [{"path": str(self.work.resolve())}]}]
        res = self.run_bridge("send", body="匹配已有项目", FAKE_PROJECTS=json.dumps(existing))
        self.assertEqual(res.returncode, 0, res.stderr)
        call = self.calls()[0]
        self.assertIsNone(self.request_by_method(call, "project/create"))
        start = self.request_by_method(call, "thread/start")
        self.assertEqual(start["params"]["projectId"], "01a20000-0000-7000-8000-000000001111")

    def test_graceful_fallback_when_projects_unsupported(self):
        res = self.run_bridge("send", body="无项目RPC", FAKE_MODE="no_projects_rpc")
        self.assertEqual(res.returncode, 0, res.stderr)
        start = self.request_by_method(self.calls()[0], "thread/start")
        self.assertNotIn("projectId", start["params"])

        res2 = self.run_bridge("send", "--new", body="不认projectId", FAKE_MODE="reject_project_id")
        self.assertEqual(res2.returncode, 0, res2.stderr)
        starts = [r for r in self.calls()[1]["requests"] if r.get("method") == "thread/start"]
        self.assertEqual(len(starts), 2)
        self.assertIn("projectId", starts[0]["params"])
        self.assertNotIn("projectId", starts[1]["params"])

    def test_replaces_legacy_exec_thread_and_reports_context(self):
        codex_home = self.tmp / "home/.codex"
        codex_home.mkdir(parents=True, exist_ok=True)
        db = codex_home / "state_5.sqlite"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE threads (id TEXT PRIMARY KEY, source TEXT, originator TEXT, archived INTEGER, project_id TEXT)"
        )
        legacy_id = "01a2b5e1-0000-7000-8000-00000000eeee"
        new_id = "01a2b5e1-0000-7000-8000-000000001234"
        conn.execute("INSERT INTO threads VALUES (?, 'exec', 'codex_exec', 0, NULL)", (legacy_id,))
        conn.execute("INSERT INTO threads VALUES (?, 'vscode', 'Codex Desktop', 0, 'proj-1')", (new_id,))
        conn.commit()
        conn.close()

        state_dir = self.tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "sessions.json").write_text(json.dumps({
            f"conv-0001|{self.work.resolve()}": {
                "thread_id": legacy_id, "sandbox": "read-only", "last_ticket": "cx-20261228-000000-abcdef"
            }
        }))
        ctx_before = json.loads(self.run_bridge("context").stdout)
        self.assertFalse(ctx_before["desktop_visible"])
        self.assertEqual(ctx_before["thread_source_kind"], "exec")

        res = self.run_bridge("send", body="续接测试", FAKE_THREAD=new_id)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("旧版 codex exec 线程", res.stderr)
        call = self.calls()[0]
        self.assertIsNotNone(self.request_by_method(call, "thread/start"))
        self.assertIsNone(self.request_by_method(call, "thread/resume"))

        ctx_after = json.loads(self.run_bridge("context").stdout)
        self.assertTrue(ctx_after["desktop_visible"])
        self.assertEqual(ctx_after["thread_originator"], "Codex Desktop")
        self.assertEqual(ctx_after["thread_project_id"], "proj-1")

    def test_active_writer_conflict_gives_clear_hint(self):
        self.run_bridge("send", body="首轮")
        res = self.run_bridge("send", body="次轮冲突", FAKE_MODE="active_writer")
        self.assertEqual(res.returncode, 1)
        self.assertIn("占用写入锁", res.stdout)
        self.assertIn("--new", res.stdout)

    def test_desktop_project_lookup_and_auto_registration(self):
        sys.path.insert(0, str(ROOT))
        import codex_bridge as cb
        codex_home = self.tmp / "home/.codex"
        codex_home.mkdir(parents=True, exist_ok=True)
        gs = codex_home / ".codex-global-state.sqlite"
        conn = sqlite3.connect(gs)
        conn.execute("CREATE TABLE settings (scope TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (scope, key))")
        other_dir = self.tmp / "existing-proj"
        other_dir.mkdir()
        conn.execute("INSERT INTO settings VALUES ('global', 'local-projects', ?)", (json.dumps({
            "legacy-1": {"id": "legacy-1", "name": "existing-proj", "rootPaths": [str(other_dir.resolve())]}
        }),))
        conn.execute("INSERT INTO settings VALUES ('global', 'app-server-project-id-by-legacy-project-id-by-host', ?)", (json.dumps({
            f"local:{codex_home.resolve()}": {"legacy-1": "srv-1"}
        }),))
        conn.commit()
        conn.close()

        # Existing root & subdirectory match directly without invoking opener
        hit = cb.desktop_project_for_cwd(codex_home, other_dir)
        self.assertEqual(hit["legacy_id"], "legacy-1")
        self.assertEqual(hit["server_id"], "srv-1")
        sub = other_dir / "nested"
        sub.mkdir()
        self.assertEqual(cb.desktop_project_for_cwd(codex_home, sub)["server_id"], "srv-1")

        # Unregistered cwd triggers codex://threads/new?path=... when running on macOS desktop
        opened = []
        def fake_open(url):
            opened.append(url)
            c = sqlite3.connect(gs)
            lp = json.loads(c.execute("SELECT value FROM settings WHERE scope='global' AND key='local-projects'").fetchone()[0])
            lp["legacy-2"] = {"id": "legacy-2", "name": "work dir", "rootPaths": [str(self.work.resolve())]}
            c.execute("UPDATE settings SET value=? WHERE scope='global' AND key='local-projects'", (json.dumps(lp),))
            mp = json.loads(c.execute("SELECT value FROM settings WHERE scope='global' AND key='app-server-project-id-by-legacy-project-id-by-host'").fetchone()[0])
            mp[f"local:{codex_home.resolve()}"]["legacy-2"] = "srv-2"
            c.execute("UPDATE settings SET value=? WHERE scope='global' AND key='app-server-project-id-by-legacy-project-id-by-host'", (json.dumps(mp),))
            c.commit()
            c.close()

        saved = os.environ.pop("CODEX_BRIDGE_HOME", None)
        try:
            reg = cb.ensure_desktop_project(codex_home, self.work, "ChatGPT 桌面版", opener=fake_open, timeout=1.0)
        finally:
            if saved is not None:
                os.environ["CODEX_BRIDGE_HOME"] = saved
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].startswith("codex://threads/new?path="))
        self.assertIn("work%20dir", opened[0])
        self.assertEqual(reg["server_id"], "srv-2")

        # Calling again is a no-op
        opened.clear()
        cb.ensure_desktop_project(codex_home, self.work, "ChatGPT 桌面版", opener=fake_open, timeout=0.1)
        self.assertEqual(opened, [])

        # Preferred server_id takes priority over duplicate state_5 entries
        dup_projects = [
            {"id": "srv-old", "name": "work dir", "roots": [{"path": str(self.work.resolve())}]},
            {"id": "srv-2", "name": "work dir", "roots": [{"path": str(self.work.resolve())}]},
        ]
        res = self.run_bridge("send", body="优先绑定桌面项目", FAKE_PROJECTS=json.dumps(dup_projects))
        self.assertEqual(res.returncode, 0, res.stderr)
        start = self.request_by_method(self.calls()[0], "thread/start")
        self.assertEqual(start["params"]["projectId"], "srv-2")


if __name__ == "__main__":
    unittest.main()
