"""ダッシュボード定義を生成する。

生成物:
- `dashboards/all_data.yml` — `preprocess` テーブルを全行・全列そのまま表示する
  単一ダッシュボード（都道府県・地域フィルタ付き、デフォルトは東京都・東京都区部）。
- `dashboards/top5.yml` — 都道府県×地域でフィルタしたうえで、各栄養素ごとに
  100円で摂取できる栄養素量（廃棄率考慮済み）の TOP5 を 1 表ずつ表示する。
  20 栄養素 × 1 表 = 20 表。表示は順位・品目名・計 3 つの指標のみで、
  調査年月・都道府県・地域・廃棄率・価格は表示しない（フィルタ・計算の内部では使う）。

フィルタの選択肢は静的に埋め込まず、DuckDB への `options.query` で
都度取得する。`地域` のクエリは `{{ filters.prefecture }}` を参照するので、
都道府県を変えるとその都道府県に紐づく地域だけに選択肢が絞られる。
フィルタ名（`prefecture` / `region`）は DAC の識別子として英字のまま、
SQL 内の列名だけ日本語（引用符付き）にする。

表示用の SQL は `SELECT *` ではなく列を明示する。DAC の表ウィジェットは
`NULL` セルを `—` とハードコードで表示するため、数値列の `NULL` だけ
`COALESCE(CAST(col AS VARCHAR), '')` で空文字に変換する（表示層のみ。
CSV / DuckDB の数値型と `NULL` は変更しない）。`top5.yml` の列は計算済み
数値のため `ROUND` で整え、NULL にはならない。

`top5.yml` の計算:
表示する指標は計 3 つで、順位は 1 つ目で決める。
- 100円で摂取できる栄養素量 = 栄養素(100g当たり) × 100円で摂取できる品目量 / 100
- 100円で摂取できる品目量（可食部・g） = 100 / 価格（円/100g） × 100 × (1 - 廃棄率/100)
- 100gの品目で摂取できる栄養素量 = 栄養素(100g当たり) × (1 - 廃棄率/100)
- 廃棄率が NULL の行は 0 として計算する。
- 栄養素が NULL / 0以下、価格が NULL / 0以下の行は対象外。
- 最新の `調査年月` のみを対象にする（複数月が混ざっても比較しない）。
- フィルタ適用後の集合全体から TOP5 を取る（都道府県=All・地域=All の場合は
  全地域横断の TOP5）。同点は品目名で決めて順位を安定させる。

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

# 栄養素: (表示名, 単位)。main.py の NUTRIENTS と同じ順序・単位。
NUTRIENTS: list[tuple[str, str]] = [
    ("エネルギー", "kcal"), ("たんぱく質", "g"), ("脂質", "g"),
    ("炭水化物", "g"), ("食物繊維", "g"), ("カリウム", "mg"),
    ("カルシウム", "mg"), ("マグネシウム", "mg"), ("リン", "mg"),
    ("鉄", "mg"), ("亜鉛", "mg"), ("ビタミンA", "μg"),
    ("ビタミンD", "μg"), ("ビタミンE", "mg"), ("ビタミンB1", "mg"),
    ("ビタミンB2", "mg"), ("ビタミンB6", "mg"), ("ビタミンB12", "μg"),
    ("葉酸", "μg"), ("ビタミンC", "mg"),
]

# preprocess.csv の列順（build_duckdb.py の VARCHAR_COLS と対応）。
TEXT_COLS = ["調査年月", "都道府県", "地域", "品目名"]
NUMERIC_COLS = ["廃棄率(%)"] + [name for name, _ in NUTRIENTS] + ["価格（円/100g）"]

FILTER_CONDITION = (
    f"('{{{{ filters.prefecture }}}}' = '{ALL}' OR \"都道府県\" = '{{{{ filters.prefecture }}}}'"
    f") AND ('{{{{ filters.region }}}}' = '{ALL}' OR \"地域\" = '{{{{ filters.region }}}}' )"
)


def _qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _filters_block() -> str:
    return f"""filters:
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
"""


def _all_data_template() -> str:
    # 数値列: NULL -> ''（DAC が NULL を '—' と表示するため）。文字列はそのまま。
    widget_select = ",\n          ".join(
        [_qident(c) for c in TEXT_COLS]
        + [f"COALESCE(CAST({_qident(c)} AS VARCHAR), '') AS {_qident(c)}" for c in NUMERIC_COLS]
    )
    return f"""name: 全データ（preprocess）
description: DWH の preprocess テーブルを全行・全列そのまま表示する（デフォルトは東京都・東京都区部のみ）
connection: local_duckdb

{_filters_block()}
rows:
  - widgets:
      - name: preprocess 全データ
        type: table
        col: 12
        sql: |
          SELECT {widget_select}
          FROM preprocess
          WHERE {FILTER_CONDITION}
          ORDER BY "調査年月" DESC, "都道府県", "地域", "品目名"
"""


def _top5_sql(nutrient: str, unit: str) -> str:
    n = _qident(nutrient)
    # 表示は順位・品目名・計3つの指標のみ。調査年月・都道府県・地域・
    # 廃棄率・価格は下位の計算用にだけ使い、外側の SELECT では出さない。
    return f"""SELECT
            "順位", "品目名",
            ROUND("100円当たり栄養素量", 3) AS "100円で摂取できる栄養素量（{unit}）",
            ROUND("100円当たり可食部(g)", 1) AS "100円で摂取できる品目量（可食部・g）",
            ROUND("100g当たり栄養素量", 3) AS "100gの品目で摂取できる栄養素量（{unit}）"
          FROM (
            SELECT *, ROW_NUMBER() OVER (
              ORDER BY "100円当たり栄養素量" DESC, "品目名"
            ) AS "順位"
            FROM (
              SELECT
                "調査年月", "都道府県", "地域", "品目名",
                "価格（円/100g）",
                COALESCE("廃棄率(%)", 0) AS "廃棄率(%)",
                {n} * (1 - COALESCE("廃棄率(%)", 0) / 100.0) AS "100g当たり栄養素量",
                100.0 / "価格（円/100g）" * 100.0 * (1 - COALESCE("廃棄率(%)", 0) / 100.0) AS "100円当たり可食部(g)",
                {n} * (100.0 / "価格（円/100g）") * (1 - COALESCE("廃棄率(%)", 0) / 100.0) AS "100円当たり栄養素量"
              FROM preprocess
              WHERE {FILTER_CONDITION}
                AND "調査年月" = (SELECT MAX("調査年月") FROM preprocess)
                AND {n} IS NOT NULL AND {n} > 0
                AND "価格（円/100g）" IS NOT NULL AND "価格（円/100g）" > 0
            )
          )
          WHERE "順位" <= 5
          ORDER BY "順位"
"""


def _top5_template() -> str:
    rows = []
    for name, unit in NUTRIENTS:
        rows.append(f"""  - widgets:
      - name: {name} TOP5（100円で摂取できる栄養素量）
        type: table
        col: 12
        sql: |
          {_top5_sql(name, unit)}""")
    return f"""name: 栄養素別 TOP5（100円＆100g当たり）
description: 都道府県×地域でフィルタしたうえで、各栄養素ごとに100円で摂取できる栄養素量（廃棄率考慮済み）のTOP5を表示する。指標は100円で摂取できる栄養素量・100円で摂取できる品目量（可食部）・100gの品目で摂取できる栄養素量の3つで、順位は1つ目で決める
connection: local_duckdb

{_filters_block()}
rows:
{chr(10).join(rows)}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="ダッシュボード定義（全データ表示・栄養素別TOP5）を生成する")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="出力ディレクトリ")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for filename, template in [
        ("all_data.yml", _all_data_template()),
        ("top5.yml", _top5_template()),
    ]:
        out_path = args.out_dir / filename
        out_path.write_text(template, encoding="utf-8")
        print(f"Done! -> {out_path}")


if __name__ == "__main__":
    main()
