"""data/preprocess/preprocess.csv を DuckDB (dashboard/data/preprocess.duckdb) に取り込む。

`preprocess` テーブル1つだけを作成する。ビュー・集計・計算は作らない
（ダッシュボードは `SELECT * FROM preprocess` で全行・全列をそのまま表示する）。

使い方:
    uv run python dashboard/build_duckdb.py [--preprocess-dir DIR] [--db FILE]
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PREPROCESS_DIR = BASE_DIR / "data" / "preprocess"
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "preprocess.duckdb"

PREPROCESS_FILE = "preprocess.csv"

# 文字列のまま保持する列。それ以外は数値として CAST する（空欄は NULL）。
VARCHAR_COLS = {"survey_month", "prefecture", "region", "food_name", "item_name", "food_name_note", "price_unit"}


def qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_header(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f))


def main() -> None:
    parser = argparse.ArgumentParser(description="data/preprocess/preprocess.csv を DuckDB に取り込む")
    parser.add_argument("--preprocess-dir", type=Path, default=DEFAULT_PREPROCESS_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="出力 DuckDB ファイル")
    args = parser.parse_args()

    path = args.preprocess_dir / PREPROCESS_FILE
    if not path.exists():
        raise SystemExit(
            f"前処理 CSV が見つかりません: {path}\n"
            "（先に `uv run python main.py --preprocess-only` を実行してください）"
        )

    header = read_header(path)
    if not header:
        raise SystemExit(f"前処理 CSV のヘッダーが空です: {path}")

    args.db.parent.mkdir(parents=True, exist_ok=True)
    if args.db.exists():
        args.db.unlink()

    con = duckdb.connect(str(args.db))
    try:
        selects = ",\n                ".join(
            f"CAST({qident(c)} AS VARCHAR) AS {qident(c)}"
            if c in VARCHAR_COLS
            else f"CAST(NULLIF({qident(c)}, '') AS DOUBLE) AS {qident(c)}"
            for c in header
        )
        con.execute(
            f"""
            CREATE TABLE preprocess AS
            SELECT
                {selects}
            FROM read_csv(?, header=true, encoding='utf-8', all_varchar=true)
            """,
            [str(path)],
        )
        count = con.execute("SELECT COUNT(*) FROM preprocess").fetchone()[0]
    finally:
        con.close()

    print(f"Done! preprocess: {count} rows x {len(header)} columns -> {args.db}")


if __name__ == "__main__":
    main()
