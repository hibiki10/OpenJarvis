# ruff: noqa: E501
"""使い方：python -m personal.lifesec <コマンド>

status                 設定と、外部 AI に送る項目のオン・オフを表示
knowledge [--write]    承認済みの共通知識から要約を作る（--write で ~/.openjarvis/lifesec/knowledge.md に保存）
scopes                 VM のアクセススコープが読み取り専用か確認
calendar               予定を表示（VM の中だけで表示。外部 AI には送らない）
budget                 予算の集計値を表示（同上）
inspect                スプレッドシートのシート名と先頭の数行を表示（範囲を決めるため）
registry               記憶の一覧・重複・矛盾の候補を表示
hide <ID> / unhide <ID> / correct <ID> <修正後の文>
                       記憶の非表示・修正を追記で記録（元のデータは変えない）
preview <質問>         その質問で Gemini に何が送られるかを、送らずに表示
formulas [範囲...]     家計ファイルの数式を表示（集計期間の仕組みを調べる。値は表示しない）
sync                   共通知識を取得して要約を作り直し、取得状況を記録
tokens                 GitHub トークンの期限を確認
serve                  記憶の管理画面（127.0.0.1:8003/memory/）を動かす
"""

from __future__ import annotations

import sys

from . import context, registry
from .config import config_path, load_config


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    cfg = load_config()
    if cmd == "status":
        print(
            f"設定ファイル：{config_path()}（{'あり' if config_path().exists() else 'なし'}）"
        )
        print(
            f"共通知識：{cfg.knowledge.dir or '未設定'}（{len(cfg.knowledge.files)} ファイル）"
        )
        print(
            f"カレンダー：{len(cfg.calendar.calendar_ids)} 件  予算の範囲：{len(cfg.budget.ranges)} 件"
        )
        s = cfg.send
        onoff = lambda b: "オン" if b else "オフ"  # noqa: E731
        print(
            f"Gemini に送る項目：共通知識 {onoff(s.knowledge)} / 予定 {onoff(s.calendar)} / 予算 {onoff(s.budget)} / 学習回数・タスク件数 {onoff(s.status)}"
        )
        from . import sync as sy

        st = sy.read_status()
        print(
            f"共通知識の取得：最終成功 {st.get('last_success') or 'なし'}  失敗 {st.get('failures', 0)} 回連続"
            + (f"（{st['error']}）" if st.get("error") else "")
        )
        return 0
    if cmd == "formulas":
        from .google import GoogleReader, TokenSource

        r = GoogleReader(TokenSource())
        for rng in args or ["月間予算!A1:D20", "ホーム!A1:D20"]:
            print(f"■ {rng}")
            for cell, f in r.formulas(cfg.budget.spreadsheet_id, rng):
                print(f"  {cell}: {f}")
        return 0
    if cmd == "sync":
        from . import sync as sy

        st = sy.sync(cfg)
        if st.get("error"):
            print(
                f"失敗：{st['error']}（{st.get('failures')} 回連続。前回の要約はそのまま使います）"
            )
            return 1
        print(f"取得しました：{st.get('commit', '')}")
        return 0
    if cmd == "tokens":
        from . import sync as sy

        for t in sy.check_tokens(force=True):
            print(sy.describe_token(t))
        return 0
    if cmd == "serve":
        from .server import serve

        serve()
        return 0
    if cmd == "knowledge":
        if "--write" in args:
            path, n, dropped = context.write_digest()
            print(
                f"{path} に保存しました（{n} 部分、秘密情報らしい行を {dropped} 行除外）"
            )
        else:
            from .knowledge import build_digest

            text, _, dropped = build_digest(cfg.knowledge)
            print(text)
            print(f"\n（秘密情報らしい行を {dropped} 行除外）")
        return 0
    if cmd in ("scopes", "calendar", "budget", "inspect"):
        from .google import GoogleReader, TokenSource, format_events

        r = GoogleReader()
        if cmd == "scopes":
            got = TokenSource().check_scopes()
            print(
                "OK（書き込みの権限なし）:",
                " ".join(sorted(s.rsplit("/", 1)[-1] for s in got)),
            )
        elif cmd == "calendar":
            items = r.upcoming(
                cfg.calendar.calendar_ids,
                cfg.timezone,
                cfg.calendar.days,
                cfg.calendar.max_events,
            )
            print("\n".join(format_events(items, cfg.timezone)) or "予定はありません")
        elif cmd == "budget":
            labels = list(cfg.budget.ranges)
            vals = r.values(
                cfg.budget.spreadsheet_id, [cfg.budget.ranges[k] for k in labels]
            )
            for k, v in zip(labels, vals):
                print(f"{k}：{v}")
        else:
            for s in r.inspect(cfg.budget.spreadsheet_id):
                print(f"■ {s['title']}")
                for i, row in enumerate(s["rows"], 1):
                    print(f"  {i}: {row}")
        return 0
    if cmd == "registry":
        print(registry.report(registry.load_all()))
        return 0
    if cmd in ("hide", "unhide", "correct"):
        if not args or (cmd == "correct" and len(args) < 2):
            print("ID（と修正後の文）を指定してください")
            return 2
        ids = {e.id for e in registry.load_all()}
        if args[0] not in ids:
            print(f"ID {args[0]} は見つかりません（registry で確認してください）")
            return 2
        registry.record_override(args[0], cmd, " ".join(args[1:]))
        print(
            f"記録しました（{registry.overrides_path()}、元のデータは変更していません）"
        )
        return 0
    if cmd == "preview":
        print(context.preview(" ".join(args)))
        return 0
    print(f"不明なコマンド：{cmd}\n{__doc__}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
