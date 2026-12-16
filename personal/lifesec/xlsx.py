# ruff: noqa: E501
"""Excel（.xlsx）ファイルの値を、標準ライブラリだけで読む（読み取り専用）。

- 数式のセルは、ファイルに保存されている計算結果を読む（再計算はしない）。
- 日付は Excel の通し番号のまま返す（表示形式は再現しない）。
"""

from __future__ import annotations

import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}
MAX_BYTES = 10 * 1024 * 1024
MAX_UNZIPPED = 60 * 1024 * 1024
_CELL_RE = re.compile(r"^([A-Z]+)(\d+)$")


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letters(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_range(a1: str) -> tuple[str, tuple[int, int, int, int]]:
    """「シート名!B2」「'シート名'!A1:H5」→（シート名,（行1, 列1, 行2, 列2））。"""
    if "!" not in a1:
        raise ValueError(f"範囲にシート名がありません: {a1}")
    sheet, cells = a1.rsplit("!", 1)
    sheet = sheet.strip()
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    parts = cells.replace("$", "").upper().split(":")
    m1 = _CELL_RE.match(parts[0])
    m2 = _CELL_RE.match(parts[-1])
    if not m1 or not m2:
        raise ValueError(f"範囲の形が違います: {a1}")
    r1, c1 = int(m1.group(2)), col_index(m1.group(1))
    r2, c2 = int(m2.group(2)), col_index(m2.group(1))
    return sheet, (min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))


def serial_to_date(v: str):
    """Excel の日付の通し番号（1900 年方式）を date に変える。数字でなければ None。"""
    from datetime import date, timedelta

    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not 1 <= f < 2958466:
        return None
    return date(1899, 12, 30) + timedelta(days=int(f))


def _num(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    return str(int(f)) if f.is_integer() and abs(f) < 1e15 else f"{f:.10g}"


class Workbook:
    def __init__(self, data: bytes) -> None:
        if len(data) > MAX_BYTES:
            raise ValueError("ファイルが大きすぎます")
        self.z = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in self.z.infolist()) > MAX_UNZIPPED:
            raise ValueError("展開後のサイズが大きすぎます")
        self.shared = self._shared_strings()
        self.sheets = self._sheet_paths()  # 名前 → パス（ブックの並び順）
        self._cache: dict[str, dict[tuple[int, int], str]] = {}
        self._formulas: dict[str, dict[tuple[int, int], str]] = {}

    def _xml(self, path: str):
        return ET.fromstring(self.z.read(path))

    def _shared_strings(self) -> list[str]:
        if "xl/sharedStrings.xml" not in self.z.namelist():
            return []
        root = self._xml("xl/sharedStrings.xml")
        return [
            "".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
            for si in root.findall("m:si", NS)
        ]

    def _sheet_paths(self) -> dict[str, str]:
        wb = self._xml("xl/workbook.xml")
        rels = self._xml("xl/_rels/workbook.xml.rels")
        target = {
            r.get("Id"): r.get("Target") for r in rels.findall("pr:Relationship", NS)
        }
        out = {}
        for s in wb.findall("m:sheets/m:sheet", NS):
            t = target.get(s.get(f"{{{NS['r']}}}id"), "")
            path = (
                t.lstrip("/")
                if t.startswith("/")
                else posixpath.normpath(posixpath.join("xl", t))
            )
            out[s.get("name")] = path
        return out

    def _cells(self, name: str) -> dict[tuple[int, int], str]:
        if name in self._cache:
            return self._cache[name]
        if name not in self.sheets:
            raise ValueError(f"シートが見つかりません: {name}")
        root = self._xml(self.sheets[name])
        cells: dict[tuple[int, int], str] = {}
        formulas: dict[tuple[int, int], str] = {}
        for c in root.iter(f"{{{NS['m']}}}c"):
            m = _CELL_RE.match(c.get("r", ""))
            if not m:
                continue
            fe = c.find("m:f", NS)
            if fe is not None and fe.text:
                formulas[(int(m.group(2)), col_index(m.group(1)))] = "=" + fe.text
            t = c.get("t", "n")
            v = c.find("m:v", NS)
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
            elif v is None or v.text is None:
                continue
            elif t == "s":
                i = int(v.text)
                val = self.shared[i] if i < len(self.shared) else ""
            elif t == "b":
                val = "TRUE" if v.text == "1" else "FALSE"
            elif t in ("str", "e"):
                val = v.text
            else:
                val = _num(v.text)
            cells[(int(m.group(2)), col_index(m.group(1)))] = val
        self._cache[name] = cells
        self._formulas[name] = formulas
        return cells

    def formulas(self, a1: str) -> list[tuple[str, str]]:
        """範囲の中の数式を（セル, 数式）で返す（集計期間などの仕組みを調べるため。値は返さない）。"""
        sheet, (r1, c1, r2, c2) = parse_range(a1)
        self._cells(sheet)
        out = []
        for (r, c), f in sorted(self._formulas[sheet].items()):
            if r1 <= r <= r2 and c1 <= c <= c2:
                out.append((f"{_col_letters(c)}{r}", f))
        return out

    def values(self, a1: str) -> list[list[str]]:
        """Google の values API と同じ形（行のリスト。末尾の空欄・空行は省く）。"""
        sheet, (r1, c1, r2, c2) = parse_range(a1)
        cells = self._cells(sheet)
        rows = []
        for r in range(r1, r2 + 1):
            row = [cells.get((r, c), "") for c in range(c1, c2 + 1)]
            while row and row[-1] == "":
                row.pop()
            rows.append(row)
        while rows and not rows[-1]:
            rows.pop()
        return rows
