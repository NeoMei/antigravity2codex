# antigravity2codex

Send tasks from [Google Antigravity](https://antigravity.google) to **Codex in the ChatGPT desktop app**, and get the answers back in the same Antigravity conversation.

从 Antigravity 把任务交给 ChatGPT 桌面版里的 Codex，并把答复带回 Antigravity 对话。

- Codex threads are real desktop threads: they show up in ChatGPT's “Recent” list and open via `codex://threads/<id>`, so you can take over at any time.
- One Antigravity conversation + working directory ↔ one Codex thread; follow-ups resume the same thread.
- Codex runs detached; results can be collected later even if Antigravity is interrupted.
- Read-only by default; writes only with `--write`.
- Optional chat mode: say “启用 Codex” and every plain message in that Antigravity conversation is relayed to Codex until “退出 Codex”.

## Requirements

- macOS with the ChatGPT desktop app (Codex enabled, signed in). The bundled CLI at `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex` is used; falls back to `codex` on `PATH`.
- Google Antigravity.
- Python 3.8+ (stdlib only; `/usr/bin/python3` works).

## Install

```sh
git clone https://github.com/NeoMei/antigravity2codex.git
cd antigravity2codex
./install.sh                                        # installs the `codex` skill to ~/.gemini/config/skills/codex
/usr/bin/python3 -B codex_bridge.py mode setup      # optional: adds the “启用 Codex” rule to ~/.gemini/config/GEMINI.md
```

Start a new Antigravity conversation afterwards so the skill and rule are loaded. Remove the rule with `codex_bridge.py mode uninstall`.

## Use (in Antigravity)

| Say | Effect |
|---|---|
| `$codex 检查这个仓库的测试` / “发给 Codex：…” | Send to Codex (read-only) |
| “让 Codex 修复 …” | Send with workspace-write sandbox |
| “继续问 Codex：…” | Resume the bound thread |
| “开个新的 Codex 线程：…” | New thread |
| “Codex 进度” / “取回 Codex 结果” | `progress` / `receive` |
| “在 ChatGPT 里打开 Codex 线程” | Open the thread in the desktop app |
| “启用 Codex” / “退出 Codex” | Toggle chat mode for this conversation |

## CLI

```sh
B="/usr/bin/python3 -B $PWD/codex_bridge.py"
$B context                               # detected Codex home, bound thread
printf 'Review the tests' | $B send      # blocks until done, prints "Codex：…" answer
printf 'Fix the failing test' | $B send --write
$B send --new / --thread <id> / --attach <file> / --image <png> / --model M / --effort low / --open
$B progress [ticket]                     # recent jobs in this directory
$B receive [ticket] --wait 0             # exit code 75 = still running
$B open [ticket|thread]
$B reset                                 # unbind; next send starts a new thread
$B mode enable|disable|status|setup|uninstall
```

## How it works

- Runs a detached worker speaking `codex app-server --listen stdio://` (`thread/start` / `thread/resume` / `turn/start`), with normalized JSONL events written to `~/.gemini/antigravity/codex-bridge/jobs/<ticket>/`. New threads are recorded with `source="vscode"`, `thread_source="user"`, and `originator="Codex Desktop"` (via `CODEX_INTERNAL_ORIGINATOR_OVERRIDE` and `clientInfo`), and are bound to a matching Codex project via `project/list` / `project/create` + `projectId`.
- If the working directory is not yet registered in ChatGPT Desktop's sidebar (`local-projects` in `.codex-global-state.sqlite`), `send` automatically registers it once via `open -g "codex://threads/new?path=<cwd>"` so the project appears immediately in the running desktop sidebar without restarting ChatGPT (opt out with `CODEX_BRIDGE_NO_DESKTOP_REGISTER=1`).
- Legacy `source="exec"` (or archived) sessions left over from pre-`app-server` versions are automatically detected via read-only inspection of `state_*.sqlite` and replaced with a new visible thread on the next `send`.
- Note on live sidebar sync & writer locks: ChatGPT Desktop refreshes its local catalog cache (`~/.codex/sqlite/codex.db`) automatically when you focus its window (throttled to ~30s), or immediately when opening `codex://threads/<id>`. If a thread is open in ChatGPT Desktop when you resume it from Antigravity, Codex may report `already has an active writer`; switch away from that thread in the desktop app or pass `--new`.
- Finds the `HOME` / `CODEX_HOME` of the running ChatGPT desktop app-server process, so threads land in the same data directory the desktop app reads (the app may run with a non-default `HOME`). Override with `CODEX_BRIDGE_HOME`.
- Strips `CODEX_*` / `ANTIGRAVITY_*` variables from the child environment.
- The first message of a new thread carries a short interaction contract (non-interactive run, approvals auto-rejected, ask questions in text, don't delegate back).
- Chat mode state is stored per Antigravity conversation ID in `~/.gemini/antigravity/codex-bridge/chat-mode/`.

Environment overrides: `CODEX_BRIDGE_BIN`, `CODEX_BRIDGE_HOME`, `CODEX_BRIDGE_STATE`, `CODEX_BRIDGE_RULE_FILE`, `CODEX_BRIDGE_NO_DESKTOP_REGISTER`, `ANTIGRAVITY_SKILLS_DIR` (install target).

## Other direction (Codex → Antigravity)

Not included here. This repo pairs with a separate Codex-side `antigravity` skill (invoked as `$antigravity` inside Codex) that relays to Antigravity. The two skills are named after their target so each host only sees the one that sends to the other side.

## Tests

```sh
/usr/bin/python3 -B -m unittest discover -s tests -v
```

Tests use a fake `codex` binary and never call a model.
