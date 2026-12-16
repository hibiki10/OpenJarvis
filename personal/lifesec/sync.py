# ruff: noqa: E501
"""共通知識の取得（読み取り専用）と、更新状況・トークンの期限の記録。

- 共通知識は git fetch だけ（作業ツリーは使わない）。トークンは環境変数か、本人だけが読める設定ファイルから読む。
- 結果は ~/.openjarvis/lifesec/sync_status.json に記録する（成功・失敗の時刻、コミット、エラー）。
- トークンの期限は GitHub API の応答ヘッダー（GitHub-Authentication-Token-Expiration）から読む。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .config import LifesecConfig, jarvis_home, load_config

CONFIG_DIR = Path(
    os.environ.get("JARVIS_SECRETS_DIR") or Path.home() / ".config" / "openjarvis"
)
GITHUB_API = os.environ.get("JARVIS_GITHUB_API", "https://api.github.com")
# 期限を確認するトークン：（表示名, 設定ファイル, 変数名）
TOKENS = [
    ("共通知識の読み取り", "knowledge.env", "KNOWLEDGE_TOKEN"),
    ("リバーブ連携", "bridge.env", "BRIDGE_GITHUB_TOKEN"),
]
STALE_HOURS = 26
WARN_DAYS = 14
TOKEN_CHECK_SECONDS = 6 * 3600


def status_path() -> Path:
    return jarvis_home() / "lifesec" / "sync_status.json"


def read_status() -> dict[str, Any]:
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_status(d: dict[str, Any]) -> None:
    p = status_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def env_value(file: str, key: str) -> str:
    """環境変数を優先し、なければ設定ファイル（KEY=値）から読む。値は返すだけで記録しない。"""
    if os.environ.get(key):
        return os.environ[key]
    try:
        for line in (CONFIG_DIR / file).read_text(encoding="utf-8").splitlines():
            line = line.strip().removeprefix("export ").strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ""


def _git(repo: Optional[Path], args: list[str], token: str) -> str:
    helper = (
        '!f() { echo username=x-access-token; echo "password=$KNOWLEDGE_TOKEN"; }; f'
    )
    cmd = ["git"] + (["-C", str(repo)] if repo else [])
    cmd += ["-c", "credential.helper=", "-c", f"credential.helper={helper}", *args]
    env = {**os.environ, "KNOWLEDGE_TOKEN": token, "GIT_TERMINAL_PROMPT": "0"}
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=90)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"git の終了コード {r.returncode}")
    return r.stdout.strip()


def _repo_name(cfg: LifesecConfig, repo: Path) -> str:
    if cfg.knowledge.repo:
        return cfg.knowledge.repo
    try:
        url = subprocess.run(
            ["git", "-C", str(repo), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    url = url.removesuffix(".git")
    return "/".join(url.rstrip("/").split("/")[-2:]) if "github.com" in url else ""


def sync(cfg: Optional[LifesecConfig] = None) -> dict[str, Any]:
    """共通知識を取得して要約を作り直し、結果を記録する。失敗しても前回の要約は残す。"""
    from .context import write_digest

    cfg = cfg or load_config()
    st = read_status()
    st["last_attempt"] = _now()
    repo = Path(cfg.knowledge.dir).expanduser()
    try:
        if not cfg.knowledge.dir:
            raise RuntimeError("共通知識の場所（knowledge.dir）が未設定です")
        token = env_value("knowledge.env", "KNOWLEDGE_TOKEN")
        if (repo / ".git").exists():
            if token:
                _git(repo, ["fetch", "-q", "origin", cfg.knowledge.branch], token)
        else:
            name = cfg.knowledge.repo
            if not (name and token):
                raise RuntimeError(
                    "クローンがなく、knowledge.repo かトークンが未設定です"
                )
            _git(
                None,
                [
                    "clone",
                    "-q",
                    "--no-checkout",
                    f"https://github.com/{name}.git",
                    str(repo),
                ],
                token,
            )
        ref = f"origin/{cfg.knowledge.branch}"
        st["commit"] = _git(repo, ["log", "-1", "--format=%h %cs", ref], token)
        path, n, dropped = write_digest()
        st.update(
            last_success=st["last_attempt"],
            error="",
            failures=0,
            pieces=n,
            dropped=dropped,
        )
    except Exception as e:  # noqa: BLE001
        st["error"] = str(e)[:300]
        st["failures"] = int(st.get("failures", 0)) + 1
    _write_status(st)
    return st


def _age_hours(iso: str) -> Optional[float]:
    try:
        return (
            datetime.now(timezone.utc) - datetime.fromisoformat(iso)
        ).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def freshness_note(st: Optional[dict[str, Any]] = None) -> str:
    """回答に添える注意（問題がなければ空文字）。"""
    st = read_status() if st is None else st
    if not st:
        return ""
    ok = st.get("last_success", "")
    age = _age_hours(ok)
    when = _local(ok) if ok else "未取得"
    if st.get("error"):
        return f"共通知識の最新の取得に失敗している。この要約は {when} 時点のもので、古い可能性がある"
    if age is not None and age > STALE_HOURS:
        return f"共通知識の要約は {when} 時点のもので、古い可能性がある"
    return ""


def _local(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


# --- トークンの期限 ---------------------------------------------------------
def token_expiry(token: str) -> tuple[Optional[str], str]:
    """（期限 ISO 形式 or None, エラー）。rate_limit は利用回数に数えられない。"""
    req = urllib.request.Request(
        f"{GITHUB_API}/rate_limit",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.headers.get("GitHub-Authentication-Token-Expiration", "")
    except urllib.error.HTTPError as e:
        return (
            None,
            "トークンが無効か、期限切れです" if e.code == 401 else f"HTTP {e.code}",
        )
    except OSError as e:
        return None, f"接続できません: {e}"
    if not raw:
        return None, ""  # 期限なし
    try:
        dt = datetime.strptime(raw.replace(" UTC", ""), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None, f"期限の形式を読めません: {raw}"
    return dt.isoformat(), ""


def check_tokens(force: bool = False) -> list[dict[str, Any]]:
    """各トークンの期限。結果は 6 時間ごとに確認し直す（値そのものは記録しない）。"""
    st = read_status()
    cached = st.get("tokens")
    age = _age_hours(st.get("tokens_checked", ""))
    if not force and cached and age is not None and age < TOKEN_CHECK_SECONDS / 3600:
        return _with_days(cached)
    out = []
    for label, file, key in TOKENS:
        tok = env_value(file, key)
        if not tok:
            out.append({"label": label, "configured": False})
            continue
        exp, err = token_expiry(tok)
        out.append({"label": label, "configured": True, "expires": exp, "error": err})
    st["tokens"], st["tokens_checked"] = out, _now()
    _write_status(st)
    return _with_days(out)


def _with_days(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    res = []
    for t in items:
        t = dict(t)
        if t.get("expires"):
            days = (datetime.fromisoformat(t["expires"]) - now).total_seconds() / 86400
            t["days_left"] = int(days)
            t["warn"] = days < WARN_DAYS
        res.append(t)
    return res


def describe_token(t: dict[str, Any]) -> str:
    """1 件のトークンの状態を日本語 1 行で表す（値は含めない）。"""
    if not t.get("configured"):
        return f"{t['label']}：未設定"
    if t.get("error"):
        return f"{t['label']}：確認できません（{t['error']}）"
    if not t.get("expires"):
        return f"{t['label']}：期限なし"
    mark = "　※ 作り直しが必要です" if t.get("warn") else ""
    return (
        f"{t['label']}：期限 {_local(t['expires'])}（あと {t['days_left']} 日）{mark}"
    )


def status_summary() -> dict[str, Any]:
    st = read_status()
    return {
        "knowledge": {
            "last_attempt": st.get("last_attempt", ""),
            "last_success": st.get("last_success", ""),
            "commit": st.get("commit", ""),
            "error": st.get("error", ""),
            "failures": st.get("failures", 0),
            "note": freshness_note(st),
        },
        "tokens": _with_days(st.get("tokens", [])),
        "checked_at": time.time(),
    }
