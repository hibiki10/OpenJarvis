# ruff: noqa: E501
"""生活秘書機能（personal/lifesec）の設定。

設定ファイル：~/.openjarvis/lifesec.toml（リポジトリには置かない）
ひな形：personal/lifesec/lifesec.example.toml

外部 AI（Gemini）へ送る項目は、すべて既定でオフ。利用者の承認後に設定で個別にオンにする。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import tomllib


def jarvis_home() -> Path:
    return Path(
        os.environ.get("OPENJARVIS_HOME") or Path.home() / ".openjarvis"
    ).expanduser()


@dataclass
class KnowledgeConfig:
    dir: str = ""  # 共通知識リポジトリの読み取り専用クローンの場所（VM 上）
    branch: str = "main"  # 承認済みとして扱うブランチ
    files: list[str] = field(default_factory=list)  # 取り込むファイル（許可リスト）
    sections: list[str] = field(
        default_factory=list
    )  # 見出しに含まれる語（空なら全体）
    max_chars: int = 2500
    # owner/name（クローンがないときの取得元）
    repo: str = ""


@dataclass
class CalendarConfig:
    calendar_ids: list[str] = field(default_factory=list)
    days: int = 7  # 何日先まで取得するか
    max_events: int = 20


@dataclass
class BudgetConfig:
    spreadsheet_id: str = ""
    # 表示名 → 範囲（例：{"予算" = "集計!B2"}）。シートの構成は inspect で確認して決める
    ranges: dict[str, str] = field(default_factory=dict)
    # 集計対象月のセル（例："予算!B2"）。今月と違えば回答で注意する
    month_cell: str = ""


@dataclass
class StatusConfig:
    """学習回数・タスク件数など（家計ファイルの「ホーム」の集計値）。"""

    spreadsheet_id: str = ""  # 空なら budget.spreadsheet_id と同じ
    ranges: dict[str, str] = field(default_factory=dict)


@dataclass
class SendConfig:
    """外部 AI へ送る項目。既定はすべてオフ（承認後に個別にオンにする）。"""

    knowledge: bool = False
    calendar: bool = False
    budget: bool = False
    status: bool = False  # 学習回数・タスク件数（別途承認が必要）


@dataclass
class LifesecConfig:
    timezone: str = "Asia/Tokyo"
    knowledge: KnowledgeConfig = field(default_factory=KnowledgeConfig)
    calendar: CalendarConfig = field(default_factory=CalendarConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    status: StatusConfig = field(default_factory=StatusConfig)
    send: SendConfig = field(default_factory=SendConfig)


def config_path() -> Path:
    env = os.environ.get("JARVIS_LIFESEC_CONFIG")
    return Path(env).expanduser() if env else jarvis_home() / "lifesec.toml"


def _pick(cls, data: dict):
    names = set(cls.__dataclass_fields__)
    return cls(**{k: v for k, v in (data or {}).items() if k in names})


def load_config(path: Optional[Path] = None) -> LifesecConfig:
    path = path or config_path()
    if not path.exists():
        return LifesecConfig()
    with open(path, "rb") as f:
        d = tomllib.load(f)
    return LifesecConfig(
        timezone=d.get("timezone", "Asia/Tokyo"),
        knowledge=_pick(KnowledgeConfig, d.get("knowledge", {})),
        calendar=_pick(CalendarConfig, d.get("calendar", {})),
        budget=_pick(BudgetConfig, d.get("budget", {})),
        status=_pick(StatusConfig, d.get("status", {})),
        send=_pick(SendConfig, d.get("send", {})),
    )
