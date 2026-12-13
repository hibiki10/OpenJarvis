# ruff: noqa: E501
"""朝のブリーフィングのテスト（ネットワークを使わない）。

実行: python3 -m pytest personal/briefing/test_morning.py
"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from personal.briefing import morning as m

TODAY = "2026-12-14"

# 気象庁の予報 JSON と同じ形（必要な部分だけ）。朝 5 時発表を想定。
JMA_SAMPLE = [
    {
        "publishingOffice": "気象庁",
        "timeSeries": [
            {
                "timeDefines": [f"{TODAY}T05:00:00+09:00", "2026-12-15T00:00:00+09:00"],
                "areas": [
                    {
                        "area": {"name": "東京地方", "code": "130010"},
                        "weathers": ["晴れ　夕方　から　くもり", "くもり"],
                        "winds": ["北の風", "北の風　やや強く"],
                    },
                    {
                        "area": {"name": "伊豆諸島北部", "code": "130020"},
                        "weathers": ["雨", "雨"],
                    },
                ],
            },
            {
                "timeDefines": [
                    f"{TODAY}T06:00:00+09:00",
                    f"{TODAY}T12:00:00+09:00",
                    f"{TODAY}T18:00:00+09:00",
                    "2026-12-15T00:00:00+09:00",
                ],
                "areas": [
                    {
                        "area": {"name": "東京地方", "code": "130010"},
                        "pops": ["0", "10", "30", "40"],
                    }
                ],
            },
            {
                "timeDefines": [f"{TODAY}T09:00:00+09:00", f"{TODAY}T00:00:00+09:00"],
                "areas": [
                    {"area": {"name": "東京", "code": "44132"}, "temps": ["11", "11"]}
                ],
            },
        ],
    }
]

RSS_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>主要ニュース</title>
<item><title>見出しA</title></item><item><title>見出しB</title></item>
<item><title> 見出しC </title></item><item><title>見出しD</title></item>
</channel></rss>""".encode()

PLACE = m.Place(label="地点1", office="130000", area="130010", temp_point="44132")


@pytest.mark.parametrize(
    "text",
    [
        "おはよう",
        "おはよう！",
        "おはようございます。",
        "おはよう、ジャービス",
        "ジャーヴィス おはよう",
        "Good morning, Jarvis",
    ],
)
def test_greeting_detected(text):
    assert m.is_morning_greeting(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "おはようって英語で何？",
        "今日の天気は？",
        "こんばんは",
        "おはようございます。昨日の会議の議事録をまとめて",
    ],
)
def test_not_greeting(text):
    assert not m.is_morning_greeting(text)


def test_parse_jma_forecast():
    w = m.parse_jma_forecast(JMA_SAMPLE, PLACE, TODAY)
    assert w["weather"] == "晴れ 夕方 から くもり"
    assert w["wind"] == "北の風"
    assert w["pops"] == ["6-12時 0%", "12-18時 10%", "18-24時 30%"]
    assert w["temp_max"] == 11
    assert "temp_min" not in w  # 朝の発表で最高と同じ値は最低として扱わない


def test_parse_jma_unknown_area_returns_empty():
    other = m.Place(label="x", office="130000", area="999999", temp_point="00000")
    assert m.parse_jma_forecast(JMA_SAMPLE, other, TODAY) == {}


def test_fetch_weather_handles_errors():
    def boom(url):
        raise OSError("network down")

    assert m.fetch_weather(PLACE, TODAY, get=boom) == {}
    assert m.fetch_weather(PLACE, TODAY, get=lambda u: b"not json") == {}


def test_fetch_news_limits_count():
    assert m.fetch_news(["u"], 3, get=lambda u: RSS_SAMPLE) == [
        "見出しA",
        "見出しB",
        "見出しC",
    ]


def test_build_prompt_contains_data_and_rules():
    cfg = m.BriefingConfig(places=[PLACE], call_name="ご主人")
    now = datetime(2026, 12, 14, 7, 5, tzinfo=ZoneInfo("Asia/Tokyo"))
    w = m.parse_jma_forecast(JMA_SAMPLE, PLACE, TODAY)
    failed = m.Place(label="地点2", office="270000", area="270000")
    p = m.build_prompt(cfg, now, [(PLACE, w), (failed, {})], ["見出しA"])
    assert "12月14日（月） 7時5分" in p
    assert "地点1：天気「晴れ 夕方 から くもり」、最高11度" in p
    assert "地点2：取得できませんでした" in p
    assert "- 見出しA" in p
    assert "呼びかけ：ご主人" in p
    assert "台詞は引用しない" in p


def test_build_prompt_if_greeting_end_to_end(monkeypatch, tmp_path):
    conf = tmp_path / "briefing.toml"
    conf.write_text(
        '[[places]]\nlabel="地点1"\noffice="130000"\narea="130010"\ntemp_point="44132"\n'
        '[news]\nfeeds=["https://example.invalid/rss"]\ncount=2\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("JARVIS_BRIEFING_CONFIG", str(conf))

    def fake_get(url):
        return json.dumps(JMA_SAMPLE).encode() if "jma" in url else RSS_SAMPLE

    monkeypatch.setattr(m, "_http_get", fake_get)

    class FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 14, 7, 0, tzinfo=tz)

    monkeypatch.setattr(m, "datetime", FixedDT)

    assert m.build_prompt_if_greeting("こんにちは") is None
    p = m.build_prompt_if_greeting("おはよう")
    assert p is not None
    assert "最高11度" in p and "- 見出しB" in p and "見出しC" not in p


def test_missing_config_still_works(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_BRIEFING_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(m, "_http_get", lambda u: RSS_SAMPLE)
    p = m.build_prompt_if_greeting("おはよう")
    assert "地点が設定されていません" in p
