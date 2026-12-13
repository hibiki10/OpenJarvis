#!/usr/bin/env python3
"""Claude Code hooks for a private shared-knowledge repository.

  shared_knowledge.py load   SessionStart: find the private repository and print
                             its common instructions into the session's context.
  shared_knowledge.py guard  PreToolUse: block tool calls that would copy text
                             from the private repository (or obvious secrets)
                             into this public repository, its commits, pushes,
                             pull requests or other outward-facing tools.

Nothing here names the private repository. It is found by, in order:
  AI_KNOWLEDGE_DIR      absolute path of a local checkout
  AI_KNOWLEDGE_REPO     "owner/name"; a checkout named "name" next to this repo
                        or in $HOME is used, and the name is given to Claude so
                        it can attach the repository when it is missing
  auto-discovery        a sibling directory whose AGENTS.md contains the marker
                        line (AI_KNOWLEDGE_MARKER, default "## 共通知識の管理元")
The hooks never fail the session: unexpected errors exit 0 (load) or allow the
call with a warning on stderr (guard).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

MARKER = os.environ.get("AI_KNOWLEDGE_MARKER", "## 共通知識の管理元")
TEXT_SUFFIXES = {".md", ".txt", ".toml", ".yaml", ".yml", ".json"}
MIN_LINE = 16  # normalized characters; shorter lines are too generic to match
MAX_FILE = 512 * 1024
# Upstream-owned trees contain fake keys in tests and docs; secret patterns are
# not applied there (private-text and repository-name checks still are).
SECRET_EXEMPT = ("src/", "tests/", "docs/", "rust/", "frontend/", "desktop/", "examples/", "deploy/")

SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "Google API キー"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b"), "Telegram ボットトークン"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), "API キー（sk-）"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"), "GitHub トークン"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "秘密鍵"),
]


def project_dir() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()


def repo_spec() -> tuple[str, str]:
    spec = os.environ.get("AI_KNOWLEDGE_REPO", "").strip().strip("/")
    if "/" in spec:
        owner, name = spec.split("/", 1)
        return owner, name
    return "", spec


def has_marker(d: Path) -> bool:
    try:
        f = d / "AGENTS.md"
        return f.is_file() and MARKER in f.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def find_private_dir() -> Path | None:
    proj = project_dir()
    env_dir = os.environ.get("AI_KNOWLEDGE_DIR", "").strip()
    if env_dir and (Path(env_dir) / "AGENTS.md").is_file():
        return Path(env_dir).resolve()
    _, name = repo_spec()
    if name:
        for d in (proj.parent / name, Path.home() / name):
            if (d / "AGENTS.md").is_file():
                return d.resolve()
    try:
        siblings = sorted(p for p in proj.parent.iterdir() if p.is_dir())
    except OSError:
        siblings = []
    for d in siblings:
        if d.resolve() != proj and has_marker(d):
            return d.resolve()
    return None


def git(d: Path, *args: str, timeout: int = 20) -> str:
    r = subprocess.run(
        ["git", "-C", str(d), *args], capture_output=True, text=True, timeout=timeout
    )
    return r.stdout if r.returncode == 0 else ""


# ---------------------------------------------------------------- load


def load() -> None:
    d = find_private_dir()
    owner, name = repo_spec()
    if d is None:
        print("[共通知識] 非公開の共通知識リポジトリがこのセッションに見つかりません。")
        if owner and name:
            print(
                f"作業を始める前に、add_repo（owner: {owner}, repo: {name}, access: read）で"
                "読み取り専用で接続・クローンし、その AGENTS.md と作業に関係する projects/*.md を"
                "読んでください。接続したことを利用者に一言伝えてください。"
            )
        else:
            print(
                "環境変数 AI_KNOWLEDGE_REPO が未設定です。Claude Code のメモに共通知識の管理元の"
                "記録があれば、それに従って読み取り専用で接続してください。なければ利用者に確認してください。"
            )
        print("ローカル（Mac など）では、このリポジトリと同じ親フォルダにクローンすると自動で読み込まれます。")
        return

    branch = git(d, "rev-parse", "--abbrev-ref", "HEAD").strip()
    note = "最新化は行っていません（main 以外のブランチ、または未コミットの変更あり）"
    if branch == "main" and not git(d, "status", "--porcelain").strip():
        try:
            ok = subprocess.run(
                ["git", "-C", str(d), "pull", "--ff-only", "-q"],
                capture_output=True, timeout=20,
            ).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        note = "main を最新化しました" if ok else "main の最新化に失敗しました（手元の内容で読み込み）"
    last = git(d, "log", "-1", "--format=%ad %h", "--date=short").strip() or "不明"

    print(f"[共通知識] 非公開の共通知識を読み込みました（場所: {d}、ブランチ: {branch or '不明'}、"
          f"最終コミット: {last}、{note}）。")
    print("この内容は非公開です。公開リポジトリのファイル・コミット・PR・Issue・公開ページに"
          "書き写さないでください（ガードフックが検出するとその操作を止めます）。")
    print("\n===== AGENTS.md（共通指示の原本） =====")
    print((d / "AGENTS.md").read_text(encoding="utf-8", errors="ignore").rstrip())
    changelog = d / "CHANGELOG.md"
    if changelog.is_file():
        entries = [l for l in changelog.read_text(encoding="utf-8", errors="ignore").splitlines()
                   if l.startswith("- ")]
        print("\n===== CHANGELOG.md（直近5件） =====")
        print("\n".join(entries[-5:]))
    projects = sorted((d / "projects").glob("*.md")) if (d / "projects").is_dir() else []
    if projects:
        print("\n===== projects/（作業に関係するものだけ読むこと） =====")
        for p in projects:
            print(f"- {p}")


# ---------------------------------------------------------------- guard


def norm(s: str) -> str:
    return re.sub(r"[\s`*_>|#\-]+", "", s)


def private_lines(d: Path, proj: Path) -> set[str]:
    public = ""
    for f in ("AGENTS.md", "CLAUDE.md"):
        try:
            public += norm((proj / f).read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    lines: set[str] = set()
    for f in d.rglob("*"):
        if ".git" in f.parts or not f.is_file() or f.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            if f.stat().st_size > MAX_FILE:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            n = norm(re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line))
            if len(n) >= MIN_LINE and n not in public:
                lines.add(n)
    return lines


def find_leak(text: str, lines: set[str], ident: str, secrets: bool = True) -> str | None:
    if not text:
        return None
    if ident and ident.lower() in text.lower():
        return "非公開リポジトリの名前"
    if secrets:
        for pat, label in SECRET_PATTERNS:
            if pat.search(text):
                return label
    n = norm(text)
    for line in lines:
        if line in n:
            return "非公開の共通知識の文章"
    return None


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
        return True
    except (ValueError, OSError):
        return False


def is_ignored(proj: Path, path: Path) -> bool:
    return subprocess.run(
        ["git", "-C", str(proj), "check-ignore", "-q", str(path)], capture_output=True
    ).returncode == 0


def secrets_apply(rel: str) -> bool:
    return not rel.replace("\\", "/").startswith(SECRET_EXEMPT)


def added_lines(diff: str) -> list[tuple[str, str]]:
    """(path, added text) per file of a unified diff."""
    out: dict[str, list[str]] = {}
    path = ""
    for l in diff.splitlines():
        if l.startswith("+++ "):
            path = l[6:] if l.startswith("+++ b/") else l[4:]
        elif l.startswith("+"):
            out.setdefault(path, []).append(l[1:])
    return [(k, "\n".join(v)) for k, v in out.items()]


def outgoing_parts(proj: Path, command: str) -> list[tuple[str, str]]:
    """(path or "", text) that a git commit / push / gh call from the public repo would send out."""
    parts: list[tuple[str, str]] = []
    if re.search(r"\bgit\b[^;&|]*\bcommit\b", command):
        parts += added_lines(git(proj, "diff", "HEAD"))
        for f in git(proj, "ls-files", "--others", "--exclude-standard").splitlines():
            p = proj / f
            try:
                if p.is_file() and p.stat().st_size <= MAX_FILE:
                    parts.append((f, p.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                pass
    if re.search(r"\bgit\b[^;&|]*\bpush\b|\bgh\b", command):
        base = git(proj, "rev-parse", "--verify", "-q", "@{u}").strip()
        main = git(proj, "rev-parse", "--verify", "-q", "origin/main").strip()
        refs = [r for r in (base, main) if r]
        if refs:
            mb = git(proj, "merge-base", "HEAD", refs[-1]).strip()
            if base:
                mb = git(proj, "merge-base", "HEAD", base).strip() or mb
            if mb:
                parts += added_lines(git(proj, "diff", f"{mb}..HEAD"))
                parts.append(("", git(proj, "log", f"{mb}..HEAD", "--format=%B")))
    return parts


def block(reason: str) -> None:
    print(
        f"[共通知識ガード] この操作を止めました: {reason}が、公開リポジトリまたは外部へ出る内容に"
        "含まれています。該当部分を削除・一般化してからやり直してください。"
        "非公開リポジトリ自体を編集する場合は、そのリポジトリ内で作業してください。",
        file=sys.stderr,
    )
    sys.exit(2)


def guard() -> None:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tin = data.get("tool_input") or {}
    proj = project_dir()
    priv = find_private_dir()
    owner, name = repo_spec()
    ident = f"{owner}/{name}" if owner and name else ""
    lines = private_lines(priv, proj) if priv else set()

    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = Path(tin.get("file_path") or tin.get("notebook_path") or "")
        if not path or not inside(path, proj) or (priv and inside(path, priv)):
            return
        if is_ignored(proj, path):
            return  # never committed (e.g. secrets.env, settings.local.json)
        text = "\n".join(
            str(tin.get(k, "")) for k in ("content", "new_string", "new_source")
        ) + "\n".join(str(e.get("new_string", "")) for e in tin.get("edits", []) or [])
        rel = os.path.relpath(path.resolve(), proj)
        reason = find_leak(text, lines, ident, secrets_apply(rel))
        if reason:
            block(reason)
        return

    if tool == "Bash":
        cmd = str(tin.get("command", ""))
        cwd = Path(data.get("cwd") or proj)
        if priv and (inside(cwd, priv) or str(priv) in cmd):
            return  # working on the private repository itself
        if ident and re.search(rf"(?:repos/|github\.com[/:]){re.escape(ident)}(?:\.git)?(?:[/\s'\"]|$)", cmd):
            return  # addressing the private repository itself (clone, gh api ...)
        if not re.search(r"\bgit\b|\bgh\b|\bcurl\b", cmd):
            return
        reason = find_leak(cmd, lines, ident)
        for rel, text in outgoing_parts(proj, cmd):
            reason = reason or find_leak(text, lines, ident, not rel or secrets_apply(rel))
        if reason:
            block(reason)
        return

    if tool.startswith("mcp__") and not tool.startswith("mcp__memory__"):
        text = json.dumps(tin, ensure_ascii=False)
        if priv and str(priv) in text:
            return
        reason = find_leak(text, lines, ident)
        if reason:
            block(reason)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if mode == "load":
            load()
        elif mode == "guard":
            guard()
    except SystemExit:
        raise
    except Exception as e:  # never break the session
        if mode == "guard":
            print(f"[共通知識ガード] 内部エラーのため確認できませんでした: {type(e).__name__}", file=sys.stderr)
        sys.exit(0)


if __name__ == "__main__":
    main()
