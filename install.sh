#!/bin/sh
# Install the Antigravity-side `codex` skill, pointing it at this checkout.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dest="${ANTIGRAVITY_SKILLS_DIR:-$HOME/.gemini/config/skills}/codex"
mkdir -p "$dest"
sed "s#__BRIDGE__#$here/codex_bridge.py#g" "$here/skills/codex/SKILL.md" > "$dest/SKILL.md"
echo "installed: $dest/SKILL.md"
echo "optional:  /usr/bin/python3 -B $here/codex_bridge.py mode setup   # enable “启用 Codex” chat mode rule"
