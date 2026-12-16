# ruff: noqa: E501
"""記憶の管理画面（/memory）。127.0.0.1 だけで待ち受け、tailscale serve 経由で自分の端末にだけ見せる。

- 一覧：覚えた事実・USER.md・MEMORY.md・共通知識の要約（情報源・更新日時・重複・矛盾の候補）
- 操作：覚えた事実の「修正」「非表示（削除の代わり）」「元に戻す」。すべて overrides.jsonl への追記で、元のファイルは変えない
- 状態：共通知識の取得状況、トークンの期限、AI 音声の今日の利用回数、外部 AI へ送る設定
書き込みの API は、独自ヘッダー（X-Jarvis-Admin）付きの JSON だけを受け付ける（よそのページからの送信を防ぐ）。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import registry, sync
from .config import load_config

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("JARVIS_LIFESEC_PORT", "8003"))
TTS_USAGE_URL = os.environ.get(
    "JARVIS_TTS_USAGE_URL", "http://127.0.0.1:8001/tts/usage"
)
_sync_lock = threading.Lock()
_last_sync = [0.0]


def _tts_usage() -> dict:
    try:
        with urllib.request.urlopen(TTS_USAGE_URL, timeout=3) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001
        return {}


def state() -> dict:
    entries = registry.load_all()
    by_id = {e.id: e for e in entries}
    dups = registry.duplicates(entries)
    cons = registry.contradictions(entries)
    mark: dict[str, list[str]] = {}
    for g in dups:
        for e in g:
            mark.setdefault(e.id, []).append("重複の候補")
    for topic, g in cons:
        for e in g:
            mark.setdefault(e.id, []).append(f"矛盾の候補（{topic}）")
    cfg = load_config()
    return {
        "entries": [
            {
                "id": e.id,
                "kind": e.kind,
                "source": e.source,
                "text": e.text,
                "shown": e.shown,
                "updated": e.updated,
                "trust": e.trust,
                "hidden": e.hidden,
                "corrected": e.corrected,
                "editable": e.kind == "fact",
                "flags": mark.get(e.id, []),
            }
            for e in entries
        ],
        "duplicates": [[e.id for e in g] for g in dups],
        "contradictions": [{"topic": t, "ids": [e.id for e in g]} for t, g in cons],
        "sync": sync.status_summary(),
        "tts": _tts_usage(),
        "send": vars(cfg.send),
        "counts": {"total": len(by_id), "hidden": sum(e.hidden for e in entries)},
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "jarvis-lifesec"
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
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        p = urllib.parse.urlparse(self.path).path
        if p in ("/memory", "/memory/", "/memory/index.html"):
            return self._send(
                200,
                ctype="text/html; charset=utf-8",
                raw=(HERE / "admin.html").read_bytes(),
            )
        if p == "/memory/api/state":
            try:
                return self._send(200, state())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)[:200]})
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        p = urllib.parse.urlparse(self.path).path
        if self.headers.get("X-Jarvis-Admin") != "1" or "json" not in (
            self.headers.get("Content-Type") or ""
        ):
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 4000:
            return self._send(413, {"error": "too large"})
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "形式が違います"})
        if p == "/memory/api/override":
            ids = {e.id: e for e in registry.load_all()}
            e = ids.get(str(d.get("id", "")))
            if not e:
                return self._send(
                    404, {"error": "見つかりません（一覧を更新してください）"}
                )
            if e.kind != "fact":
                return self._send(
                    400, {"error": "変更できるのは「覚えた事実」だけです"}
                )
            action = d.get("action")
            text = str(d.get("text", ""))[:500]
            try:
                rec = registry.record_override(e.id, action, text)
            except ValueError as err:
                return self._send(400, {"error": str(err)})
            return self._send(200, {"ok": True, "record": rec})
        if p == "/memory/api/sync":
            with _sync_lock:
                if time.time() - _last_sync[0] < 60:
                    return self._send(
                        429, {"error": "1 分ほど待ってからもう一度どうぞ"}
                    )
                _last_sync[0] = time.time()
                st = sync.sync()
                sync.check_tokens(force=True)
            return self._send(
                200, {"ok": not st.get("error"), "error": st.get("error", "")}
            )
        self._send(404, {"error": "not found"})


def serve() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[lifesec] 127.0.0.1:{PORT}/memory", flush=True)
    srv.serve_forever()
