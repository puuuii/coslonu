"""ダッシュボード定義を生成する。

生成物:
- `dashboards/all_data.yml` — `preprocess` テーブルを全行・全列そのまま表示する
  単一ダッシュボード（都道府県・地域フィルタ付き、デフォルトは東京都・東京都区部）。
- `dashboards/top5.yml` — 都道府県×地域でフィルタしたうえで、各栄養素ごとに
  100円で摂取できる栄養素量（廃棄率考慮済み）の TOP5 を 1 表ずつ表示する。
  20 栄養素 × 1 表 = 20 表。表示は順位・品目名・計 3 つの指標のみで、
  調査年月・都道府県・地域・廃棄率・価格は表示しない（フィルタ・計算の内部では使う）。
- `dashboards/optimal.yml` — `compute_optimal.py` が線形計画法で事前計算した
  `optimal_summary` / `optimal_items` / `optimal_achievements` を表示する。
  都道府県・地域・性別フィルタ付き（デフォルトは東京都・東京都区部・男性）。
  品目表は必要グラム数・分量の目安（日常単位への換算）・品目金額、
  サマリ表は1日当たり総額と達成エネルギー、
  達成量表は栄養素ごとの目標量・達成量・達成率を出す。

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
DEFAULT_SEX = "男性"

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


def _filters_block(source: str = "preprocess", with_sex: bool = False) -> str:
    sex_block = ""
    if with_sex:
        sex_block = f"""  - name: sex
    type: select
    default: {json.dumps(DEFAULT_SEX, ensure_ascii=False)}
    options:
      query: |
        SELECT DISTINCT "性別" FROM optimal_summary
        ORDER BY 1
"""
    return f"""filters:
  - name: prefecture
    type: select
    default: {json.dumps(DEFAULT_PREFECTURE, ensure_ascii=False)}
    options:
      query: |
        SELECT '{ALL}' AS "都道府県"
        UNION ALL
        SELECT DISTINCT "都道府県" FROM {source}
        ORDER BY 1
  - name: region
    type: select
    default: {json.dumps(DEFAULT_REGION, ensure_ascii=False)}
    options:
      query: |
        SELECT '{ALL}' AS "地域"
        UNION ALL
        SELECT DISTINCT "地域" FROM {source}
        WHERE '{{{{ filters.prefecture }}}}' = '{ALL}' OR "都道府県" = '{{{{ filters.prefecture }}}}'
        ORDER BY 1
{sex_block}"""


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


def _optimal_template() -> str:
    # 性別フィルタは All を持たない (男性 / 女性のみ) ため、等値条件で絞る。
    sex_condition = '"性別" = \'{{ filters.sex }}\''
    # 廃棄率は表示しない。列順は品目名・必要グラム数・分量の目安・価格・
    # 品目金額のあとに各栄養素。分量の目安は必要グラム数を日常単位
    # （1本・お茶碗1杯等）に換算したもの (compute_optimal.py が
    # optimal_items に格納済み)。各栄養素の列も「その必要グラム数を
    # 摂取したときの摂取量」。末尾の合計行はフィルタ後の全品目の合計
    # (品目名は「合計」、価格（円/100g）・分量の目安は合計が意味を
    # 持たないため空欄にする)。
    _detail_cols = ",\n            ".join(
        ['"品目名"', 'ROUND("必要グラム数(g)", 1) AS "必要グラム数(g)"',
         '"分量の目安"',
         'ROUND("価格（円/100g）", 1) AS "価格（円/100g）"',
         'ROUND("品目金額(円)", 0) AS "品目金額(円)"']
        + [f'ROUND("{name}", 2) AS "{name}"' for name, _ in NUTRIENTS]
    )
    _total_cols = ",\n            ".join(
        ["'合計'", 'ROUND(SUM("必要グラム数(g)"), 1) AS "必要グラム数(g)"',
         'CAST(NULL AS VARCHAR) AS "分量の目安"',
         'CAST(NULL AS DOUBLE) AS "価格（円/100g）"',
         'ROUND(SUM("品目金額(円)"), 0) AS "品目金額(円)"']
        + [f'ROUND(SUM("{name}"), 2) AS "{name}"' for name, _ in NUTRIENTS]
    )
    # UNION の ORDER BY は式を扱えない (DuckDB) ため、UNION を内包して外側で並べる。
    items_sql = f"""SELECT * FROM (
          SELECT
            {_detail_cols}
          FROM optimal_items
          WHERE {FILTER_CONDITION} AND {sex_condition}
          UNION ALL
          SELECT
            {_total_cols}
          FROM optimal_items
          WHERE {FILTER_CONDITION} AND {sex_condition}
          HAVING COUNT(*) > 0
          )
          ORDER BY CASE WHEN "品目名" = '合計' THEN 1 ELSE 0 END,
                   "品目金額(円)" DESC, "品目名" """
    achievements_sql = f"""SELECT
            "栄養素", "単位",
            ROUND("目標量", 2) AS "目標量",
            ROUND("達成量", 2) AS "達成量",
            ROUND("達成率(%)", 1) AS "達成率(%)"
          FROM optimal_achievements
          WHERE {FILTER_CONDITION} AND {sex_condition}
          ORDER BY CASE "栄養素"
            WHEN 'たんぱく質' THEN 1 WHEN '食物繊維' THEN 2 WHEN 'カリウム' THEN 3
            WHEN 'カルシウム' THEN 4 WHEN 'マグネシウム' THEN 5 WHEN 'リン' THEN 6
            WHEN '鉄' THEN 7 WHEN '亜鉛' THEN 8 WHEN 'ビタミンA' THEN 9
            WHEN 'ビタミンD' THEN 10 WHEN 'ビタミンE' THEN 11 WHEN 'ビタミンB1' THEN 12
            WHEN 'ビタミンB2' THEN 13 WHEN 'ビタミンB6' THEN 14 WHEN 'ビタミンB12' THEN 15
            WHEN '葉酸' THEN 16 WHEN 'ビタミンC' THEN 17 WHEN '脂質' THEN 18
            ELSE 19 END"""
    return f"""name: 最安値の1日食料構成（線形計画法）
description: 都道府県×地域×性別ごとに、エネルギーを食事摂取基準2020年（30-49歳、身体活動レベルI〜III）の範囲内に抑え、他の栄養素の1日目標量を満たす中で1日当たり総額が最小になる品目と必要グラム数を線形計画法で計算したもの（compute_optimal.py が事前計算し optimal_* テーブルに格納）。脂質・炭水化物はエネルギー比の目標範囲で制約。デフォルトは東京都・東京都区部・男性
connection: local_duckdb

{_filters_block(source='optimal_summary', with_sex=True)}rows:
  - widgets:
      - name: 選ばれた品目と必要グラム数
        type: table
        col: 12
        sql: |
          {items_sql}
  - widgets:
      - name: 栄養素の目標量と達成量
        type: table
        col: 12
        sql: |
          {achievements_sql}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="ダッシュボード定義（全データ表示・栄養素別TOP5・最安値LP）を生成する")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="出力ディレクトリ")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for filename, template in [
        ("all_data.yml", _all_data_template()),
        ("top5.yml", _top5_template()),
        ("optimal.yml", _optimal_template()),
    ]:
        out_path = args.out_dir / filename
        out_path.write_text(template, encoding="utf-8")
        print(f"Done! -> {out_path}")


if __name__ == "__main__":
    main()
