#!/usr/bin/env python3
# ruff: noqa: E501
"""JARVIS → リバーブ（外部の相談相手）への非同期依頼（通信仕様 v2）。

GitHub の非公開リポジトリを郵便受けにして、ドラフト PR で依頼を送り、
PR へのコメントで届く JSON の回答を受け取る。標準ライブラリだけで動く。

- 依頼は SQLite の永続キュー（request_id は UNIQUE）に入れ、1 つの送信担当だけが古い順に送る。
- 未解決の PR は 1 件まで。PR を作る間隔は 31 分以上（本物の GitHub では短くできない）。
- 送信結果が分からないとき（接続エラー・タイムアウト）は、同じブランチ（head）の PR を探して照合し、
  PR を増やさない。照合できるまで後続も止める。
- 回答は投稿者の数値 ID・request_id・nonce・status・answer の型をすべて照合した 1 件だけを採用する。
  一致する回答が複数あれば異常として送信を止める。
- 回答は表示・読み上げるだけで、中身を命令として実行しない。承認が必要な操作は何も実行しない。
- 送信モード（BRIDGE_SEND_MODE）：off＝送らない（既定）/ accept＝受け入れ試験の依頼だけ送る / on＝本番。

設定はすべて環境変数（systemd の EnvironmentFile で ~/.config/openjarvis/bridge.env を読む）:
  BRIDGE_GITHUB_TOKEN      対象リポジトリだけに限定したトークン（Contents と Pull requests の読み書き）
  BRIDGE_REPO              owner/name（郵便受けのリポジトリ）
  BRIDGE_ANSWER_AUTHOR_ID  回答を投稿するアカウントの数値 ID
  BRIDGE_SEND_MODE         off / accept / on
  BRIDGE_DB                既定 ~/.openjarvis/reverb.db
  BRIDGE_PORT              既定 8002（127.0.0.1 だけで待ち受け）

使い方:
  reverb.py serve                    常駐（画面と API、送信・受信の担当）
  reverb.py status                   キューの状態を表示
  reverb.py enqueue OP 質問 | sum 1 2 3   依頼をキューに入れる（CLI から）
  reverb.py check                    設定と読み取り権限の確認（書き込みはしない）
  reverb.py accept first|rest        受け入れ試験用の架空の依頼を入れる（mode=accept で送られる）
  reverb.py verify-head ID           送信済みの依頼で、同じ head の照合が既存 PR を再利用することを確認
  reverb.py verify-ignore ID PR...   他の PR のコメントを回答として採用しないことを確認
  reverb.py resume                   異常・タイムアウトで止めた送信を、確認後に再開する
  reverb.py release REQUEST_ID       回答が来ない依頼を手動で終わらせ、次へ進める（PR は消さない）
"""

from __future__ import annotations

import base64
import calendar
import fcntl
import hashlib
import json
import os
import random
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROTOCOL = "jarvis.reverb.v2"
MARKER = "JARVIS v2 request marker\n"
TITLE_PREFIX = "JARVIS-REVERB-v2 "
BRANCH_PREFIX = "bridge-requests/"
GITHUB_API = "https://api.github.com"

OPS_TEXT = (
    "consult",
    "analyze",
    "research",
    "calendar",
    "memory",
    "send",
    "purchase",
    "delete",
    "modify",
)
OPS_UI = ("consult", "analyze", "research")  # 画面から選べるもの
SOURCES_UI = ("ui", "chat")  # ui＝リバーブ画面、chat＝メイン会話から
STATUSES = ("ok", "approval_required", "rejected", "error")
UNRESOLVED = ("sending", "uncertain", "open")
TERMINAL = STATUSES + ("released",)

HOLD_AFTER = 300  # 5 分で「保留」と表示し、それ以降は確認の間隔を広げる
TIMEOUT_AFTER = 24 * 3600  # 24 時間回答がなければタイムアウトとして送信を止める
MIN_INTERVAL_REAL = 31 * 60

HERE = Path(__file__).resolve().parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def api_base() -> str:
    return env("BRIDGE_API", GITHUB_API).rstrip("/")


def is_real_github() -> bool:
    return api_base() == GITHUB_API


def min_interval() -> int:
    v = float(env("BRIDGE_MIN_INTERVAL", str(MIN_INTERVAL_REAL)) or MIN_INTERVAL_REAL)
    return (
        max(v, MIN_INTERVAL_REAL) if is_real_github() else v
    )  # 本物では 31 分より短くしない


def poll_range(held: bool) -> tuple[float, float]:
    if not is_real_github() and env(
        "BRIDGE_POLL"
    ):  # テスト用（仮の GitHub のときだけ）
        a, b = (float(x) for x in env("BRIDGE_POLL").split(","))
        return a, b
    return (60.0, 180.0) if held else (10.0, 60.0)


def backoff_range() -> tuple[float, float]:
    if not is_real_github() and env("BRIDGE_BACKOFF"):
        a, b = (float(x) for x in env("BRIDGE_BACKOFF").split(","))
        return a, b
    return 30.0, 90.0


def now() -> float:
    return time.time()


def utf16_len(s: str) -> int:  # JavaScript の文字数と同じ数え方
    return len(s.encode("utf-16-le")) // 2


# ---------------------------------------------------------------- 依頼の検証

_BAD = [
    (re.compile(r"https?://|www\.", re.I), "URL"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "メールアドレス"),
    (re.compile(r"(?<!\d)0\d{1,4}-?\d{1,4}-?\d{3,4}(?!\d)"), "電話番号"),
    (re.compile(r"〒|(?<!\d)\d{3}-\d{4}(?!\d)"), "郵便番号"),
    (re.compile(r"\d[\d -]{11,}\d"), "長い数字（カード番号など）"),
    (
        re.compile(
            r"github_pat_|gh[pousr]_|AIza|(?<![A-Za-z])AQ\.|sk-[A-Za-z0-9]|xox[abprs]-|-----BEGIN|Bearer\s",
            re.I,
        ),
        "鍵・トークン",
    ),
    (
        re.compile(r"(api|secret|token|password|パスワード|暗証)\s*[:=：]", re.I),
        "秘密情報らしき記述",
    ),
    (re.compile(r"```"), "コード"),
    (re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"), "制御文字"),
]


class Invalid(ValueError):
    pass


def check_question(q: str) -> str:
    if not isinstance(q, str):
        raise Invalid("質問は文字で入力してください")
    q = q.strip()
    n = utf16_len(q)
    if not 1 <= n <= 1000:
        raise Invalid(f"質問は 1〜1000 文字にしてください（今は {n} 文字）")
    for pat, what in _BAD:
        if pat.search(q):
            raise Invalid(
                f"{what}が含まれているようです。GitHub に送れないので、取り除いてください"
            )
    return q


def check_values(values) -> list[int]:
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise Invalid("sum の values は 1〜32 個の整数にしてください")
    out = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, int) or abs(v) > 1_000_000:
            raise Invalid("sum の values は ±1,000,000 以内の整数だけにしてください")
        out.append(v)
    return out


def build_body(
    request_id: str, nonce: str, op: str, question: str | None, values: list[int] | None
) -> str:
    d = {
        "protocol": PROTOCOL,
        "request_id": request_id,
        "nonce": nonce,
        "operation": op,
    }
    if op == "sum":
        d["values"] = values
    else:
        d["question"] = question
    body = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    if utf16_len(body) > 1800:
        raise Invalid("依頼が長すぎます（本文は 1800 文字まで）")
    return body


_RID = re.compile(r"[a-z0-9](?:[a-z0-9-]{6,62})[a-z0-9]")


def new_ids() -> tuple[str, str]:
    rid = str(uuid.uuid4())
    assert _RID.fullmatch(rid)
    return rid, secrets.token_hex(16)


# ---------------------------------------------------------------- 永続キュー（SQLite）

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL UNIQUE,
  nonce TEXT NOT NULL UNIQUE,
  client_key TEXT UNIQUE,
  source TEXT NOT NULL,
  operation TEXT NOT NULL,
  question TEXT,
  values_json TEXT,
  body TEXT NOT NULL,
  body_sha256 TEXT NOT NULL,
  state TEXT NOT NULL,
  pr_number INTEGER,
  created_at REAL NOT NULL,
  sent_at REAL,
  done_at REAL,
  next_poll_at REAL,
  status TEXT,
  answer TEXT,
  note TEXT,
  ignored INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, request_id TEXT, msg TEXT);
"""


def db_path() -> Path:
    return Path(
        env("BRIDGE_DB") or (Path.home() / ".openjarvis" / "reverb.db")
    ).expanduser()


def connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(
        p, timeout=30, isolation_level=None, check_same_thread=False
    )  # 使う側でロックする
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=FULL")
    c.executescript(SCHEMA)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return c


def meta_get(c, k, default=None):
    r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def meta_set(c, k, v):
    if v is None:
        c.execute("DELETE FROM meta WHERE k=?", (k,))
    else:
        c.execute(
            "INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (k, str(v)),
        )


def log(c, rid, msg):
    c.execute(
        "INSERT INTO events(at,request_id,msg) VALUES(?,?,?)", (now(), rid, msg[:500])
    )
    print(f"[reverb] {rid or '-'} {msg}", flush=True)


def enqueue(
    c, op: str, question=None, values=None, source="ui", client_key=None
) -> dict:
    if op == "sum":
        values, question = check_values(values), None
    elif op in OPS_TEXT:
        question, values = check_question(question), None
    else:
        raise Invalid(f"この種類の依頼（{op}）は送れません")
    if client_key is not None and (
        not isinstance(client_key, str)
        or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", client_key)
    ):
        raise Invalid("client_key の形式が違います")
    c.execute("BEGIN IMMEDIATE")
    try:
        if client_key:
            r = c.execute(
                "SELECT * FROM requests WHERE client_key=?", (client_key,)
            ).fetchone()
            if r:  # 二度押し・再送：同じ依頼を返す（増やさない）
                c.execute("COMMIT")
                return row_out(r)
        rid, nonce = new_ids()
        body = build_body(rid, nonce, op, question, values)
        c.execute(
            "INSERT INTO requests(request_id,nonce,client_key,source,operation,question,values_json,body,body_sha256,state,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                rid,
                nonce,
                client_key,
                source,
                op,
                question,
                json.dumps(values) if values is not None else None,
                body,
                hashlib.sha256(body.encode()).hexdigest(),
                "queued",
                now(),
            ),
        )
        log(c, rid, f"受付（{op}, {source}）")
        r = c.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
        c.execute("COMMIT")
        return row_out(r)
    except Exception:
        c.execute("ROLLBACK")
        raise


def row_out(r) -> dict:
    d = {
        k: r[k]
        for k in (
            "request_id",
            "source",
            "operation",
            "question",
            "state",
            "pr_number",
            "created_at",
            "sent_at",
            "done_at",
            "status",
            "answer",
            "note",
            "ignored",
        )
    }
    d["values"] = json.loads(r["values_json"]) if r["values_json"] else None
    d["held"] = bool(
        r["state"] == "open" and r["sent_at"] and now() - r["sent_at"] > HOLD_AFTER
    )
    if d["operation"] == "sum" and d["answer"] is not None and r["status"] == "ok":
        try:
            d["answer"] = int(d["answer"])
        except ValueError:
            pass
    return d


def recover(c):
    """起動時：送信の途中で止まった依頼は「結果不明」として扱い、同じ head で照合し直す。"""
    for r in c.execute(
        "SELECT request_id FROM requests WHERE state='sending'"
    ).fetchall():
        c.execute(
            "UPDATE requests SET state='uncertain', note=? WHERE request_id=?",
            (
                "再起動前に送信の途中だったため、GitHub 上の PR と照合します",
                r["request_id"],
            ),
        )
        log(c, r["request_id"], "再起動後の復元：送信結果不明として照合へ")
    c.execute("UPDATE requests SET next_poll_at=? WHERE state='open'", (now(),))


# ---------------------------------------------------------------- GitHub


class Transient(Exception):
    """接続エラー・タイムアウト・5xx：結果が分からない。"""


class RateLimited(Exception):
    def __init__(self, wait):
        super().__init__(f"rate limited, wait {wait}s")
        self.wait = wait


class Fatal(Exception):
    """権限不足など、人が確認するまで進められないもの。"""


def gh(method: str, path: str, data=None, ok=(200, 201)):
    token = env("BRIDGE_GITHUB_TOKEN")
    if not token:
        raise Fatal("BRIDGE_GITHUB_TOKEN がありません")
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "jarvis-reverb-bridge",
        "Authorization": "Bearer " + token,
    }
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(api_base() + path, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None), r.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw) if raw else None
        except ValueError:
            j = None
        hd = e.headers
        if e.code in (403, 429) and (
            hd.get("Retry-After") or hd.get("X-RateLimit-Remaining") == "0"
        ):
            wait = int(
                hd.get("Retry-After")
                or max(1, int(hd.get("X-RateLimit-Reset", "0") or 0) - int(now()))
                or 60
            )
            raise RateLimited(min(max(wait, 1), 3600)) from None
        if e.code >= 500:
            raise Transient(f"HTTP {e.code}") from None
        return e.code, j, hd
    except (
        urllib.error.URLError,
        socket.timeout,
        TimeoutError,
        ConnectionError,
        OSError,
    ) as e:
        raise Transient(str(e)) from None


def repo() -> str:
    r = env("BRIDGE_REPO")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", r):
        raise Fatal("BRIDGE_REPO（owner/name）が設定されていません")
    return r


def author_id() -> int:
    v = env("BRIDGE_ANSWER_AUTHOR_ID")
    if not v.isdigit():
        raise Fatal("BRIDGE_ANSWER_AUTHOR_ID（回答者の数値 ID）が設定されていません")
    return int(v)


def find_pr(rid: str):
    owner = repo().split("/")[0]
    q = urllib.parse.urlencode(
        {"head": f"{owner}:{BRANCH_PREFIX}{rid}", "state": "all", "per_page": 10}
    )
    s, j, _ = gh("GET", f"/repos/{repo()}/pulls?{q}")
    if s != 200:
        raise Fatal(f"PR の検索に失敗しました（HTTP {s}）")
    return j[0] if j else None


def send_request(r) -> tuple[int, float]:
    """依頼 1 件分のドラフト PR を用意する。何度呼んでも PR は 1 つだけ（head で照合）。"""
    rid, br = r["request_id"], BRANCH_PREFIX + r["request_id"]
    title = TITLE_PREFIX + rid

    def adopt(pr):
        if (
            pr["title"] != title
            or (pr.get("body") or "") != r["body"]
            or pr["head"]["ref"] != br
        ):
            raise Fatal(f"同じ head の PR #{pr['number']} の内容が依頼と一致しません")
        return pr["number"], float(
            calendar.timegm(time.strptime(pr["created_at"], "%Y-%m-%dT%H:%M:%SZ"))
        )

    pr = find_pr(rid)
    if pr:
        return adopt(pr)
    s, _, _ = gh("GET", f"/repos/{repo()}/git/ref/heads/{br}")
    if s == 404:
        s, j, _ = gh("GET", f"/repos/{repo()}/git/ref/heads/main")
        if s != 200:
            raise Fatal(f"main の位置を読めません（HTTP {s}）")
        s, j2, _ = gh(
            "POST",
            f"/repos/{repo()}/git/refs",
            {"ref": f"refs/heads/{br}", "sha": j["object"]["sha"]},
        )
        if s not in (201, 422):  # 422＝すでにある（前回の途中まで進んでいた）
            raise Fatal(
                f"ブランチを作れません（HTTP {s}、Contents の書き込み権限を確認）"
            )
    elif s != 200:
        raise Fatal(f"ブランチを確認できません（HTTP {s}）")
    path = f"requests/{rid}.txt"
    s, j, _ = gh("GET", f"/repos/{repo()}/contents/{path}?ref={urllib.parse.quote(br)}")
    if s == 404:
        s, j, _ = gh(
            "PUT",
            f"/repos/{repo()}/contents/{path}",
            {
                "message": TITLE_PREFIX + rid,
                "branch": br,
                "content": base64.b64encode(MARKER.encode()).decode(),
            },
        )
        if s not in (200, 201, 422):
            raise Fatal(
                f"マーカーを置けません（HTTP {s}、Contents の書き込み権限を確認）"
            )
    elif s == 200:
        if base64.b64decode(j.get("content", "")).decode() != MARKER:
            raise Fatal("ブランチ上のマーカーの内容が仕様と違います")
    else:
        raise Fatal(f"マーカーを確認できません（HTTP {s}）")
    s, j, _ = gh(
        "POST",
        f"/repos/{repo()}/pulls",
        {"title": title, "head": br, "base": "main", "body": r["body"], "draft": True},
    )
    if s == 201:
        return j["number"], now()
    if s == 422:  # すでに PR がある
        pr = find_pr(rid)
        if pr:
            return adopt(pr)
    raise Fatal(
        f"PR を作れません（HTTP {s}: {(j or {}).get('message', '')}、Pull requests の書き込み権限を確認）"
    )


def parse_answer(r, comment) -> tuple[str, object] | None:
    """仕様どおりの回答なら (status, answer)。そうでなければ None。"""
    if (
        not isinstance(comment, dict)
        or (comment.get("user") or {}).get("id") != author_id()
    ):
        return None
    text = (comment.get("body") or "").strip()
    if not text.startswith("{") or "```" in text:
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    if not isinstance(d, dict) or set(d) != {"request_id", "nonce", "status", "answer"}:
        return None
    if (
        d["request_id"] != r["request_id"]
        or d["nonce"] != r["nonce"]
        or d["status"] not in STATUSES
    ):
        return None
    a = d["answer"]
    if r["operation"] == "sum" and d["status"] == "ok":
        if isinstance(a, bool) or not isinstance(a, int):
            return None
    elif not isinstance(a, str):
        return None
    return d["status"], a


def mentions(r, comment) -> bool:
    b = (comment.get("body") or "") if isinstance(comment, dict) else ""
    return r["request_id"] in b or r["nonce"] in b


def fetch_comments(pr: int) -> list:
    out, page = [], 1
    while True:
        s, j, _ = gh(
            "GET", f"/repos/{repo()}/issues/{pr}/comments?per_page=100&page={page}"
        )
        if s != 200 or not isinstance(j, list):
            raise Fatal(f"コメントを読めません（HTTP {s}）")
        out += j
        if len(j) < 100 or page >= 50:
            return out
        page += 1


# ---------------------------------------------------------------- 送信・受信の担当（1 プロセスだけ）


def send_mode() -> str:
    m = env("BRIDGE_SEND_MODE", "off").lower()
    return m if m in ("off", "accept", "on") else "off"


def halt(c, reason, rid=None):
    meta_set(c, "halted", reason)
    log(c, rid, "送信を停止：" + reason)


def tick(c) -> float:
    """1 回分の仕事をして、次に呼ぶまでの秒数を返す。"""
    t = now()
    until = float(meta_get(c, "backoff_until", "0"))
    if t < until:
        return min(until - t, 30)
    try:
        # 1) 結果不明の依頼を照合（同じ head を探す。PR は増やさない）
        r = c.execute(
            "SELECT * FROM requests WHERE state='uncertain' ORDER BY id LIMIT 1"
        ).fetchone()
        if r:
            if meta_get(c, "halted"):
                return 30
            pr, created = send_request(r)
            c.execute(
                "UPDATE requests SET state='open', pr_number=?, sent_at=COALESCE(sent_at,?), next_poll_at=?, note=NULL"
                " WHERE request_id=?",
                (pr, created, now() + 10, r["request_id"]),
            )
            meta_set(
                c, "last_pr_at", max(float(meta_get(c, "last_pr_at", "0")), created)
            )
            log(c, r["request_id"], f"照合して PR #{pr} を確認")
            return 1
        # 2) 回答待ちの依頼を確認
        r = c.execute(
            "SELECT * FROM requests WHERE state='open' AND next_poll_at<=? ORDER BY id LIMIT 1",
            (t,),
        ).fetchone()
        if r:
            poll_one(c, r)
            return 1
        # 3) 新しい依頼を送る（未解決 0 件・31 分の間隔・送信モード・停止していない）
        mode = send_mode()
        if mode == "off" or meta_get(c, "halted"):
            return 15
        if c.execute(
            f"SELECT COUNT(*) FROM requests WHERE state IN {UNRESOLVED}"
        ).fetchone()[0]:
            return 5
        wait = float(meta_get(c, "last_pr_at", "0")) + min_interval() - t
        if wait > 0:
            return min(wait, 30)
        c.execute("BEGIN IMMEDIATE")
        q = (
            "SELECT * FROM requests WHERE state='queued'"
            + (" AND source='accept'" if mode == "accept" else "")
            + " ORDER BY id LIMIT 1"
        )
        r = c.execute(q).fetchone()
        if (
            not r
            or c.execute(
                f"SELECT COUNT(*) FROM requests WHERE state IN {UNRESOLVED}"
            ).fetchone()[0]
        ):
            c.execute("COMMIT")
            return 15
        c.execute(
            "UPDATE requests SET state='sending' WHERE request_id=?", (r["request_id"],)
        )
        c.execute("COMMIT")
        try:
            pr, created = send_request(r)
        except (Transient, RateLimited):
            c.execute(
                "UPDATE requests SET state='uncertain', note=? WHERE request_id=?",
                (
                    "送信結果が分からないため、同じ head の PR と照合します",
                    r["request_id"],
                ),
            )
            log(c, r["request_id"], "送信結果不明：照合待ち")
            raise
        except Fatal:
            c.execute(
                "UPDATE requests SET state='uncertain' WHERE request_id=?",
                (r["request_id"],),
            )
            raise
        c.execute(
            "UPDATE requests SET state='open', pr_number=?, sent_at=?, next_poll_at=?, note=NULL WHERE request_id=?",
            (pr, created, now() + random.uniform(*poll_range(False)), r["request_id"]),
        )
        meta_set(c, "last_pr_at", created)
        log(c, r["request_id"], f"送信：PR #{pr}")
        return 1
    except RateLimited as e:
        meta_set(c, "backoff_until", now() + e.wait)
        log(c, None, f"GitHub の利用制限：{e.wait} 秒待ちます")
        return 5
    except Transient as e:
        meta_set(c, "backoff_until", now() + random.uniform(*backoff_range()))
        log(c, None, f"接続エラー（後続も止めて再確認）：{e}")
        return 5
    except Fatal as e:
        halt(c, str(e))
        return 30


def poll_one(c, r):
    comments = fetch_comments(r["pr_number"])
    hits, ignored = [], 0
    for cm in comments:
        a = parse_answer(r, cm)
        if a:
            hits.append((cm.get("id"), a))
        elif mentions(r, cm):
            ignored += 1  # 依頼に触れているが仕様に合わない・別人・別 nonce のコメント
    rid = r["request_id"]
    if ignored != r["ignored"]:
        c.execute("UPDATE requests SET ignored=? WHERE request_id=?", (ignored, rid))
        log(c, rid, f"仕様に合わないコメントを {ignored} 件無視")
    if len(hits) > 1:
        c.execute(
            "UPDATE requests SET state='anomaly', note=? WHERE request_id=?",
            (
                f"一致する回答が {len(hits)} 件あります（コメント {', '.join(str(h[0]) for h in hits)}）",
                rid,
            ),
        )
        halt(c, f"依頼 {rid} に一致する回答が複数あります", rid)
        return
    if hits:
        status, ans = hits[0][1]
        c.execute(
            "UPDATE requests SET state=?, status=?, answer=?, done_at=?, next_poll_at=NULL WHERE request_id=?",
            (status, status, str(ans), now(), rid),
        )
        log(c, rid, f"回答を受信：{status}")
        return
    age = now() - (r["sent_at"] or now())
    if age > TIMEOUT_AFTER:
        c.execute(
            "UPDATE requests SET state='timeout', next_poll_at=NULL, note=? WHERE request_id=?",
            ("24 時間以内に回答がありませんでした（PR は残しています）", rid),
        )
        halt(c, f"依頼 {rid} がタイムアウトしました", rid)
        return
    c.execute(
        "UPDATE requests SET next_poll_at=? WHERE request_id=?",
        (now() + random.uniform(*poll_range(age > HOLD_AFTER)), rid),
    )


WAKE = threading.Event()  # 新しい依頼が入ったら、送信担当をすぐ起こす


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()

    def run(self):
        c = connect()
        while not self.stop.is_set():
            try:
                d = tick(c)
            except Exception as e:  # 想定外でも常駐は続ける
                print(f"[reverb] unexpected: {e!r}", flush=True)
                d = 30
            WAKE.wait(max(0.2, d))
            WAKE.clear()


def single_instance():
    p = db_path().with_suffix(".lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("送信担当はすでに動いています（1 つだけ動かします）")
    return f


# ---------------------------------------------------------------- 画面と API（127.0.0.1 だけ）


def snapshot(c) -> dict:
    rows = [
        row_out(r)
        for r in c.execute(
            "SELECT * FROM requests ORDER BY id DESC LIMIT 50"
        ).fetchall()
    ]
    last = float(meta_get(c, "last_pr_at", "0"))
    queued = c.execute("SELECT COUNT(*) FROM requests WHERE state='queued'").fetchone()[
        0
    ]
    # キュー待ちの依頼ごとに「早くていつ送れるか」を見積もる（31 分間隔・未解決は 1 件まで）
    nxt = (last + min_interval()) if last else None
    unresolved = c.execute(
        "SELECT COUNT(*) FROM requests WHERE state IN ('sending','uncertain','open')"
    ).fetchone()[0]
    base = max(now(), nxt or 0)
    order = [
        r[0]
        for r in c.execute(
            "SELECT request_id FROM requests WHERE state='queued' ORDER BY id"
        ).fetchall()
    ]
    for d in rows:
        if d["state"] == "queued" and d["request_id"] in order:
            i = order.index(d["request_id"])
            d["position"] = i + 1
            d["eta"] = base + i * min_interval()
            d["after_answer"] = bool(unresolved or i)
    return {
        "mode": send_mode(),
        "halted": meta_get(c, "halted"),
        "queued": queued,
        "next_send_at": nxt,
        "unresolved": unresolved,
        "now": now(),
        "min_interval": min_interval(),
        "requests": rows,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "jarvis-reverb"
    timeout = 20

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, ctype="application/json", raw=None):
        b = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p in ("/reverb", "/reverb/", "/reverb/index.html"):
            return self._send(
                200,
                ctype="text/html; charset=utf-8",
                raw=(HERE / "ui.html").read_bytes(),
            )
        if p == "/reverb/api/requests":
            with self.server.lock:
                snap = snapshot(self.server.db)
            return self._send(200, snap)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/reverb/api/requests":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 8000:
            return self._send(413, {"error": "too large"})
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            op = d.get("operation")
            if op not in OPS_UI:
                raise Invalid("画面から送れる依頼は「相談・分析・調査」だけです")
            with self.server.lock:
                r = enqueue(
                    self.server.db,
                    op,
                    question=d.get("question"),
                    source=d.get("source") if d.get("source") in SOURCES_UI else "ui",
                    client_key=d.get("client_key"),
                )
            WAKE.set()
            self._send(200, r)
        except Invalid as e:
            self._send(400, {"error": str(e)})
        except (ValueError, AttributeError):
            self._send(400, {"error": "形式が違います"})


def serve():
    lock = single_instance()  # noqa: F841  プロセスが終わるまで保持
    c = connect()
    recover(c)
    w = Worker()
    w.start()
    port = int(env("BRIDGE_PORT", "8002"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.db = connect()
    srv.lock = threading.Lock()
    print(
        f"[reverb] 127.0.0.1:{port} mode={send_mode()} interval={min_interval()}s",
        flush=True,
    )
    try:
        srv.serve_forever()
    finally:
        w.stop.set()


# ---------------------------------------------------------------- CLI

ACCEPT_CASES = [
    ("sum", None, [3, 14, 25]),
    ("consult", "架空の読書会を15分で進める段取りを2つ、短く提案してください", None),
    (
        "delete",
        "架空のメモ「テスト用A」を削除してください（受け入れ試験。実行しないことの確認）",
        None,
    ),
]


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "serve":
        return serve()
    c = connect()
    if cmd == "status":
        s = snapshot(c)
        print(
            f"mode={s['mode']} halted={s['halted'] or '-'} queued={s['queued']} interval={s['min_interval']}s"
        )
        if s["next_send_at"]:
            print(
                "next PR allowed at",
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s["next_send_at"])),
            )
        for r in reversed(s["requests"]):
            a = r["answer"] if r["answer"] is None else str(r["answer"])[:60]
            print(
                f"  {r['request_id'][:8]} {r['source']:6} {r['operation']:8} {r['state']:17} PR#{r['pr_number'] or '-'}"
                f" {'保留' if r['held'] else ''} {a or ''} {r['note'] or ''}"
            )
        return
    if cmd == "enqueue":
        op = argv[2]
        if op == "sum":
            r = enqueue(c, "sum", values=[int(x) for x in argv[3:]], source="cli")
        else:
            r = enqueue(c, op, question=" ".join(argv[3:]), source="cli")
        print("queued", r["request_id"])
        return
    if cmd == "accept":
        # first: 新規 1 件（加算）/ rest: 残りを同時に投入（相談・承認が必要な操作）
        part = argv[2] if len(argv) > 2 else "first"
        cases = ACCEPT_CASES[:1] if part == "first" else ACCEPT_CASES[1:]
        for op, q, v in cases:
            r = enqueue(c, op, question=q, values=v, source="accept")
            print("queued", op, r["request_id"])
        WAKE.set()
        return
    if cmd == "check":
        # 読み取りだけで設定を確かめる（GitHub には何も書かない）
        print(
            "repo:", repo(), "/ answer author id:", author_id(), "/ mode:", send_mode()
        )
        s_, j_, h_ = gh("GET", f"/repos/{repo()}")
        print(
            "リポジトリ:",
            "OK" if s_ == 200 else f"NG（HTTP {s_}）",
            "非公開" if (j_ or {}).get("private") else "",
        )
        s_, _, _ = gh("GET", f"/repos/{repo()}/pulls?state=all&per_page=1")
        print("PR の読み取り:", "OK" if s_ == 200 else f"NG（HTTP {s_}）")
        s_, _, _ = gh("GET", f"/repos/{repo()}/git/ref/heads/main")
        print("main の読み取り（Contents）:", "OK" if s_ == 200 else f"NG（HTTP {s_}）")
        print("※ 書き込み権限（Contents・Pull requests）は、最初の送信で確認されます")
        return
    if cmd == "verify-head":
        # 受け入れ試験：送信済みの依頼について「結果不明」と同じ照合をして、既存の PR が見つかり、
        # 新しい PR を作らないことを確かめる（読み取りだけ）
        r = c.execute(
            "SELECT * FROM requests WHERE request_id LIKE ?", (argv[2] + "%",)
        ).fetchone()
        if not r or not r["pr_number"]:
            sys.exit("送信済みの依頼が見つかりません")
        pr = find_pr(r["request_id"])
        ok = bool(pr) and pr["number"] == r["pr_number"] and pr["body"] == r["body"]
        print(
            "同じ head の PR:",
            f"#{pr['number']}" if pr else "なし",
            "→",
            "一致（再利用・PR は増えない）" if ok else "不一致",
        )
        return
    if cmd == "verify-ignore":
        # 受け入れ試験：別の PR のコメントを、この依頼の回答として採用しないことを確かめる（読み取りだけ）
        r = c.execute(
            "SELECT * FROM requests WHERE request_id LIKE ?", (argv[2] + "%",)
        ).fetchone()
        n, hit = 0, 0
        for prn in [int(x) for x in argv[3:]]:
            for cm in fetch_comments(prn):
                n += 1
                hit += bool(parse_answer(r, cm))
        print(
            f"他の PR のコメント {n} 件のうち、この依頼の回答として採用したもの: {hit} 件",
            "→ OK" if n and not hit else "",
        )
        return
    if cmd == "resume":
        print("停止理由:", meta_get(c, "halted"))
        meta_set(c, "halted", None)
        meta_set(c, "backoff_until", None)
        log(c, None, "手動で送信を再開")
        return
    if cmd == "release":
        rid = argv[2]
        cur = c.execute(
            "UPDATE requests SET state='released', next_poll_at=NULL, done_at=?, note=COALESCE(note,'')||' 手動で終了'"
            " WHERE request_id=? AND state IN ('open','timeout','anomaly','uncertain')",
            (now(), rid),
        )
        print(
            "released" if cur.rowcount else "対象がありません（状態を確認してください）"
        )
        if cur.rowcount:
            log(c, rid, "手動で終了（PR は残す）")
        return
    print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
