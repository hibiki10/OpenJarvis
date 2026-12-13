# ruff: noqa: E501
"""朝のブリーフィング（「おはよう」と話しかけたときの返事）。

「おはよう」系のあいさつを受け取ったら、次のデータを集めて、
LLM に渡す指示文（プロンプト）を組み立てる。

- 天気：気象庁の予報データ（キー不要）。地点は設定ファイルで複数指定できる。
- ニュース：RSS（既定は NHK の主要ニュース）の見出し上位 N 件。

文章そのものは、呼び出し側がいつもの LLM の経路（人格設定 SOUL を含む）で作る。
このモジュールは標準ライブラリだけで動き、取得に失敗しても例外を投げずに
「取得できなかった」ことをプロンプトに書く。

設定ファイル：~/.openjarvis/briefing.toml（リポジトリには置かない）
ひな形：personal/briefing/briefing.example.toml
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

import tomllib

logger = logging.getLogger(__name__)

JMA_FORECAST_URL = "https://www.jma.go.jp/bosai/forecast/data/forecast/{office}.json"
DEFAULT_NEWS_FEEDS = ["https://www3.nhk.or.jp/rss/news/cat0.xml"]
FETCH_TIMEOUT = 6.0
CACHE_SECONDS = 600
USER_AGENT = "OpenJarvis-personal-briefing/1.0"

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------


@dataclass
class Place:
    label: str  # 読み上げに使う呼び名（例：「自宅」）
    office: str  # 府県予報区のコード（例：130000）
    area: str  # 一次細分区域のコード（例：130010）
    temp_point: str = ""  # 気温の観測地点コード（例：44132）


@dataclass
class BriefingConfig:
    places: list[Place] = field(default_factory=list)
    news_feeds: list[str] = field(default_factory=lambda: list(DEFAULT_NEWS_FEEDS))
    news_count: int = 3
    timezone: str = "Asia/Tokyo"
    call_name: str = ""  # 呼びかけに使う名前（空なら付けない）


def config_path() -> Path:
    env = os.environ.get("JARVIS_BRIEFING_CONFIG")
    if env:
        return Path(env).expanduser()
    home = os.environ.get("OPENJARVIS_HOME") or str(Path.home() / ".openjarvis")
    return Path(home).expanduser() / "briefing.toml"


def load_config(path: Optional[Path] = None) -> BriefingConfig:
    path = path or config_path()
    cfg = BriefingConfig()
    if not path.exists():
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("briefing.toml を読めませんでした: %s", path)
        return cfg
    cfg.places = [
        Place(
            label=str(p.get("label", "")),
            office=str(p.get("office", "")),
            area=str(p.get("area", "")),
            temp_point=str(p.get("temp_point", "")),
        )
        for p in data.get("places", [])
        if p.get("office") and p.get("area")
    ]
    news = data.get("news", {})
    if news.get("feeds"):
        cfg.news_feeds = [str(u) for u in news["feeds"]]
    cfg.news_count = int(news.get("count", cfg.news_count))
    cfg.timezone = str(data.get("timezone", cfg.timezone))
    cfg.call_name = str(data.get("call_name", ""))
    return cfg


# ---------------------------------------------------------------------------
# あいさつの判定
# ---------------------------------------------------------------------------

_GREETINGS = {"おはよう", "おはよ", "おはようございます", "goodmorning"}
_STRIP_RE = re.compile(r"[\s、。，．,.!！?？ー〜~…・「」『』]+")
_NAME_RE = re.compile(
    r"(ジャービス|ジャーヴィス|じゃーびす|jarvis)(さん)?", re.IGNORECASE
)


def is_morning_greeting(text: str) -> bool:
    """「おはよう」「おはようございます、ジャービス」などの短いあいさつだけを判定する。"""
    if not text or len(text) > 40:
        return False
    t = _NAME_RE.sub("", text)
    t = _STRIP_RE.sub("", t).lower()
    # 長音記号を消しているので「グッドモーニング」は「グッドモニング」になる
    return t in _GREETINGS or t == "グッドモニング"


# ---------------------------------------------------------------------------
# データ取得（短時間のキャッシュ付き）
# ---------------------------------------------------------------------------

_cache: dict[str, tuple[float, bytes]] = {}
_cache_lock = threading.Lock()


def _http_get(url: str) -> bytes:
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(url)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:  # noqa: S310
        body = resp.read()
    with _cache_lock:
        _cache[url] = (now, body)
    return body


def _clean(s: str) -> str:
    return re.sub(r"[\s　]+", " ", s or "").strip()


def parse_jma_forecast(
    data: list[dict[str, Any]], place: Place, today: str
) -> dict[str, Any]:
    """気象庁の予報 JSON から、その地点の今日の天気・降水確率・気温を取り出す。

    today は "YYYY-MM-DD"。取り出せなかった項目は含めない。
    """
    out: dict[str, Any] = {}
    series = data[0]["timeSeries"]

    # 天気（一次細分区域）
    ts = series[0]
    for a in ts["areas"]:
        if a["area"]["code"] == place.area:
            out["area_name"] = a["area"]["name"]
            idx = next(
                (i for i, t in enumerate(ts["timeDefines"]) if t.startswith(today)), 0
            )
            if a.get("weathers"):
                out["weather"] = _clean(a["weathers"][idx])
            if a.get("winds"):
                out["wind"] = _clean(a["winds"][idx])
            break

    # 降水確率（6 時間ごと、今日の分だけ）
    if len(series) > 1:
        ts = series[1]
        for a in ts["areas"]:
            if a["area"]["code"] == place.area and "pops" in a:
                pops = []
                for t, p in zip(ts["timeDefines"], a["pops"]):
                    if t.startswith(today) and p != "":
                        hour = int(t[11:13])
                        pops.append(f"{hour}-{hour + 6}時 {p}%")
                if pops:
                    out["pops"] = pops
                break

    # 気温（地点ごと。00:00 の値が最低、09:00 の値が最高）
    if place.temp_point and len(series) > 2:
        ts = series[2]
        for a in ts["areas"]:
            if a["area"]["code"] == place.temp_point and "temps" in a:
                out["temp_point_name"] = a["area"]["name"]
                lo = hi = None
                for t, v in zip(ts["timeDefines"], a["temps"]):
                    if not t.startswith(today) or v == "":
                        continue
                    if t[11:13] == "09":
                        hi = int(v)
                    elif t[11:13] == "00":
                        lo = int(v)
                if hi is not None:
                    out["temp_max"] = hi
                # 朝の発表では、今日の最低気温の欄に最高気温と同じ値が入ることがある
                if lo is not None and lo != hi:
                    out["temp_min"] = lo
                break
    return out


def fetch_weather(
    place: Place, today: str, get: Optional[Callable[[str], bytes]] = None
) -> dict[str, Any]:
    get = get or _http_get
    try:
        raw = get(JMA_FORECAST_URL.format(office=place.office))
        return parse_jma_forecast(json.loads(raw), place, today)
    except Exception as exc:  # 取得・形式変更のどちらでも続行する
        logger.warning("天気の取得に失敗しました（%s）: %s", place.label, exc)
        return {}


def parse_rss_titles(raw: bytes) -> list[str]:
    root = ET.fromstring(raw)
    titles = [_clean(item.findtext("title") or "") for item in root.iter("item")]
    if not titles:  # Atom
        ns = "{http://www.w3.org/2005/Atom}"
        titles = [
            _clean(e.findtext(f"{ns}title") or "") for e in root.iter(f"{ns}entry")
        ]
    return [t for t in titles if t]


def fetch_news(
    feeds: list[str], count: int, get: Optional[Callable[[str], bytes]] = None
) -> list[str]:
    get = get or _http_get
    titles: list[str] = []
    for url in feeds:
        try:
            for t in parse_rss_titles(get(url)):
                if t not in titles:
                    titles.append(t)
        except Exception as exc:
            logger.warning("ニュースの取得に失敗しました（%s）: %s", url, exc)
        if len(titles) >= count:
            break
    return titles[:count]


# ---------------------------------------------------------------------------
# プロンプトの組み立て
# ---------------------------------------------------------------------------

_WEEKDAYS = "月火水木金土日"


def _weather_line(place: Place, w: dict[str, Any]) -> str:
    if not w.get("weather"):
        return f"- {place.label}：取得できませんでした"
    parts = [f"天気「{w['weather']}」"]
    if "temp_max" in w:
        parts.append(f"最高{w['temp_max']}度")
    if "temp_min" in w:
        parts.append(f"最低{w['temp_min']}度")
    if w.get("pops"):
        parts.append("降水確率 " + "、".join(w["pops"]))
    if w.get("wind"):
        parts.append(f"風「{w['wind']}」")
    return f"- {place.label}：" + "、".join(parts)


def build_prompt(
    cfg: BriefingConfig,
    now: datetime,
    weather: list[tuple[Place, dict[str, Any]]],
    news: list[str],
) -> str:
    date_s = f"{now.month}月{now.day}日（{_WEEKDAYS[now.weekday()]}）"
    time_s = f"{now.hour}時{now.minute}分"
    lines = [
        "利用者が朝のあいさつをしました。JARVIS として、次のデータだけを使って朝のブリーフィングを日本語で返してください。",
        "",
        "## データ",
        f"- 現在：{date_s} {time_s}",
    ]
    if cfg.call_name:
        lines.append(f"- 呼びかけ：{cfg.call_name}")
    lines.append("### 今日の天気（気象庁）")
    if weather:
        lines += [_weather_line(p, w) for p, w in weather]
    else:
        lines.append("- 地点が設定されていません")
    lines.append("### ニュースの見出し")
    if news:
        lines += [f"- {t}" for t in news]
    else:
        lines.append("- 取得できませんでした")
    lines += [
        "",
        "## 返し方",
        "1. あいさつと現在の時刻を一言で。",
        "2. 地点ごとに天気と気温を短く。雨の可能性や冷え込みがあれば、傘や上着を一言で勧める。",
        "3. ニュースは見出しごとに一文で紹介する。見出しにない詳細や意見は付け足さない。",
        "4. 最後に、映画の AI 執事のような落ち着いた短い一言で締める。実在の映画の台詞は引用しない。",
        "- データにないこと（予定・健康状態など）は言わない。取得できなかった項目は「取得できませんでした」と短く伝える。",
        "- 声で読み上げるので、記号・絵文字・見出し・箇条書きは使わず、全体で 300 字程度にする。",
    ]
    return "\n".join(lines)


def build_prompt_if_greeting(
    text: str, cfg: Optional[BriefingConfig] = None
) -> Optional[str]:
    """あいさつならブリーフィング用のプロンプトを返し、そうでなければ None を返す。"""
    if not is_morning_greeting(text):
        return None
    cfg = cfg or load_config()
    now = datetime.now(ZoneInfo(cfg.timezone))
    today = now.strftime("%Y-%m-%d")
    with ThreadPoolExecutor(max_workers=4) as pool:
        wf = [(p, pool.submit(fetch_weather, p, today)) for p in cfg.places]
        nf = pool.submit(fetch_news, cfg.news_feeds, cfg.news_count)
        weather = [(p, f.result()) for p, f in wf]
        news = nf.result()
    return build_prompt(cfg, now, weather, news)
