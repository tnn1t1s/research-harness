#!/usr/bin/env sh
# User-space installer for research-harness CLI + modular agent skills.
# Usage:
#   curl -fsSL https://<host>/install.sh | sh
#   sh site/install.sh [--local /path/to/research-harness]
set -eu

REPO_SLUG="${RESEARCH_HARNESS_REPO:-tnn1t1s/research-harness}"
LOCAL_SRC=""

while [ $# -gt 0 ]; do
  case "$1" in
    --local)
      LOCAL_SRC="$2"
      shift 2
      ;;
    --repo)
      REPO_SLUG="$2"
      shift 2
      ;;
    *)
      echo "unknown option: $1" >&2
      exit 2
      ;;
  esac
done

echo "==> Checking uv (user-space Python tool manager)..."
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

if [ -n "$LOCAL_SRC" ]; then
  echo "==> Installing research-harness CLI from $LOCAL_SRC..."
  uv tool install --force "$LOCAL_SRC"
  SKILL_SOURCE_DIR="$LOCAL_SRC/skills"
else
  echo "==> Installing research-harness CLI from github.com/$REPO_SLUG..."
  uv tool install --force "git+https://github.com/${REPO_SLUG}.git"
  TMP_CLONE="$(mktemp -d)"
  trap 'rm -rf "$TMP_CLONE"' EXIT
  git clone --depth 1 "https://github.com/${REPO_SLUG}.git" "$TMP_CLONE" >/dev/null 2>&1
  SKILL_SOURCE_DIR="$TMP_CLONE/skills"
fi

echo "==> Installing modular skills into .agents/skills/..."
mkdir -p .agents/skills
for s in "$SKILL_SOURCE_DIR"/*; do
  if [ -d "$s" ]; then
    sname="$(basename "$s")"
    rm -rf ".agents/skills/$sname"
    cp -R "$s" ".agents/skills/$sname"
  fi
done

export PATH="$HOME/.local/bin:$PATH"
echo ""
research doctor
