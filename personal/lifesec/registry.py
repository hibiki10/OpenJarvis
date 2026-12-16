# ruff: noqa: E501
"""記憶の一覧（情報源・更新日時・重複・矛盾の候補）と、修正・非表示の上書き記録。

- 既存のデータ（memory_facts.jsonl・MEMORY.md・USER.md など）は読むだけで、書き換えない。
- 修正や非表示は ~/.openjarvis/lifesec/overrides.jsonl に「追記だけ」で記録する。
  元のデータはそのまま残るので、いつでも記録をたどって元に戻せる。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from .config import jarvis_home


@dataclass
class Entry:
    id: str
    kind: str  # fact / memory_md / user_md / knowledge
    source: str  # 情報源（ファイル名・会話など）
    text: str
    updated: str  # 更新日時（YYYY-MM-DD HH:MM など。不明なら ""）
    trust: str = ""
    hidden: bool = False
    corrected: str = ""  # 修正後の文（あれば）
    notes: list[str] = field(default_factory=list)

    @property
    def shown(self) -> str:
        return self.corrected or self.text


def _id(kind: str, source: str, text: str) -> str:
    return hashlib.sha1(f"{kind}\0{source}\0{text}".encode()).hexdigest()[:10]


def _mtime(p: Path) -> str:
    return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")


def load_facts(path: Path) -> list[Entry]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = str(o.get("text", "")).strip()
        if not t:
            continue
        ts = o.get("created_at") or 0
        upd = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""
        src = o.get("source") or "会話から自動抽出"
        out.append(Entry(_id("fact", src, t), "fact", src, t, upd, o.get("trust", "")))
    return out


def load_markdown(path: Path, kind: str) -> list[Entry]:
    """箇条書き・段落を 1 件ずつに分ける（見出しは除く）。"""
    out = []
    if not path.exists():
        return out
    upd = _mtime(path)
    for line in path.read_text(encoding="utf-8").splitlines():
        t = re.sub(r"^\s*(?:[-*・]|\d+[.)])\s*", "", line).strip()
        if not t or line.lstrip().startswith("#") or t.startswith("<!--"):
            continue
        out.append(Entry(_id(kind, path.name, t), kind, path.name, t, upd))
    return out


# --- 上書き記録（追記だけ） ------------------------------------------------
def overrides_path() -> Path:
    return jarvis_home() / "lifesec" / "overrides.jsonl"


def record_override(
    entry_id: str,
    action: str,
    text: str = "",
    note: str = "",
    path: Optional[Path] = None,
) -> dict:
    if action not in ("hide", "unhide", "correct", "uncorrect"):
        raise ValueError("action は hide / unhide / correct / uncorrect のどれか")
    if action == "correct" and not text.strip():
        raise ValueError("修正後の文が空です")
    path = path or overrides_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "id": entry_id,
        "action": action,
        "text": text.strip(),
        "note": note,
        "at": time.time(),
    }
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def override_state(path: Optional[Path] = None) -> dict[str, dict]:
    """ID ごとの最新の状態（hidden・corrected）。記録を先頭から順に適用する。"""
    path = path or overrides_path()
    state: dict[str, dict] = {}
    if not path.exists():
        return state
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        st = state.setdefault(o.get("id", ""), {"hidden": False, "corrected": ""})
        if o.get("action") == "hide":
            st["hidden"] = True
        elif o.get("action") == "unhide":
            st["hidden"] = False
        elif o.get("action") == "correct":
            st["corrected"] = o.get("text", "")
        elif o.get("action") == "uncorrect":
            st["corrected"] = ""
    return state


def apply_overrides(entries: list[Entry], path: Optional[Path] = None) -> None:
    state = override_state(path)
    for e in entries:
        st = state.get(e.id)
        if st:
            e.hidden, e.corrected = st["hidden"], st["corrected"]


def fact_id(text: str, source: str = "") -> str:
    """memory_facts.jsonl の 1 件の ID（一覧の ID と同じ計算）。"""
    return _id("fact", source or "会話から自動抽出", (text or "").strip())


def filter_facts(facts: list, path: Optional[Path] = None) -> list:
    """回答に使う記憶に、非表示・修正を反映する（元のファイルは変えない）。"""
    state = override_state(path)
    if not state:
        return facts
    from dataclasses import replace

    out = []
    for f in facts:
        st = state.get(fact_id(getattr(f, "text", ""), getattr(f, "source", "")))
        if not st:
            out.append(f)
        elif st["hidden"]:
            continue
        elif st["corrected"]:
            out.append(replace(f, text=st["corrected"]))
        else:
            out.append(f)
    return out


# --- 重複・矛盾の候補 ------------------------------------------------------
def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower()
    t = re.sub(r"[\s、。,.!?！？「」『』()（）\[\]・:：]", "", t)
    return re.sub(r"(です|でした|だ|である|ます|ました)$", "", t)


_TOPIC_RE = re.compile(r"^(.{2,20}?)(?:は|が|:|：)(.+)$")


def topic(text: str) -> Optional[tuple[str, str]]:
    m = _TOPIC_RE.match(normalize(text))
    return (m.group(1), m.group(2)) if m else None


def duplicates(entries: Iterable[Entry], threshold: float = 0.88) -> list[list[Entry]]:
    live = [e for e in entries if not e.hidden]
    groups: list[list[Entry]] = []
    used: set[str] = set()
    norm = {e.id: normalize(e.shown) for e in live}
    for i, a in enumerate(live):
        if a.id in used:
            continue
        g = [a]
        for b in live[i + 1 :]:
            if b.id in used:
                continue
            na, nb = norm[a.id], norm[b.id]
            if na == nb or (
                min(len(na), len(nb)) >= 6
                and difflib.SequenceMatcher(None, na, nb).ratio() >= threshold
            ):
                g.append(b)
                used.add(b.id)
        if len(g) > 1:
            used.add(a.id)
            groups.append(g)
    return groups


def contradictions(entries: Iterable[Entry]) -> list[tuple[str, list[Entry]]]:
    """「○○は△△」の○○が同じで、△△が違うものを候補にする（判断は利用者がする）。"""
    by: dict[str, list[tuple[str, Entry]]] = {}
    for e in entries:
        if e.hidden:
            continue
        tp = topic(e.shown)
        if tp:
            by.setdefault(tp[0], []).append((tp[1], e))
    out = []
    for key, items in by.items():
        values = {v for v, _ in items}
        if len(values) > 1:
            out.append((key, [e for _, e in items]))
    return out


def load_all(extra: Optional[dict[str, Path]] = None) -> list[Entry]:
    home = jarvis_home()
    entries = load_facts(home / "memory_facts.jsonl")
    entries += load_markdown(home / "MEMORY.md", "memory_md")
    entries += load_markdown(home / "USER.md", "user_md")
    entries += load_markdown(home / "lifesec" / "knowledge.md", "knowledge")
    for kind, p in (extra or {}).items():
        entries += load_markdown(p, kind)
    apply_overrides(entries)
    return entries


def report(entries: list[Entry]) -> str:
    kinds = {
        "fact": "会話から覚えた事実",
        "memory_md": "MEMORY.md",
        "user_md": "USER.md",
        "knowledge": "共通知識の要約",
    }
    lines = [
        f"記憶の一覧：{len(entries)} 件（非表示 {sum(e.hidden for e in entries)} 件）",
        "",
    ]
    for kind, label in kinds.items():
        group = [e for e in entries if e.kind == kind]
        if not group:
            continue
        lines.append(f"## {label}（{len(group)} 件）")
        for e in group:
            flag = "［非表示］" if e.hidden else ("［修正済み］" if e.corrected else "")
            trust = f" 信頼:{e.trust}" if e.trust else ""
            lines.append(
                f"- [{e.id}] {flag}{e.shown}　〈{e.source} {e.updated}{trust}〉"
            )
        lines.append("")
    dups = duplicates(entries)
    lines.append(f"## 重複の候補（{len(dups)} 組）")
    for g in dups:
        lines.append("- " + " ／ ".join(f"[{e.id}] {e.shown}" for e in g))
    cons = contradictions(entries)
    lines.append("")
    lines.append(f"## 矛盾の候補（{len(cons)} 組）：同じ話題で内容が違うもの")
    for key, g in cons:
        lines.append(
            f"- {key}：" + " ／ ".join(f"[{e.id}] {e.shown}（{e.updated}）" for e in g)
        )
    return "\n".join(lines)
