#!/usr/bin/env python3
"""Jarvis 画面用の小さな読み上げサーバー（Gemini の音声生成を使う）。

POST /tts  {"text": "...", "voice": "Charon"}  ->  audio/wav
GET  /tts/health                                 ->  {"ok": true, "model": "..."}

127.0.0.1 だけで待ち受け、外からは tailscale serve（自分の端末だけ）経由でのみ届く。
標準ライブラリだけで動く。API キーは環境変数 GEMINI_API_KEY から読む。
使う音声モデルは、起動時に API のモデル一覧から自動で選ぶ（名前に "tts" を含み
generateContent に対応するもの。flash-lite > flash > その他の順）。
環境変数 JARVIS_TTS_MODEL で固定もできる。
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API = os.environ.get("JARVIS_TTS_API", "https://generativelanguage.googleapis.com/v1beta")
HOST = "127.0.0.1"
PORT = int(os.environ.get("JARVIS_TTS_PORT", "8001"))
MAX_CHARS = 600
DEFAULT_VOICE = os.environ.get("JARVIS_TTS_VOICE", "Charon")
# 声の雰囲気（実在の人物の声を真似るのではなく、落ち着いた執事風の AI の話し方を指定する）。
# 長い日本語の指示はそのまま読み上げられることがあるため、
# 「Say in a ... tone: 本文」の短い英語の形で指示する。空にすると本文だけを送る。
STYLE = os.environ.get(
    "JARVIS_TTS_STYLE", "Say in a calm, low, refined and polite tone, like a composed butler"
)
VOICE_RE = re.compile(r"^[A-Za-z]{2,20}$")

_model: str | None = os.environ.get("JARVIS_TTS_MODEL") or None
_lock = threading.Lock()


def _key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY が設定されていません")
    return key


def _request(url: str, body: dict | None = None, timeout: float = 60) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST")
    req.add_header("x-goog-api-key", _key())
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _rank(name: str) -> tuple:
    n = name.lower()
    tier = 0 if "flash-lite" in n else 1 if "flash" in n else 3 if "pro" in n else 2
    nums = [int(x) for x in re.findall(r"\d+", n)]
    # 新しい版を優先（数字が大きいほど前）、preview より正式版を優先
    return (tier, "preview" in n, [-x for x in nums])


def pick_model() -> str:
    global _model
    with _lock:
        if _model:
            return _model
        names: list[str] = []
        token = ""
        for _ in range(10):
            url = f"{API}/models?pageSize=200" + (f"&pageToken={token}" if token else "")
            res = _request(url, timeout=20)
            for m in res.get("models", []):
                n = m.get("name", "").removeprefix("models/")
                if "tts" in n.lower() and "generateContent" in m.get(
                    "supportedGenerationMethods", []
                ):
                    names.append(n)
            token = res.get("nextPageToken", "")
            if not token:
                break
        if not names:
            raise RuntimeError("音声生成（TTS）に対応したモデルが見つかりません")
        _model = sorted(names, key=_rank)[0]
        return _model


def synthesize(text: str, voice: str) -> bytes:
    model = pick_model()
    body = {
        "contents": [{"parts": [{"text": f"{STYLE}: {text}" if STYLE else text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    res = _request(f"{API}/models/{model}:generateContent", body)
    try:
        part = next(
            p for p in res["candidates"][0]["content"]["parts"] if "inlineData" in p
        )
    except (KeyError, IndexError, StopIteration):
        raise RuntimeError("音声データが返ってきませんでした") from None
    mime = part["inlineData"].get("mimeType", "")
    pcm = base64.b64decode(part["inlineData"]["data"])
    if "wav" in mime:
        return pcm
    m = re.search(r"rate=(\d+)", mime)
    rate = int(m.group(1)) if m else 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:  # 16bit モノラル PCM を WAV に包む
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "jarvis-tts"
    timeout = 20  # 遅い・壊れた接続で待ち続けない

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/tts/health":
            return self._json(404, {"error": "not found"})
        try:
            self._json(200, {"ok": True, "model": pick_model(), "voice": DEFAULT_VOICE})
        except Exception as e:  # noqa: BLE001
            self._json(503, {"ok": False, "error": _describe(e)})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/tts":
            return self._json(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 20000:
                return self._json(400, {"error": "bad request"})
            req = json.loads(self.rfile.read(n))
            text = str(req.get("text", "")).strip()[:MAX_CHARS]
            voice = str(req.get("voice") or DEFAULT_VOICE)
            if not text:
                return self._json(400, {"error": "text is empty"})
            if not VOICE_RE.match(voice):
                voice = DEFAULT_VOICE
            self._send(200, synthesize(text, voice), "audio/wav")
        except Exception as e:  # noqa: BLE001
            self._json(502, {"error": _describe(e)})

    def log_message(self, fmt: str, *args) -> None:  # 本文は記録しない
        sys.stderr.write("%s %s\n" % (self.command, args[1] if len(args) > 1 else ""))


def _describe(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            msg = json.load(e).get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            msg = ""
        return f"Gemini API {e.code}: {msg[:300]}"
    return str(e)[:300]


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        # セットアップ時の確認用: モデルを選び、短い文を 1 回だけ音声にする
        try:
            print("model:", pick_model())
            wav = synthesize("こんにちは。ジャーヴィスです。", DEFAULT_VOICE)
            print("ok:", len(wav), "bytes")
        except Exception as e:  # noqa: BLE001
            print("error:", _describe(e))
            sys.exit(1)
        return
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"jarvis-tts listening on http://{HOST}:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
