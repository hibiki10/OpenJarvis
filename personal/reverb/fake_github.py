# ruff: noqa: E501
"""テスト用の仮の GitHub（郵便受けリポジトリ 1 つ分）と、仮のリバーブ。

本物の GitHub には一切つながない。PR が作られると、scenario に従って回答コメントを付ける。
"""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AUTHOR_ID = 4242
OTHER_ID = 777


class State:
    def __init__(self, repo="owner/bridge"):
        self.repo = repo
        self.lock = threading.Lock()
        self.refs = {"main": "a" * 40}
        self.files = {}  # (branch, path) -> bytes
        self.prs = []  # dicts
        self.comments = {}  # pr -> list
        self.cid = 1000
        self.calls = []
        self.scenario = {}  # request_id -> behaviour
        self.default = "ok"
        self.drop_after_pr_create = 0  # 作成は成功させて、接続を切る回数
        self.fail_pr_create = 0  # 500 を返す回数（作成しない）
        self.rate_limit_once = False
        self.answer_delay = 0.0
        self.pending = []  # (due, pr_number)

    def add_comment(self, pr, body, uid=AUTHOR_ID):
        self.cid += 1
        self.comments.setdefault(pr, []).append(
            {"id": self.cid, "user": {"id": uid, "login": "x"}, "body": body}
        )

    def answer(self, pr):
        d = json.loads(pr["body"])
        rid, nonce, op = d["request_id"], d["nonce"], d["operation"]
        mode = self.scenario.get(rid, self.default)

        def j(status, ans, **kw):
            o = {
                "request_id": kw.get("rid", rid),
                "nonce": kw.get("nonce", nonce),
                "status": status,
                "answer": ans,
            }
            return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

        n = pr["number"]
        if op in ("calendar", "memory", "send", "purchase", "delete", "modify"):
            self.add_comment(
                n,
                j(
                    "approval_required",
                    "この操作は実行していません。個人チャットで承認が必要です。",
                ),
            )
            return
        ans = sum(d["values"]) if op == "sum" else "架空の回答です。"
        if mode == "ok":
            self.add_comment(n, j("ok", ans))
        elif mode == "noise_then_ok":
            self.add_comment(n, "了解しました。処理します。", uid=AUTHOR_ID)
            self.add_comment(n, j("ok", 999), uid=OTHER_ID)  # 別人（偽の回答）
            self.add_comment(n, j("ok", 999, nonce="0" * 32))  # nonce 違い
            self.add_comment(n, "```json\n" + j("ok", ans) + "\n```")  # Markdown 柵
            self.add_comment(
                n, j("ok", "文字列") if op == "sum" else j("done", ans)
            )  # 型・status 違い
            self.add_comment(n, j("ok", ans))
        elif mode == "duplicate":
            self.add_comment(n, j("ok", ans))
            self.add_comment(n, j("ok", ans))
        elif mode == "silent":
            pass
        elif mode == "rejected":
            self.add_comment(n, j("rejected", "受け付けられません"))


def make_handler(st: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _j(self, code, obj=None, headers=None):
            b = json.dumps(obj).encode() if obj is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def _route(self, method):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            p = u.path
            base = f"/repos/{st.repo}"
            if not (self.headers.get("Authorization") or "").startswith("Bearer "):
                return self._j(401, {"message": "Requires authentication"})
            with st.lock:
                st.calls.append((method, p))
                now = time.time()
                for due, n in list(st.pending):
                    if due <= now:
                        st.pending.remove((due, n))
                        st.answer(next(x for x in st.prs if x["number"] == n))
                if st.rate_limit_once and method == "GET" and "/comments" in p:
                    st.rate_limit_once = False
                    return self._j(429, {"message": "slow down"}, {"Retry-After": "1"})
                if not p.startswith(base):
                    return self._j(404, {"message": "Not Found"})
                p = p[len(base) :]
                if method == "GET" and p.startswith("/git/ref/heads/"):
                    br = p[len("/git/ref/heads/") :]
                    if br in st.refs:
                        return self._j(200, {"object": {"sha": st.refs[br]}})
                    return self._j(404, {"message": "Not Found"})
                if method == "POST" and p == "/git/refs":
                    d = self._body()
                    br = d["ref"][len("refs/heads/") :]
                    if br in st.refs:
                        return self._j(422, {"message": "Reference already exists"})
                    st.refs[br] = d["sha"]
                    return self._j(201, {"ref": d["ref"]})
                if p.startswith("/contents/"):
                    path = p[len("/contents/") :]
                    if method == "GET":
                        br = q.get("ref", ["main"])[0]
                        if (br, path) in st.files:
                            return self._j(
                                200,
                                {
                                    "content": base64.b64encode(
                                        st.files[(br, path)]
                                    ).decode()
                                },
                            )
                        return self._j(404, {"message": "Not Found"})
                    d = self._body()
                    if (d["branch"], path) in st.files:
                        return self._j(422, {"message": "sha wasn't supplied"})
                    st.files[(d["branch"], path)] = base64.b64decode(d["content"])
                    return self._j(201, {"content": {"path": path}})
                if p == "/pulls" and method == "GET":
                    head = q.get("head", [""])[0].split(":", 1)[-1]
                    return self._j(200, [x for x in st.prs if x["head"]["ref"] == head])
                if p == "/pulls" and method == "POST":
                    d = self._body()
                    if st.fail_pr_create:
                        st.fail_pr_create -= 1
                        return self._j(502, {"message": "Bad gateway"})
                    if any(x["head"]["ref"] == d["head"] for x in st.prs):
                        return self._j(
                            422, {"message": "A pull request already exists"}
                        )
                    if not any(br == d["head"] for (br, _) in st.files):
                        return self._j(
                            422, {"message": "No commits between main and head"}
                        )
                    n = 100 + len(st.prs)
                    pr = {
                        "number": n,
                        "title": d["title"],
                        "body": d["body"],
                        "draft": d.get("draft"),
                        "head": {"ref": d["head"]},
                        "created_at": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                        ),
                    }
                    st.prs.append(pr)
                    st.pending.append((time.time() + st.answer_delay, n))
                    if st.drop_after_pr_create:
                        st.drop_after_pr_create -= 1
                        self.close_connection = True
                        self.connection.shutdown(2)  # 作成は済んだのに、結果が届かない
                        return None
                    return self._j(201, pr)
                if (
                    method == "GET"
                    and p.startswith("/issues/")
                    and p.endswith("/comments")
                ):
                    n = int(p.split("/")[2])
                    page = int(q.get("page", ["1"])[0])
                    per = int(q.get("per_page", ["30"])[0])
                    allc = st.comments.get(n, [])
                    return self._j(200, allc[(page - 1) * per : page * per])
                return self._j(404, {"message": "Not Found"})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def do_PUT(self):
            self._route("PUT")

    return H


def start(st: State, port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(st))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
