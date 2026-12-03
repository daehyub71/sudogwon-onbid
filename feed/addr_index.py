"""주소 DB 원본 → 수도권 색인(SQLite) 만들기 · 색인에서 지번·도로명·법정동으로 찾기 (F3.3).

원본은 행정안전부 내비게이션용DB 의 수도권 파일 여섯 개(`|` 구분, 머리줄 없음, cp949)다.
색인은 저장소 밖(`~/.cache/sudogwon-onbid/addr_index.sqlite`)에 두며, 월 1회 새로 만든다.

사용: python -m feed.addr_index build <주소DB 폴더> <YYYY-MM> [--out 경로]
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import statistics
import time
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from typing import Self

KST = timezone(timedelta(hours=9))
SIDO_FILES: tuple[str, ...] = ("seoul", "gyunggi", "incheon")
DEFAULT_INDEX_PATH = Path("~/.cache/sudogwon-onbid/addr_index.sqlite").expanduser()
_MONTH_RE = re.compile(r"\d{4}-\d{2}")

_SCHEMA = """
CREATE TABLE lot (code TEXT, san INTEGER, bon INTEGER, bu INTEGER, bmn TEXT);
CREATE TABLE bld (bmn TEXT PRIMARY KEY, x REAL, y REAL);
CREATE TABLE road (sido TEXT, road TEXT, bon INTEGER, bu INTEGER, bmn TEXT);
CREATE TABLE emd (sido TEXT, sgg TEXT, emd TEXT, ri TEXT, code TEXT,
    PRIMARY KEY (sido, sgg, emd, ri, code));
CREATE TABLE center (code TEXT PRIMARY KEY, x REAL, y REAL);
CREATE TABLE emd_name_center (sido TEXT, sgg TEXT, emd TEXT, x REAL, y REAL,
    PRIMARY KEY (sido, sgg, emd));
CREATE TABLE sgg_center (sido TEXT, sgg TEXT, x REAL, y REAL, PRIMARY KEY (sido, sgg));
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TEMP TABLE bsg (sido TEXT, sgg TEXT, x REAL, y REAL);
"""


def _rows(path: Path) -> Iterator[list[str]]:
    """원본 파일의 줄을 `|` 로 나눠 준다. 빈 줄은 건너뛴다.

    Args:
        path: cp949 원본 파일.

    Yields:
        열 글자 목록.
    """
    with path.open(encoding="cp949", newline="") as handle:
        for line in handle:
            text = line.rstrip("\r\n")
            if text:
                yield text.split("|")


def _int(text: str) -> int:
    """빈 칸은 0 으로 본다."""
    stripped = text.strip()
    return int(stripped) if stripped else 0


def _coords(cols: list[str]) -> tuple[float, float] | None:
    """건물 원본의 중심점 x·y(열 24·25). 비었거나 숫자가 아니면 None.

    Args:
        cols: 건물 원본 한 줄의 열 목록.

    Returns:
        (x, y) UTM-K 미터 값, 또는 None.
    """
    x_text = cols[23].strip()
    y_text = cols[24].strip()
    if not x_text or not y_text:
        return None
    try:
        return float(x_text), float(y_text)
    except ValueError:
        return None


def _build_coord_rows(path: Path) -> Iterator[tuple[str, float, float]]:
    """좌표 있는 건물만 (건물관리번호, x, y) 로 준다."""
    for cols in _rows(path):
        xy = _coords(cols)
        if xy is not None:
            yield cols[10], xy[0], xy[1]


def _bsg_rows(path: Path) -> Iterator[tuple[str, str, float, float]]:
    """좌표 있는 건물의 (시도, 시군구, x, y)."""
    for cols in _rows(path):
        xy = _coords(cols)
        if xy is not None:
            yield cols[1], cols[2], xy[0], xy[1]


def _fill_tables(conn: sqlite3.Connection, src: Path) -> None:
    """원본 여섯 개를 읽어 표를 채운다(표 중심점·시군구 중심점 제외).

    Args:
        conn: 임시 파일에 연 쓰기 연결.
        src: 주소 DB 폴더.
    """
    for name in SIDO_FILES:
        jibun = src / f"match_jibun_{name}.txt"
        conn.executemany(
            "INSERT INTO lot VALUES (?, ?, ?, ?, ?)",
            (
                (cols[0], int(cols[5].strip() == "1"), _int(cols[6]), _int(cols[7]), cols[18])
                for cols in _rows(jibun)
            ),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO emd VALUES (?, ?, ?, ?, ?)",
            ((cols[1], cols[2], cols[3], cols[4].strip(), cols[0]) for cols in _rows(jibun)),
        )

    for name in SIDO_FILES:
        build = src / f"match_build_{name}.txt"
        conn.executemany("INSERT OR IGNORE INTO bld VALUES (?, ?, ?)", _build_coord_rows(build))
        conn.executemany(
            "INSERT INTO road VALUES (?, ?, ?, ?, ?)",
            (
                (cols[1], cols[5], _int(cols[7]), _int(cols[8]), cols[10])
                for cols in _rows(build)
            ),
        )
        conn.executemany("INSERT INTO temp.bsg VALUES (?, ?, ?, ?)", _bsg_rows(build))

    conn.execute("CREATE INDEX idx_lot ON lot (code, san, bon, bu)")
    conn.execute("CREATE INDEX idx_road ON road (sido, road, bon, bu)")
    conn.execute("CREATE INDEX idx_emd ON emd (sido, emd)")
    conn.execute("CREATE INDEX idx_emd_code ON emd (code)")


def _median_xy(group: list[tuple[float, float]]) -> tuple[float, float]:
    """x·y 각각의 중앙값(statistics.median)."""
    xs = [x for x, _ in group]
    ys = [y for _, y in group]
    return float(statistics.median(xs)), float(statistics.median(ys))


def _fill_centers(conn: sqlite3.Connection) -> None:
    """법정동 중심 · 읍면동 이름 중심 · 시군구 중심을 채운다(모두 좌표 중앙값).

    읍면동 이름 중심은 같은 시군구의 같은 이름 읍면동에 속한 모든 법정동코드의 건물 좌표를 쓴다.
    """
    rows = conn.execute(
        "SELECT DISTINCT l.code, b.bmn, b.x, b.y FROM lot l JOIN bld b ON b.bmn = l.bmn "
        "ORDER BY l.code, b.bmn"
    )
    for code, group in groupby(rows, key=lambda row: row[0]):
        xy = _median_xy([(row[2], row[3]) for row in group])
        conn.execute("INSERT INTO center VALUES (?, ?, ?)", (code, xy[0], xy[1]))

    name_rows = conn.execute(
        "SELECT DISTINCT e.sido, e.sgg, e.emd, b.bmn, b.x, b.y FROM lot l "
        "JOIN bld b ON b.bmn = l.bmn JOIN emd e ON e.code = l.code "
        "ORDER BY e.sido, e.sgg, e.emd, b.bmn"
    )
    for (sido, sgg, emd), group in groupby(name_rows, key=lambda row: (row[0], row[1], row[2])):
        xy = _median_xy([(row[4], row[5]) for row in group])
        conn.execute(
            "INSERT INTO emd_name_center VALUES (?, ?, ?, ?, ?)", (sido, sgg, emd, xy[0], xy[1])
        )

    sgg_rows = conn.execute("SELECT sido, sgg, x, y FROM temp.bsg ORDER BY sido, sgg")
    for (sido, sgg), group in groupby(sgg_rows, key=lambda row: (row[0], row[1])):
        xy = _median_xy([(row[2], row[3]) for row in group])
        conn.execute("INSERT INTO sgg_center VALUES (?, ?, ?, ?)", (sido, sgg, xy[0], xy[1]))


def _count(conn: sqlite3.Connection, table: str) -> int:
    """표의 줄 수."""
    row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    return int(row[0])


def build_index(src: Path, out: Path, month: str) -> dict[str, int]:
    """주소 DB 원본 여섯 개를 색인 SQLite 로 만든다.

    임시 파일(`out` 옆의 `<이름>.tmp`)에 다 쓴 뒤 `os.replace` 로 바꿔 끼운다.
    중간에 실패하면 임시 파일을 지우고 기존 색인은 그대로 둔다.

    Args:
        src: 주소 DB 원본 폴더(match_build_*.txt · match_jibun_*.txt).
        out: 만들 색인 파일 경로.
        month: 기준 달 YYYY-MM.

    Returns:
        표 이름 → 줄 수. 키는 lot · bld · road · emd · center · emd_name_center · sgg_center.

    Raises:
        ValueError: 기준 달 형식이 틀리면.
        IndexError: 원본 줄의 열이 모자라면(기존 색인은 그대로 남는다).
    """
    if _MONTH_RE.fullmatch(month) is None:
        raise ValueError(f"기준 달은 YYYY-MM 이어야 한다: {month}")

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        tmp.unlink()

    conn = sqlite3.connect(tmp)
    try:
        conn.execute("PRAGMA synchronous = OFF")
        conn.executescript(_SCHEMA)
        _fill_tables(conn, src)
        _fill_centers(conn)
        counts = {
            "lot": _count(conn, "lot"),
            "bld": _count(conn, "bld"),
            "road": _count(conn, "road"),
            "emd": _count(conn, "emd"),
            "center": _count(conn, "center"),
            "emd_name_center": _count(conn, "emd_name_center"),
            "sgg_center": _count(conn, "sgg_center"),
        }
        built_at = datetime.now(KST).isoformat(timespec="seconds")
        conn.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [("month", month), ("built_at", built_at)]
            + [(f"rows_{name}", str(n)) for name, n in counts.items()],
        )
        conn.commit()
    except BaseException:
        conn.close()
        tmp.unlink(missing_ok=True)
        raise
    conn.close()
    os.replace(tmp, out)
    return counts


class AddrIndex:
    """색인 SQLite 를 읽기 전용으로 여는 조회기.

    Attributes:
        _conn: 읽기 전용 연결.
    """

    def __init__(self, path: Path) -> None:
        """색인 파일을 읽기 전용(mode=ro)으로 연다.

        Args:
            path: 색인 파일 경로. 없으면 sqlite3.OperationalError.
        """
        uri = f"{path.resolve().as_uri()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True)

    def lot_building(self, code: str, san: bool, bon: int, bu: int) -> tuple[float, float] | None:
        """지번의 건물 가운데 좌표가 있고 건물관리번호가 가장 작은 것의 (x, y).

        Args:
            code: 법정동코드 10자리.
            san: 산 지번 여부.
            bon: 본번.
            bu: 부번.

        Returns:
            (x, y) UTM-K 미터 값, 없으면 None.
        """
        row = self._conn.execute(
            "SELECT b.x, b.y FROM lot l JOIN bld b ON b.bmn = l.bmn "
            "WHERE l.code = ? AND l.san = ? AND l.bon = ? AND l.bu = ? "
            "ORDER BY b.bmn LIMIT 1",
            (code, int(san), bon, bu),
        ).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def codes_for(self, sido: str, sgg: str, emd: str) -> list[str]:
        """시도·시군구·읍면동 이름에 맞는 법정동코드 목록(정렬).

        Args:
            sido: 시도 이름.
            sgg: 시군구 이름.
            emd: 읍면동 이름.

        Returns:
            법정동코드 목록. 없으면 빈 목록.
        """
        rows = self._conn.execute(
            "SELECT DISTINCT code FROM emd WHERE sido = ? AND sgg = ? AND emd = ? ORDER BY code",
            (sido, sgg, emd),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def ris_for(self, sido: str, sgg: str, emd: str) -> dict[str, list[str]]:
        """읍면동 안의 리명 → 법정동코드 목록(정렬). 리가 없는 동은 빈 글자 키 하나다.

        Args:
            sido: 시도 이름.
            sgg: 시군구 이름.
            emd: 읍면동 이름.

        Returns:
            리명 → 법정동코드 목록. 없으면 빈 매핑.
        """
        rows = self._conn.execute(
            "SELECT ri, code FROM emd WHERE sido = ? AND sgg = ? AND emd = ? ORDER BY ri, code",
            (sido, sgg, emd),
        ).fetchall()
        out: dict[str, list[str]] = {}
        for ri, code in rows:
            out.setdefault(str(ri), []).append(str(code))
        return out

    def codes_for_emd(self, sido: str, emd: str) -> dict[str, list[str]]:
        """시도 안에서 읍면동 이름이 든 시군구별 법정동코드 목록(정렬).

        시군구 이름이 맞지 않을 때(구 개편 등) 이름만으로 찾는 데 쓴다.

        Args:
            sido: 시도 이름.
            emd: 읍면동 이름.

        Returns:
            시군구 이름 → 법정동코드 목록. 없으면 빈 매핑.
        """
        rows = self._conn.execute(
            "SELECT DISTINCT sgg, code FROM emd WHERE sido = ? AND emd = ? ORDER BY sgg, code",
            (sido, emd),
        ).fetchall()
        out: dict[str, list[str]] = {}
        for sgg, code in rows:
            out.setdefault(str(sgg), []).append(str(code))
        return out

    def road_building(self, sido: str, road: str, bon: int, bu: int) -> tuple[float, float] | None:
        """도로명 + 건물번호에 맞는 건물 가운데 좌표가 있고 건물관리번호가 가장 작은 것.

        Args:
            sido: 시도 이름.
            road: 도로명.
            bon: 건물 본번.
            bu: 건물 부번.

        Returns:
            (x, y) UTM-K 미터 값, 없으면 None.
        """
        row = self._conn.execute(
            "SELECT b.x, b.y FROM road r JOIN bld b ON b.bmn = r.bmn "
            "WHERE r.sido = ? AND r.road = ? AND r.bon = ? AND r.bu = ? "
            "ORDER BY r.bmn LIMIT 1",
            (sido, road, bon, bu),
        ).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def sgg_code_known(self, prefix: str) -> bool:
        """법정동코드 앞 5자리(시군구 코드)가 색인에 있는지 본다.

        Args:
            prefix: 법정동코드 앞 5자리.

        Returns:
            그 시군구 코드로 시작하는 법정동이 하나라도 있으면 True.
        """
        row = self._conn.execute(
            "SELECT 1 FROM emd WHERE code >= ? AND code < ? LIMIT 1",
            (prefix + "00000", prefix + "99999~"),
        ).fetchone()
        return row is not None

    def emd_center(self, code: str) -> tuple[float, float] | None:
        """법정동 중심(x·y 중앙값).

        Args:
            code: 법정동코드 10자리.

        Returns:
            (x, y) UTM-K 미터 값, 없으면 None.
        """
        row = self._conn.execute("SELECT x, y FROM center WHERE code = ?", (code,)).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def emd_name_center(self, sido: str, sgg: str, emd: str) -> tuple[float, float] | None:
        """읍면동 이름 중심 — 같은 이름 읍면동의 모든 법정동코드 건물 좌표 중앙값.

        Args:
            sido: 시도 이름.
            sgg: 시군구 이름.
            emd: 읍면동 이름.

        Returns:
            (x, y) UTM-K 미터 값, 없으면 None.
        """
        row = self._conn.execute(
            "SELECT x, y FROM emd_name_center WHERE sido = ? AND sgg = ? AND emd = ?",
            (sido, sgg, emd),
        ).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def sgg_center(self, sido: str, sgg: str) -> tuple[float, float] | None:
        """시군구 중심(x·y 중앙값).

        Args:
            sido: 시도 이름.
            sgg: 시군구 이름.

        Returns:
            (x, y) UTM-K 미터 값, 없으면 None.
        """
        row = self._conn.execute(
            "SELECT x, y FROM sgg_center WHERE sido = ? AND sgg = ?", (sido, sgg)
        ).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def month(self) -> str:
        """색인의 기준 달(YYYY-MM). 기록이 없으면 빈 글자.

        Returns:
            기준 달 글자.
        """
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'month'").fetchone()
        return "" if row is None else str(row[0])

    def close(self) -> None:
        """연결을 닫는다."""
        self._conn.close()

    def __enter__(self) -> Self:
        """문맥 관리자 진입."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """문맥 관리자 종료 — 연결을 닫는다."""
        self.close()


def main(argv: Sequence[str] | None = None) -> int:
    """명령행 진입점.

    Args:
        argv: 인자 목록(없으면 sys.argv 를 쓴다).

    Returns:
        성공이면 0.
    """
    parser = argparse.ArgumentParser(description="주소 DB 원본으로 수도권 색인을 만든다.")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="주소 DB 원본 폴더 → 색인 SQLite")
    build.add_argument("src", type=Path, help="주소 DB 원본 폴더")
    build.add_argument("month", help="기준 달 YYYY-MM")
    build.add_argument("--out", type=Path, default=DEFAULT_INDEX_PATH, help="색인 경로")
    args = parser.parse_args(argv)

    started = time.monotonic()
    counts = build_index(args.src, args.out, args.month)
    elapsed = time.monotonic() - started
    for name, n in counts.items():
        print(f"{name}: {n}줄")
    print(f"걸린 시간 {elapsed:.1f}초")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
