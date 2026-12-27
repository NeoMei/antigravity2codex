# antigravity2codex

Antigravity ⇄ Codex（ChatGPT 桌面版）双向协作。

| 方向 | 入口 | 实现 |
|---|---|---|
| Codex → Antigravity | Codex 聊天里 `$antigravity …` | `~/Projects/ULprojects/ACCowork/bridge.py`（原有） |
| Antigravity → Codex | Antigravity 里“发给 Codex …”/`$codex …` | 本仓库 `codex_bridge.py`（新增） |

两个方向共用同一个技能 `~/.agents/skills/antigravity`。技能按环境变量判定宿主：有 `ANTIGRAVITY_CONVERSATION_ID` 走 [to-codex.md](~/.agents/skills/antigravity/references/to-codex.md)，有 `CODEX_THREAD_ID` 走原 Codex→Antigravity 流程。

## Antigravity → Codex 怎么工作

- 调用 ChatGPT 桌面版自带的 `codex` CLI（`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`），运行 `codex exec --json`。
- 自动从运行中的 ChatGPT 桌面版 app-server 进程探测它的 `HOME`/`CODEX_HOME`，把线程写进同一个数据目录，所以线程会出现在 ChatGPT 应用的「最近」列表，`codex://threads/<id>` 可直接打开。
- 每个 Antigravity 会话 + 工作目录绑定一个 Codex 线程，后续消息用 `codex exec resume` 续接。
- Codex 进程独立于调用方运行（新 session，输出写文件），调用方中断也能用 `receive <票据>` 取回。
- 状态在 `~/.gemini/antigravity/codex-bridge/`：`sessions.json`（绑定）和 `jobs/<票据>/`（prompt、事件流、最终答复、meta）。

```sh
B="/usr/bin/python3 -B $PWD/codex_bridge.py"
$B context                              # 运行环境与当前绑定线程
printf '检查这个仓库的测试' | $B send   # 发送（默认 read-only），完成后打印 Codex：答复
printf '修复失败的测试' | $B send --write
$B progress                             # 本目录最近任务
$B receive <票据> --wait 0              # 取回；退出码 75 表示仍在运行
$B open                                 # 在 ChatGPT 中打开当前线程
$B reset                                # 解除绑定，下次新开线程
```

环境变量：`CODEX_BRIDGE_BIN`（codex 路径）、`CODEX_BRIDGE_HOME`（强制 Codex 数据目录）、`CODEX_BRIDGE_STATE`（状态目录）。

## 测试

```sh
/usr/bin/python3 -B -m unittest discover -s tests -v
```

测试用假 `codex` 可执行文件，不调用模型。

## 备份

`backup/antigravity-skill-original/` 是改造前的技能原样副本。
