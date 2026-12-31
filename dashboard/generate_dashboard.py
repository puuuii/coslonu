"""DWH（DuckDB の `preprocess` テーブル）をそのまま表で表示する
単一ダッシュボード `dashboards/all_data.yml` を生成する。

全行・全列をそのまま表示するが、表示する行は `都道府県` / `地域`
のフィルタで絞る。デフォルトは `東京都` / `東京都区部` のみ（全行を
転送して重くなるのを避けるため）。どちらも `All` を選ぶと絞り込みを外せる。

フィルタの選択肢は静的に埋め込まず、DuckDB への `options.query` で
都度取得する。`地域` のクエリは `{{ filters.prefecture }}`（`都道府県` 列用フィルタ）
を参照するので、都道府県を変えるとその都道府県に紐づく地域だけに選択肢が絞られる。
フィルタ名（`prefecture` / `region`）は DAC の識別子として英字のまま、
SQL 内の列名だけ日本語（引用符付き）にする。

表示用の SQL は `SELECT *` ではなく列を明示する。DAC の表ウィジェットは
`NULL` セルを `—` とハードコードで表示するため、数値列の `NULL` だけ
`COALESCE(CAST(col AS VARCHAR), '')` で空文字に変換する（表示層のみ。
CSV / DuckDB の数値型と `NULL` は変更しない）。

使い方:
    uv run python dashboard/build_duckdb.py
    uv run python dashboard/generate_dashboard.py [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = BASE_DIR / "dashboards"

ALL = "All"
DEFAULT_PREFECTURE = "東京都"
DEFAULT_REGION = "東京都区部"

# preprocess.csv の列順（build_duckdb.py の VARCHAR_COLS と対応）。
# 数値列は表示時に空文字へ変換する（上記参照）。
TEXT_COLS = ["調査年月", "都道府県", "地域", "品目名"]
NUMERIC_COLS = [
    "廃棄率(%)", "エネルギー", "たんぱく質", "脂質", "炭水化物", "食物繊維",
    "カリウム", "カルシウム", "マグネシウム", "リン", "鉄", "亜鉛", "ビタミンA",
    "ビタミンD", "ビタミンE", "ビタミンB1", "ビタミンB2", "ビタミンB6",
    "ビタミンB12", "葉酸", "ビタミンC", "価格（円/100g）",
]

def _qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

# 数値列: NULL -> ''（DAC が NULL を '—' と表示するため）。文字列はそのまま。
WIDGET_SELECT = ",\n          ".join(
    [_qident(c) for c in TEXT_COLS]
    + [f"COALESCE(CAST({_qident(c)} AS VARCHAR), '') AS {_qident(c)}" for c in NUMERIC_COLS]
)

TEMPLATE = f"""\
name: 全データ（preprocess）
description: DWH の preprocess テーブルを全行・全列そのまま表示する（デフォルトは東京都・東京都区部のみ）
connection: local_duckdb

filters:
  - name: prefecture
    type: select
    default: {json.dumps(DEFAULT_PREFECTURE, ensure_ascii=False)}
    options:
      query: |
        SELECT '{ALL}' AS "都道府県"
        UNION ALL
        SELECT DISTINCT "都道府県" FROM preprocess
        ORDER BY 1
  - name: region
    type: select
    default: {json.dumps(DEFAULT_REGION, ensure_ascii=False)}
    options:
      query: |
        SELECT '{ALL}' AS "地域"
        UNION ALL
        SELECT DISTINCT "地域" FROM preprocess
        WHERE '{{{{ filters.prefecture }}}}' = '{ALL}' OR "都道府県" = '{{{{ filters.prefecture }}}}'
        ORDER BY 1

rows:
  - widgets:
      - name: preprocess 全データ
        type: table
        col: 12
        sql: |
          SELECT {WIDGET_SELECT}
          FROM preprocess
          WHERE ('{{{{ filters.prefecture }}}}' = '{ALL}' OR "都道府県" = '{{{{ filters.prefecture }}}}')
            AND ('{{{{ filters.region }}}}' = '{ALL}' OR "地域" = '{{{{ filters.region }}}}')
          ORDER BY "調査年月" DESC, "都道府県", "地域", "品目名"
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
