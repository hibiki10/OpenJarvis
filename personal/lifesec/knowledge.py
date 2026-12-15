# ruff: noqa: E501
"""承認済みの共通知識から、JARVIS が参照する要約（ダイジェスト）を作る。

- 対象は共通知識リポジトリの承認済みブランチ（既定 main）だけ。作業ブランチは読まない。
- 取り込むのは設定の許可リストにあるファイル（と見出し）だけ。
- 秘密情報らしい行は取り除く。元のファイルは変更しない。
- 各部分に、情報源（ファイル・コミット・更新日）を付ける。
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import KnowledgeConfig

SECRET_RE = re.compile(
    r"(github_pat_|ghp_|gho_|AIza|AQ\.[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{10,}|xox[abp]-|"
    r"-----BEGIN|password|passwd|パスワード|暗証|トークン\s*[:：=]|api[_ -]?key\s*[:：=]|"
    r"\b\d{12,19}\b)",
    re.IGNORECASE,
)


@dataclass
class Piece:
    path: str
    heading: str
    text: str
    commit: str
    updated: str  # そのファイルの最終コミット日（YYYY-MM-DD）


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout.strip()


def _split_sections(text: str) -> list[tuple[str, str]]:
    """見出し（#）ごとに分ける。最初の見出しより前は "" 見出し扱い。"""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        if line.startswith("#"):
            out.append((line.lstrip("#").strip(), []))
        else:
            out[-1][1].append(line)
    return [(h, "\n".join(b).strip()) for h, b in out if "\n".join(b).strip()]


def strip_secrets(text: str) -> tuple[str, int]:
    kept, dropped = [], 0
    for line in text.splitlines():
        if SECRET_RE.search(line):
            dropped += 1
        else:
            kept.append(line)
    return "\n".join(kept), dropped


def collect(cfg: KnowledgeConfig) -> tuple[list[Piece], int]:
    """許可リストのファイルを、承認済みブランチの内容から読む（作業ツリーは見ない）。"""
    repo = Path(cfg.dir).expanduser()
    ref = (
        f"origin/{cfg.branch}" if _has_ref(repo, f"origin/{cfg.branch}") else cfg.branch
    )
    pieces: list[Piece] = []
    dropped = 0
    for rel in cfg.files:
        try:
            body = _git(repo, "show", f"{ref}:{rel}")
            commit, date = _git(
                repo, "log", "-1", "--format=%h %cs", ref, "--", rel
            ).split()
        except (subprocess.CalledProcessError, ValueError):
            continue
        for heading, text in _split_sections(body):
            if cfg.sections and not any(s in heading for s in cfg.sections):
                continue
            clean, n = strip_secrets(text)
            dropped += n
            if clean.strip():
                pieces.append(Piece(rel, heading, clean.strip(), commit, date))
    return pieces, dropped


def _has_ref(repo: Path, ref: str) -> bool:
    try:
        _git(repo, "rev-parse", "--verify", "--quiet", ref)
        return True
    except subprocess.CalledProcessError:
        return False


def render(pieces: list[Piece], max_chars: int) -> str:
    """新しい情報から順に、上限の文字数まで並べる。"""
    lines = [
        "# 承認済みの共通知識（要約）",
        "情報源は各見出しの括弧内。古い情報は現在と違う可能性がある。",
    ]
    used = sum(len(x) for x in lines)
    # 更新日が新しいファイルから。同じファイルの中では、後ろ（追記された新しい見出し）から
    order = sorted(
        enumerate(pieces), key=lambda ip: (ip[1].updated, ip[0]), reverse=True
    )
    for _, p in order:
        block = f"\n## {p.heading or p.path}（{p.path} {p.commit} 更新 {p.updated}）\n{p.text}"
        if used + len(block) > max_chars:
            room = max_chars - used
            if room > 200:
                lines.append(block[:room].rstrip() + "…")
            break
        lines.append(block)
        used += len(block)
    return "\n".join(lines)


def build_digest(cfg: KnowledgeConfig) -> tuple[str, list[Piece], int]:
    pieces, dropped = collect(cfg)
    return render(pieces, cfg.max_chars), pieces, dropped
