"""本体から呼ばれる、フォーク独自の差し込み口（利用者の発話を回答用の指示に差し替える）。

順番：
1. 「おはよう」なら朝のブリーフィング（personal/briefing）
2. 予定・予算・目標などの質問なら、生活秘書の情報を付ける
   （personal/lifesec、設定でオンの項目だけ）
どちらでもなければ None を返し、本体は元の発話のまま処理する。
本体は、記憶（事実の抽出・検索）には差し替える前の元の発話を使う。
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def rewrite_user_message(text: str) -> Optional[str]:
    if not text:
        return None
    try:
        from personal.briefing.morning import build_prompt_if_greeting

        prompt = build_prompt_if_greeting(text)
        if prompt is not None:
            return prompt
    except Exception:  # noqa: BLE001
        logger.exception("朝のブリーフィングの準備に失敗")
    try:
        from personal.lifesec.context import augment

        return augment(text)
    except Exception:  # noqa: BLE001
        logger.exception("生活秘書の情報の準備に失敗")
        return None


def filter_memory_facts(facts: list) -> list:
    """回答に使う記憶（覚えた事実）に、管理画面での非表示・修正を反映する。

    元の記憶ファイルは変えない。失敗したときは元のまま返す。
    """
    try:
        from personal.lifesec.registry import filter_facts

        return filter_facts(facts)
    except Exception:  # noqa: BLE001
        logger.exception("記憶の非表示・修正の反映に失敗")
        return facts
