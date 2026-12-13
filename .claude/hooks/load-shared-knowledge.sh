#!/usr/bin/env bash
# SessionStart hook: load the private shared-knowledge repository into context.
# Prints only to stdout (added to the session's context); never fails the session.
# Nothing from the private repository is written into this repository.

REPO="${AI_KNOWLEDGE_REPO:-hibiki10/ai-knowledge}"
NAME="${REPO##*/}"
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

DIR=""
for d in "${AI_KNOWLEDGE_DIR:-}" "$PROJECT_DIR/../$NAME" "$HOME/$NAME" "/home/user/$NAME"; do
  if [ -n "$d" ] && [ -f "$d/AGENTS.md" ]; then
    DIR="$(cd "$d" && pwd)"
    break
  fi
done

if [ -z "$DIR" ]; then
  cat <<MSG
[共通知識] 共通知識リポジトリ ${REPO} がこのセッションに見つかりません。
作業を始める前に、このことを利用者に伝えてください。
- クラウドセッション（iPhone アプリ・Web）：利用者の了承を得て add_repo（owner: ${REPO%%/*}, repo: ${NAME}, access: read）で接続・クローンし、その AGENTS.md と作業に関係する projects/*.md を読んでください。次回からはセッション開始時に両方のリポジトリを選ぶよう案内してください。
- ローカル（Mac など）：このリポジトリと同じ親フォルダに ${NAME} をクローンすると、次回から自動で読み込まれます。
MSG
  exit 0
fi

# Best effort: bring the default branch up to date (only when on it and clean).
branch="$(git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null)"
pull_note="最新化は行っていません（作業ブランチ上、または未コミットの変更あり）"
if [ "$branch" = "main" ] && [ -z "$(git -C "$DIR" status --porcelain 2>/dev/null)" ]; then
  if timeout 20 git -C "$DIR" pull --ff-only -q >/dev/null 2>&1; then
    pull_note="main を最新化しました"
  else
    pull_note="main の最新化に失敗しました（手元の内容で読み込み）"
  fi
fi
last="$(git -C "$DIR" log -1 --format='%ad %h' --date=short 2>/dev/null)"

echo "[共通知識] ${REPO} を読み込みました（場所: ${DIR}、ブランチ: ${branch:-不明}、最終コミット: ${last:-不明}、${pull_note}）。"
echo "この内容は非公開です。公開リポジトリのファイル・コミット・PR に書き写さないでください。"
echo
echo "===== AGENTS.md（共通指示の原本） ====="
cat "$DIR/AGENTS.md"
echo
if [ -f "$DIR/CHANGELOG.md" ]; then
  echo "===== CHANGELOG.md（直近5件） ====="
  grep -E '^- ' "$DIR/CHANGELOG.md" | tail -n 5
  echo
fi
if [ -d "$DIR/projects" ]; then
  echo "===== projects/（作業に関係するものだけ読むこと） ====="
  for f in "$DIR"/projects/*.md; do [ -f "$f" ] && echo "- $f"; done
fi
exit 0
