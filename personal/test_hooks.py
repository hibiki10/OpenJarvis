"""差し込み口（personal/hooks）と、本体が記憶に元の発話を使うことのテスト。

実行：uv run python -m pytest personal/test_hooks.py -q
"""

from __future__ import annotations

import asyncio

import pytest
from personal import hooks


@pytest.fixture
def stub(monkeypatch):
    import personal.briefing.morning as morning
    import personal.lifesec.context as ctx

    monkeypatch.setattr(
        morning,
        "build_prompt_if_greeting",
        lambda t: "BRIEFING" if t == "おはよう" else None,
    )
    monkeypatch.setattr(
        ctx, "augment", lambda t: f"予定の情報つきの指示：{t}" if "予定" in t else None
    )


def test_rewrite_order(stub):
    assert hooks.rewrite_user_message("おはよう") == "BRIEFING"
    assert (
        hooks.rewrite_user_message("明日の予定は？")
        == "予定の情報つきの指示：明日の予定は？"
    )
    assert hooks.rewrite_user_message("こんにちは") is None
    assert hooks.rewrite_user_message("") is None


def test_rewrite_survives_errors(monkeypatch):
    import personal.briefing.morning as morning
    import personal.lifesec.context as ctx

    def boom(_):
        raise RuntimeError("x")

    monkeypatch.setattr(morning, "build_prompt_if_greeting", boom)
    monkeypatch.setattr(ctx, "augment", boom)
    assert hooks.rewrite_user_message("明日の予定は？") is None


class FakeMemory:
    def __init__(self):
        self.got = []

    def submit(self, user_text, assistant_text):
        self.got.append((user_text, assistant_text))


def test_server_rewrites_but_remembers_original(stub):
    from openjarvis.server import routes
    from openjarvis.server.models import ChatCompletionRequest

    req = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "明日の予定は？"}]
    )
    asyncio.run(routes._apply_morning_briefing(req))
    sent = req.messages[-1].content
    assert sent == "予定の情報つきの指示：明日の予定は？"  # Gemini には情報つきの指示
    assert routes._original_user_text(sent) == "明日の予定は？"
    mem = FakeMemory()
    routes._record_completed_exchange(mem, sent, "明日は面接です")
    assert mem.got == [("明日の予定は？", "明日は面接です")]  # 記憶には元の発話だけ

    plain = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "こんにちは"}]
    )
    asyncio.run(routes._apply_morning_briefing(plain))
    assert plain.messages[-1].content == "こんにちは"
    routes._record_completed_exchange(mem, "こんにちは", "やあ")
    assert mem.got[-1] == ("こんにちは", "やあ")


def test_rewrite_map_is_bounded(stub):
    from openjarvis.server import routes
    from openjarvis.server.models import ChatCompletionRequest

    for i in range(routes._REWRITTEN_MAX + 10):
        req = ChatCompletionRequest(
            model="m", messages=[{"role": "user", "content": f"予定{i}"}]
        )
        asyncio.run(routes._apply_morning_briefing(req))
    assert len(routes._REWRITTEN) == routes._REWRITTEN_MAX
