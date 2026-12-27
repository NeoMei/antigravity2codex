#!/bin/sh
# Install the Antigravity-side `codex` skill from this repo.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dest="$HOME/.gemini/config/skills/codex"
mkdir -p "$dest"
cp "$here/skills/codex/SKILL.md" "$dest/SKILL.md"
echo "installed: $dest/SKILL.md"
