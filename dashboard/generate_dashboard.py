"""DWH（DuckDB の `preprocess` テーブル）をそのまま表で表示する
単一ダッシュボード `dashboards/all_data.yml` を生成する。

集計・計算・フィルタは一切入れない。`SELECT * FROM preprocess` の
全行・全列をそのまま表示するだけの最小構成で、後から必要な加工は
このファイルのテンプレートに足していく前提とする。

使い方:
    uv run python dashboard/build_duckdb.py
    uv run python dashboard/generate_dashboard.py [--out-dir DIR]
"""

from __future__ import annotations

import argparse
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = BASE_DIR / "dashboards"

TEMPLATE = """\
name: 全データ（preprocess）
description: DWH の preprocess テーブルを全行・全列そのまま表示する
connection: local_duckdb

rows:
  - widgets:
      - name: preprocess 全データ
        type: table
        col: 12
        sql: |
          SELECT * FROM preprocess
          ORDER BY survey_month DESC, prefecture, region, item_name
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="preprocess 全データを表示する単一ダッシュボードを生成する")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="出力ディレクトリ")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.out_dir / "all_data.yml"
    out_path.write_text(TEMPLATE, encoding="utf-8")
    print(f"Done! -> {out_path}")


if __name__ == "__main__":
    main()
