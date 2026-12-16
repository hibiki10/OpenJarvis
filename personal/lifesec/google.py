# ruff: noqa: E501
"""Google カレンダーとスプレッドシートを「読み取り専用」で読む。

認証は VM に付けたサービスアカウントのトークン（メタデータサーバー）を使う。
- 鍵ファイルを置かない。トークンは約 1 時間で自動的に切れる。
- VM のアクセススコープを calendar.readonly・spreadsheets.readonly・drive.readonly（Excel ファイル用）に絞る。
- 書き込みのスコープが付いていたら、使わずに止める（最小権限の確認）。
- 読む相手は、利用者が「閲覧のみ」で共有したカレンダーとシートだけ。
このモジュールには書き込みの API 呼び出しはない（GET だけ）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

METADATA = os.environ.get(
    "JARVIS_GCE_METADATA",
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default",
)
CALENDAR_API = os.environ.get(
    "JARVIS_GCAL_API", "https://www.googleapis.com/calendar/v3"
)
SHEETS_API = os.environ.get("JARVIS_GSHEETS_API", "https://sheets.googleapis.com/v4")
DRIVE_API = os.environ.get("JARVIS_GDRIVE_API", "https://www.googleapis.com/drive/v3")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
READONLY_SCOPES = {
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    # Excel（.xlsx）のファイルを読むため。サービスアカウントが読めるのは共有されたファイルだけ
    "https://www.googleapis.com/auth/drive.readonly",
}
# これらが付いていたら「最小権限ではない」として止める
WRITE_SCOPES = {
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.file",
}
TIMEOUT = 10.0


class GoogleError(RuntimeError):
    pass


def _get(url: str, headers: dict[str, str]) -> Any:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise GoogleError(f"HTTP {e.code}: {detail}") from None
    except OSError as e:
        raise GoogleError(f"接続できません: {e}") from None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def _get_bytes(url: str, headers: dict[str, str], limit: int) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT * 3) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise GoogleError(f"HTTP {e.code}: {detail}") from None
    except OSError as e:
        raise GoogleError(f"接続できません: {e}") from None
    if len(data) > limit:
        raise GoogleError("ファイルが大きすぎます")
    return data


class TokenSource:
    """メタデータサーバーからアクセストークンを取る（期限の 1 分前まで使い回す）。"""

    def __init__(self) -> None:
        self._token = ""
        self._exp = 0.0

    def scopes(self) -> set[str]:
        raw = _get(f"{METADATA}/scopes", {"Metadata-Flavor": "Google"})
        return {s.strip() for s in str(raw).split() if s.strip()}

    def check_scopes(self) -> set[str]:
        got = self.scopes()
        wide = got & WRITE_SCOPES
        if wide:
            raise GoogleError(
                "VM のアクセススコープに書き込みの権限が含まれています（"
                + ", ".join(sorted(s.rsplit("/", 1)[-1] for s in wide))
                + "）。読み取り専用に絞ってから使ってください。"
            )
        return got

    def token(self) -> str:
        if self._token and time.time() < self._exp - 60:
            return self._token
        self.check_scopes()
        d = _get(f"{METADATA}/token", {"Metadata-Flavor": "Google"})
        if not isinstance(d, dict) or "access_token" not in d:
            raise GoogleError("トークンを取得できません")
        self._token = d["access_token"]
        self._exp = time.time() + float(d.get("expires_in", 300))
        return self._token


class GoogleReader:
    def __init__(self, tokens: Optional[TokenSource] = None) -> None:
        self.tokens = tokens or TokenSource()

    def _api(self, url: str) -> Any:
        return _get(url, {"Authorization": f"Bearer {self.tokens.token()}"})

    # --- カレンダー -------------------------------------------------------
    def events(
        self, calendar_id: str, start: datetime, end: datetime, max_events: int = 20
    ) -> list[dict[str, Any]]:
        q = urllib.parse.urlencode(
            {
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": str(max_events),
                # 必要な項目だけ受け取る（説明・参加者・場所の詳細は受け取らない）
                "fields": "items(summary,start,end,status)",
            }
        )
        cid = urllib.parse.quote(calendar_id, safe="")
        d = self._api(f"{CALENDAR_API}/calendars/{cid}/events?{q}")
        out = []
        for ev in (d or {}).get("items", []):
            if ev.get("status") == "cancelled":
                continue
            s, e = ev.get("start", {}), ev.get("end", {})
            out.append(
                {
                    "title": ev.get("summary", "（件名なし）"),
                    "start": s.get("dateTime") or s.get("date", ""),
                    "end": e.get("dateTime") or e.get("date", ""),
                    "all_day": "date" in s and "dateTime" not in s,
                }
            )
        return out

    def upcoming(
        self, calendar_ids: list[str], tz: str, days: int, max_events: int
    ) -> list[dict]:
        zone = ZoneInfo(tz)
        now = datetime.now(zone)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=max(1, days))
        items: list[dict] = []
        for cid in calendar_ids:
            items += self.events(cid, start, end, max_events)
        items.sort(key=lambda x: x["start"])
        return items[:max_events]

    # --- スプレッドシート（Google スプレッドシート・Excel のどちらも） -------
    def _kind(self, file_id: str) -> str:
        """ファイルの種類を調べる。Drive の権限がなければ Google スプレッドシートとみなす。"""
        fid = urllib.parse.quote(file_id, safe="")
        try:
            d = self._api(
                f"{DRIVE_API}/files/{fid}?fields=mimeType&supportsAllDrives=true"
            )
        except GoogleError:
            return SHEET_MIME
        return (d or {}).get("mimeType", SHEET_MIME)

    def _workbook(self, file_id: str):
        from .xlsx import MAX_BYTES, Workbook

        fid = urllib.parse.quote(file_id, safe="")
        data = _get_bytes(
            f"{DRIVE_API}/files/{fid}?alt=media&supportsAllDrives=true",
            {"Authorization": f"Bearer {self.tokens.token()}"},
            MAX_BYTES,
        )
        try:
            return Workbook(data)
        except Exception as e:  # noqa: BLE001
            raise GoogleError(f"Excel ファイルを読めません: {e}") from None

    def values(self, spreadsheet_id: str, ranges: list[str]) -> list[list[list[str]]]:
        if self._kind(spreadsheet_id) == XLSX_MIME:
            wb = self._workbook(spreadsheet_id)
            return [wb.values(r) for r in ranges]
        q = urllib.parse.urlencode(
            [("ranges", r) for r in ranges] + [("valueRenderOption", "FORMATTED_VALUE")]
        )
        sid = urllib.parse.quote(spreadsheet_id, safe="")
        d = self._api(f"{SHEETS_API}/spreadsheets/{sid}/values:batchGet?{q}")
        return [vr.get("values", []) for vr in (d or {}).get("valueRanges", [])]

    def formulas(self, spreadsheet_id: str, a1: str) -> list[tuple[str, str]]:
        """数式だけを返す（値は返さない）。集計期間などの仕組みを調べるため。Excel 形式のみ。"""
        if self._kind(spreadsheet_id) != XLSX_MIME:
            raise GoogleError("数式の表示は Excel 形式のファイルだけに対応しています")
        return self._workbook(spreadsheet_id).formulas(a1)

    def inspect(self, spreadsheet_id: str, rows: int = 5) -> list[dict[str, Any]]:
        """シートの名前と先頭の数行を返す（構成を確かめて範囲を決めるため。VM の中だけで表示）。"""
        if self._kind(spreadsheet_id) == XLSX_MIME:
            wb = self._workbook(spreadsheet_id)
            return [
                {"title": t, "rows": wb.values(f"'{t}'!A1:H{rows}")} for t in wb.sheets
            ]
        sid = urllib.parse.quote(spreadsheet_id, safe="")
        meta = self._api(
            f"{SHEETS_API}/spreadsheets/{sid}?fields=sheets.properties(title,gridProperties)"
        )
        titles = [s["properties"]["title"] for s in (meta or {}).get("sheets", [])]
        heads = (
            self.values(spreadsheet_id, [f"'{t}'!A1:H{rows}" for t in titles])
            if titles
            else []
        )
        return [{"title": t, "rows": h} for t, h in zip(titles, heads)]


def format_events(items: list[dict], tz: str) -> list[str]:
    zone = ZoneInfo(tz)
    wd = "月火水木金土日"
    out = []
    for it in items:
        if it["all_day"]:
            d = datetime.fromisoformat(it["start"])
            out.append(f"- {d.month}/{d.day}（{wd[d.weekday()]}）終日 {it['title']}")
        else:
            s = datetime.fromisoformat(it["start"]).astimezone(zone)
            e = datetime.fromisoformat(it["end"]).astimezone(zone) if it["end"] else s
            out.append(
                f"- {s.month}/{s.day}（{wd[s.weekday()]}）{s:%H:%M}〜{e:%H:%M} {it['title']}"
            )
    return out
