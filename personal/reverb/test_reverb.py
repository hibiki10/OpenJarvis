# ruff: noqa: E501
"""リバーブ連携（v2）のテスト。仮の GitHub だけを使い、本物には送らない。

実行: python3 -m unittest personal/reverb/test_reverb.py -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fake_github as fg  # noqa: E402

spec = importlib.util.spec_from_file_location("reverb", HERE / "reverb.py")
rv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rv)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = fg.State()
        self.srv = fg.start(self.st)
        self.env = {
            "BRIDGE_API": f"http://127.0.0.1:{self.srv.server_address[1]}",
            "BRIDGE_REPO": self.st.repo,
            "BRIDGE_ANSWER_AUTHOR_ID": str(fg.AUTHOR_ID),
            "BRIDGE_GITHUB_TOKEN": "test-token",
            "BRIDGE_SEND_MODE": "on",
            "BRIDGE_DB": os.path.join(self.tmp.name, "q.db"),
            "BRIDGE_MIN_INTERVAL": "1",
            "BRIDGE_POLL": "0.05,0.1",
            "BRIDGE_BACKOFF": "0.2,0.3",
        }
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.c = rv.connect()
        self.hold, self.tout = rv.HOLD_AFTER, rv.TIMEOUT_AFTER

    def tearDown(self):
        rv.HOLD_AFTER, rv.TIMEOUT_AFTER = self.hold, self.tout
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.srv.shutdown()
        self.c.close()
        self.tmp.cleanup()

    def run_until(self, cond, limit=20.0, watch=None):
        end = time.time() + limit
        while time.time() < end:
            d = rv.tick(self.c)
            if watch:
                watch()
            if cond():
                return True
            time.sleep(min(d, 0.05))
        self.fail(
            "時間内に条件を満たしませんでした: "
            + json.dumps(rv.snapshot(self.c), ensure_ascii=False, default=str)[:800]
        )

    def row(self, rid):
        return self.c.execute(
            "SELECT * FROM requests WHERE request_id=?", (rid,)
        ).fetchone()

    def states(self):
        return [
            r["state"] for r in self.c.execute("SELECT state FROM requests ORDER BY id")
        ]


class TestRoundTrip(Base):
    def test_draft_pr_matches_spec_and_answer_is_taken(self):
        r = rv.enqueue(self.c, "consult", question="架空の勉強会を30分で進める案を3つ")
        rid = r["request_id"]
        self.run_until(lambda: self.row(rid)["state"] == "ok")
        self.assertEqual(len(self.st.prs), 1)
        pr = self.st.prs[0]
        row = self.row(rid)
        self.assertEqual(pr["title"], "JARVIS-REVERB-v2 " + rid)
        self.assertEqual(pr["head"]["ref"], "bridge-requests/" + rid)
        self.assertTrue(pr["draft"])
        self.assertEqual(
            self.st.files[("bridge-requests/" + rid, f"requests/{rid}.txt")],
            b"JARVIS v2 request marker\n",
        )
        self.assertEqual(
            list(json.loads(pr["body"])),
            ["protocol", "request_id", "nonce", "operation", "question"],
        )
        self.assertEqual(
            pr["body"],
            json.dumps(
                json.loads(pr["body"]), ensure_ascii=False, separators=(",", ":")
            ),
        )
        self.assertRegex(row["nonce"], r"^[0-9a-f]{32}$")
        self.assertRegex(rid, r"^[a-z0-9][a-z0-9-]{6,62}[a-z0-9]$")
        self.assertEqual(row["answer"], "架空の回答です。")
        self.assertEqual(row["pr_number"], pr["number"])

    def test_sum_returns_integer(self):
        rid = rv.enqueue(self.c, "sum", values=[4, 12, 23])["request_id"]
        self.run_until(lambda: self.row(rid)["state"] == "ok")
        self.assertEqual(rv.row_out(self.row(rid))["answer"], 39)
        self.assertNotIn("question", json.loads(self.st.prs[0]["body"]))


class TestQueue(Base):
    def test_sequential_oldest_first_one_open_and_interval(self):
        os.environ["BRIDGE_MIN_INTERVAL"] = "1.0"
        ids = [
            rv.enqueue(self.c, op, question=q, values=v)["request_id"]
            for op, q, v in [
                ("sum", None, [1, 2]),
                ("consult", "架空の相談A", None),
                ("delete", "架空のメモを削除", None),
            ]
        ]
        maxopen = [0]

        def watch():
            n = self.c.execute(
                "SELECT COUNT(*) FROM requests WHERE state IN ('sending','uncertain','open')"
            ).fetchone()[0]
            maxopen[0] = max(maxopen[0], n)

        self.run_until(
            lambda: all(self.row(i)["state"] in rv.TERMINAL for i in ids), watch=watch
        )
        self.assertEqual(maxopen[0], 1)
        self.assertEqual(
            [json.loads(p["body"])["request_id"] for p in self.st.prs], ids
        )  # 古い順
        sent = [self.row(i)["sent_at"] for i in ids]
        self.assertTrue(all(b - a >= 0.99 for a, b in zip(sent, sent[1:])), sent)
        self.assertEqual(
            [self.row(i)["state"] for i in ids], ["ok", "ok", "approval_required"]
        )

    def test_concurrent_enqueue_loses_nothing(self):
        out, errs = [], []

        def worker(i):
            try:
                c = rv.connect()
                out.append(
                    rv.enqueue(c, "consult", question=f"架空の相談{i}")["request_id"]
                )
                c.close()
            except Exception as e:  # pragma: no cover
                errs.append(e)

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        self.assertEqual(len(set(out)), 20)
        self.assertEqual(
            self.c.execute("SELECT COUNT(*) FROM requests").fetchone()[0], 20
        )

    def test_double_submit_same_client_key(self):
        a = rv.enqueue(
            self.c, "consult", question="架空の相談", client_key="k-12345678"
        )
        b = rv.enqueue(
            self.c, "consult", question="架空の相談", client_key="k-12345678"
        )
        self.assertEqual(a["request_id"], b["request_id"])
        self.assertEqual(
            self.c.execute("SELECT COUNT(*) FROM requests").fetchone()[0], 1
        )

    def test_mode_off_sends_nothing_and_accept_sends_only_test_requests(self):
        os.environ["BRIDGE_SEND_MODE"] = "off"
        ui = rv.enqueue(self.c, "consult", question="架空の相談", source="ui")[
            "request_id"
        ]
        for _ in range(5):
            rv.tick(self.c)
        self.assertEqual(self.st.prs, [])
        os.environ["BRIDGE_SEND_MODE"] = "accept"
        acc = rv.enqueue(self.c, "sum", values=[1, 1], source="accept")["request_id"]
        self.run_until(lambda: self.row(acc)["state"] == "ok")
        time.sleep(1.1)
        for _ in range(10):
            rv.tick(self.c)
        self.assertEqual(self.row(ui)["state"], "queued")
        self.assertEqual(len(self.st.prs), 1)


class TestAnswers(Base):
    def test_forged_and_malformed_comments_are_ignored(self):
        rid = rv.enqueue(self.c, "sum", values=[2, 3])["request_id"]
        self.st.scenario[rid] = "noise_then_ok"
        self.run_until(lambda: self.row(rid)["state"] == "ok")
        self.assertEqual(self.row(rid)["answer"], "5")
        self.assertGreaterEqual(self.row(rid)["ignored"], 4)

    def test_duplicate_answers_stop_sending(self):
        a = rv.enqueue(self.c, "consult", question="架空の相談A")["request_id"]
        b = rv.enqueue(self.c, "consult", question="架空の相談B")["request_id"]
        self.st.scenario[a] = "duplicate"
        self.run_until(lambda: self.row(a)["state"] == "anomaly")
        self.assertTrue(rv.meta_get(self.c, "halted"))
        time.sleep(1.1)
        for _ in range(10):
            rv.tick(self.c)
        self.assertEqual(self.row(b)["state"], "queued")
        self.assertEqual(len(self.st.prs), 1)

    def test_hold_then_timeout_stops_and_needs_manual_release(self):
        rv.HOLD_AFTER, rv.TIMEOUT_AFTER = 0.3, 1.0
        a = rv.enqueue(self.c, "consult", question="架空の相談A")["request_id"]
        b = rv.enqueue(self.c, "consult", question="架空の相談B")["request_id"]
        self.st.scenario[a] = "silent"
        self.run_until(lambda: rv.row_out(self.row(a))["held"])
        self.assertEqual(len(self.st.prs), 1)  # 保留中も再送しない
        self.run_until(lambda: self.row(a)["state"] == "timeout")
        self.assertTrue(rv.meta_get(self.c, "halted"))
        for _ in range(5):
            rv.tick(self.c)
        self.assertEqual(self.row(b)["state"], "queued")
        rv.main(["x", "release", a])
        rv.main(["x", "resume"])
        self.run_until(lambda: self.row(b)["state"] == "ok")
        self.assertEqual(len(self.st.prs), 2)

    def test_rejected_is_terminal(self):
        a = rv.enqueue(
            self.c, "research", question="架空の題材について公開情報を調べて"
        )["request_id"]
        self.st.scenario[a] = "rejected"
        self.run_until(lambda: self.row(a)["state"] == "rejected")


class TestUncertain(Base):
    def test_connection_drop_after_create_reuses_same_pr(self):
        self.st.drop_after_pr_create = 1
        a = rv.enqueue(self.c, "consult", question="架空の相談")["request_id"]
        seen = []
        self.run_until(
            lambda: self.row(a)["state"] == "ok",
            watch=lambda: seen.append(self.row(a)["state"]),
        )
        self.assertIn("uncertain", seen)
        self.assertEqual(len(self.st.prs), 1)

    def test_server_error_then_retry_creates_exactly_one(self):
        self.st.fail_pr_create = 1
        a = rv.enqueue(self.c, "consult", question="架空の相談")["request_id"]
        self.run_until(lambda: self.row(a)["state"] == "ok")
        self.assertEqual(len(self.st.prs), 1)

    def test_restart_recovers_sending_and_open(self):
        a = rv.enqueue(self.c, "consult", question="架空の相談A")["request_id"]
        b = rv.enqueue(self.c, "consult", question="架空の相談B")["request_id"]
        # A を送信の途中（ブランチだけ作った状態）で止まったことにする
        self.st.refs["bridge-requests/" + a] = "a" * 40
        self.c.execute("UPDATE requests SET state='sending' WHERE request_id=?", (a,))
        self.c.close()
        self.c = rv.connect()  # 再起動
        rv.recover(self.c)
        self.assertEqual(self.row(a)["state"], "uncertain")
        self.run_until(lambda: self.row(b)["state"] == "ok")
        self.assertEqual(self.row(a)["state"], "ok")
        self.assertEqual(len(self.st.prs), 2)

    def test_rate_limit_is_respected(self):
        self.st.rate_limit_once = True
        a = rv.enqueue(self.c, "consult", question="架空の相談")["request_id"]
        self.run_until(lambda: self.row(a)["state"] == "ok")

    def test_existing_pr_with_different_body_is_not_adopted(self):
        a = rv.enqueue(self.c, "consult", question="架空の相談")["request_id"]
        self.st.prs.append(
            {
                "number": 5,
                "title": "JARVIS-REVERB-v2 " + a,
                "body": "{}",
                "head": {"ref": "bridge-requests/" + a},
                "created_at": "2026-01-01T00:00:00Z",
            }
        )
        for _ in range(5):
            rv.tick(self.c)
        self.assertTrue(rv.meta_get(self.c, "halted"))
        self.assertEqual(len(self.st.prs), 1)


class TestValidation(unittest.TestCase):
    def test_rejects_private_or_unsafe_text(self):
        for q in [
            "https://example.com を見て",
            "連絡は a.b@example.com",
            "電話 090-1234-5678",
            "〒123-4567",
            "4111 1111 1111 1111",
            "github_pat_abcdef",
            "password: x",
            "```rm -rf```",
            "",
            "あ" * 1001,
        ]:
            with self.assertRaises(rv.Invalid, msg=q):
                rv.check_question(q)
        self.assertEqual(
            rv.check_question("  架空の勉強会の進め方  "), "架空の勉強会の進め方"
        )

    def test_values(self):
        for v in [[], [1] * 33, [1.5], [True], [1_000_001], "1,2"]:
            with self.assertRaises(rv.Invalid):
                rv.check_values(v)

    def test_body_limit_and_unknown_op(self):
        with self.assertRaises(rv.Invalid):
            rv.build_body("x" * 8, "0" * 32, "consult", "あ" * 1790, None)
        c = None
        with tempfile.TemporaryDirectory() as d:
            os.environ["BRIDGE_DB"] = os.path.join(d, "q.db")
            c = rv.connect()
            with self.assertRaises(rv.Invalid):
                rv.enqueue(c, "shell", question="x")
            c.close()

    def test_real_github_interval_floor(self):
        old = os.environ.pop("BRIDGE_API", None), os.environ.get("BRIDGE_MIN_INTERVAL")
        os.environ["BRIDGE_MIN_INTERVAL"] = "5"
        try:
            self.assertGreaterEqual(rv.min_interval(), 31 * 60)
            self.assertEqual(rv.poll_range(False), (10.0, 60.0))
        finally:
            if old[0]:
                os.environ["BRIDGE_API"] = old[0]
            os.environ.pop("BRIDGE_MIN_INTERVAL", None)


class TestHttpApi(Base):
    def setUp(self):
        super().setUp()
        self.api = ThreadingHTTPServer(("127.0.0.1", 0), rv.Handler)
        self.api.db, self.api.lock = rv.connect(), threading.Lock()
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.api.server_address[1]}/reverb"

    def tearDown(self):
        self.api.shutdown()
        super().tearDown()

    def post(self, obj):
        req = urllib.request.Request(
            self.base + "/api/requests",
            json.dumps(obj).encode(),
            {"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_page_list_and_post(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"REVERB LINK", r.read())
        s, j = self.post(
            {
                "operation": "consult",
                "question": "架空の相談",
                "client_key": "abcd-1234",
            }
        )
        self.assertEqual(s, 200)
        s2, j2 = self.post(
            {
                "operation": "consult",
                "question": "架空の相談",
                "client_key": "abcd-1234",
            }
        )
        self.assertEqual(j["request_id"], j2["request_id"])
        self.assertEqual(
            self.post({"operation": "delete", "question": "x"})[0], 400
        )  # 画面からは承認系を送らない
        self.assertEqual(
            self.post({"operation": "consult", "question": "https://x.example"})[0], 400
        )
        with urllib.request.urlopen(self.base + "/api/requests") as r:
            d = json.load(r)
        self.assertEqual(d["mode"], "on")
        self.assertEqual(len(d["requests"]), 1)
        self.assertNotIn("nonce", d["requests"][0])

    def test_chat_source_and_eta(self):
        """メイン会話からの依頼（source=chat）と、キュー待ちの送信見込み時刻"""
        s, j = self.post(
            {
                "operation": "research",
                "question": "架空の調査A",
                "source": "chat",
                "client_key": "chat-0001",
            }
        )
        self.assertEqual((s, j["source"]), (200, "chat"))
        s, j = self.post(
            {"operation": "consult", "question": "架空の相談B", "source": "evil"}
        )
        self.assertEqual(j["source"], "ui")  # 想定外の source は ui 扱い
        rv.meta_set(self.c, "last_pr_at", str(rv.now()))  # 直前に送った扱い
        with urllib.request.urlopen(self.base + "/api/requests") as r:
            d = json.load(r)
        q = sorted(
            (r for r in d["requests"] if r["state"] == "queued"),
            key=lambda r: r["position"],
        )
        self.assertEqual([r["position"] for r in q], [1, 2])
        self.assertAlmostEqual(q[0]["eta"], d["next_send_at"], delta=1)
        self.assertAlmostEqual(q[1]["eta"] - q[0]["eta"], d["min_interval"], delta=0.01)
        self.assertFalse(q[0]["after_answer"])
        self.assertTrue(q[1]["after_answer"])
        self.assertEqual(d["unresolved"], 0)


if __name__ == "__main__":
    unittest.main()
