"""都道府県×地域×性別ごとに、1日の最安値食料構成を線形計画法 (LP) で計算する。

DAC / Bruin のダッシュボード定義は SQL のみで LP を解けないため、
DuckDB に取り込んだ `preprocess` を計算し、`optimal_*` テーブルとして
同じ DuckDB に追加してから `generate_dashboard.py` で `optimal.yml` を生成する。

使い方:
    uv run python dashboard/build_duckdb.py
    uv run python dashboard/compute_optimal.py [--db FILE] [--preprocess-dir DIR]
    uv run python dashboard/generate_dashboard.py

モデル (変数 x_i = 品目 i を1日に購入するグラム数 (購入重、廃棄前)):
    目的:      min Σ x_i * 価格_i / 100          (1日当たり総額を最小化)
    制約:
      - エネルギー: 下限 <= Σ x_i * エネルギー_i * (1-廃棄率_i/100) / 100 <= 上限
        (日本人の食事摂取基準 2020年、30-49歳、身体活動レベル I〜III の範囲)
      - その他の栄養素 (下表の17種): Σ x_i * 栄養素_i * (1-廃棄率_i/100) / 100 >= 目標量
        (同基準の推奨量 EAI、ないものは目標量 AI。30-49歳)
      - 脂質: エネルギーの 20-30% (9kcal/g)、炭水化物: 50-65% (4kcal/g)
        (同基準のエネルギー比の目標範囲。エネルギーが変数なので
         9*脂質 - 0.20*エネルギー >= 0 等の線形制約で表す)
      - x_i >= 0

栄養素・価格は 100g 当たりの値で、廃棄率を引いた可食部ベースで換算する
(`generate_dashboard.py` の top5 と同じ考え方)。栄養素が欠損 (空欄) の品目は
その栄養素への寄与を 0 とみなす。価格が欠損・0以下の品目は LP の対象外。

対象は最新の `調査年月` のみ。実行不能のグループは落とさず、
`optimal_summary` に「実行不能」として残し、警告を出す
(品目・達成量テーブルには行を作らない)。

推奨量はすべて食事摂取基準 2020年・30-49歳のもの:
    男性: エネルギー 2400-2900kcal、たんぱく質 65g、食物繊維 21g、
          カリウム 3000mg、カルシウム 850mg、マグネシウム 340mg、リン 1000mg、
          鉄 7.5mg、亜鉛 10.5mg、ビタミンA 900μg、ビタミンD 8.5μg、
          ビタミンE 6.5mg、ビタミンB1 1.3mg、ビタミンB2 1.6mg、
          ビタミンB6 1.4mg、ビタミンB12 2.4μg、葉酸 240μg、ビタミンC 100mg
    女性: エネルギー 1900-2350kcal、たんぱく質 50g、食物繊維 18g、
          カリウム 2600mg、カルシウム 650mg、マグネシウム 270mg、リン 800mg、
          鉄 10.5mg、亜鉛 8.0mg、ビタミンA 700μg、ビタミンD 8.5μg、
          ビタミンE 5.0mg、ビタミンB1 1.1mg、ビタミンB2 1.4mg、
          ビタミンB6 1.2mg、ビタミンB12 2.4μg、葉酸 240μg、ビタミンC 85mg
脂質・炭水化物は絶対量ではなくエネルギー比で制約するため、目標表には含めない
(達成量テーブルにはエネルギー比の達成値として出す)。

出力テーブル (DuckDB):
- `optimal_summary`: グループ×性別の最適解サマリ (総額・達成エネルギー・品目数)
- `optimal_items`:    選ばれた品目ごとの必要グラム数・分量の目安（日常単位への
  換算、例: "約1.5本分"）・品目別金額・そのグラム数を摂取したときの
  各栄養素の摂取量（20栄養素、廃棄率考慮済み）
- `optimal_achievements`: 栄養素ごとの目標量と達成量 (検証・表示用)
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb
import numpy as np
from scipy.optimize import linprog

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PREPROCESS_DIR = BASE_DIR / "data" / "preprocess"
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "preprocess.duckdb"

PREPROCESS_FILE = "preprocess.csv"
PRICE_COLUMN = "価格（円/100g）"
WASTE_COLUMN = "廃棄率(%)"

# 性別 -> (エネルギー下限, エネルギー上限, {栄養素名: 目標量})
# 単位は generate_dashboard.py の NUTRIENTS と同じ。
TARGETS: dict[str, tuple[float, float, dict[str, float]]] = {
    "男性": (
        2400.0,
        2900.0,
        {
            "たんぱく質": 65.0, "食物繊維": 21.0, "カリウム": 3000.0,
            "カルシウム": 850.0, "マグネシウム": 340.0, "リン": 1000.0,
            "鉄": 7.5, "亜鉛": 10.5, "ビタミンA": 900.0, "ビタミンD": 8.5,
            "ビタミンE": 6.5, "ビタミンB1": 1.3, "ビタミンB2": 1.6,
            "ビタミンB6": 1.4, "ビタミンB12": 2.4, "葉酸": 240.0,
            "ビタミンC": 100.0,
        },
    ),
    "女性": (
        1900.0,
        2350.0,
        {
            "たんぱく質": 50.0, "食物繊維": 18.0, "カリウム": 2600.0,
            "カルシウム": 650.0, "マグネシウム": 270.0, "リン": 800.0,
            "鉄": 10.5, "亜鉛": 8.0, "ビタミンA": 700.0, "ビタミンD": 8.5,
            "ビタミンE": 5.0, "ビタミンB1": 1.1, "ビタミンB2": 1.4,
            "ビタミンB6": 1.2, "ビタミンB12": 2.4, "葉酸": 240.0,
            "ビタミンC": 85.0,
        },
    ),
}

# (栄養素名, 単位)。generate_dashboard.py の NUTRIENTS と同じ順序・単位。
NUTRIENT_UNITS: list[tuple[str, str]] = [
    ("エネルギー", "kcal"), ("たんぱく質", "g"), ("脂質", "g"),
    ("炭水化物", "g"), ("食物繊維", "g"), ("カリウム", "mg"),
    ("カルシウム", "mg"), ("マグネシウム", "mg"), ("リン", "mg"),
    ("鉄", "mg"), ("亜鉛", "mg"), ("ビタミンA", "μg"),
    ("ビタミンD", "μg"), ("ビタミンE", "mg"), ("ビタミンB1", "mg"),
    ("ビタミンB2", "mg"), ("ビタミンB6", "mg"), ("ビタミンB12", "μg"),
    ("葉酸", "μg"), ("ビタミンC", "mg"),
]
UNIT_BY_NAME = dict(NUTRIENT_UNITS)

FAT_KCAL_PER_G = 9.0
CARB_KCAL_PER_G = 4.0
FAT_RATIO_RANGE = (0.20, 0.30)
CARB_RATIO_RANGE = (0.50, 0.65)

# LP の解でほぼ 0 の品目を落とすしきい値 (g)。コストへの影響は無視できる。
GRAM_EPSILON = 0.1

# 品目名 -> (1単位あたりのグラム数, 単位の呼び名)。「分量の目安」列用。
# グラム数だけでは一般の人が量感を掴みにくいため、バナナなら1本・ご飯なら
# お茶碗1杯のように、日常で使う単位に換算する。単位あたりのグラム数は
# 一般的な単品・1人前の目安であり、厳密な規格ではない。
# 単位は数値の直後にそのまま付けられる形にする（例: "本", "お茶碗", "コップ"）。
# 全体を基準にすると1/4〜1/2程度になるもの（キャベツ・だいこん等）は
# 丸玉・丸根あたりの重さで定義し、フォーマッタ側で分数に落とす。
PORTIONS: dict[str, tuple[float, str]] = {
    "あさり": (30.0, "個"), "あじ": (100.0, "切れ"), "いか": (200.0, "尾"),
    "いわし": (30.0, "尾"), "うるち米": (75.0, "お茶碗"),
    "えのきたけ": (100.0, "パック"), "えび": (15.0, "尾"),
    "かき(貝)": (30.0, "個"), "かつお節": (10.0, "枚"),
    "かぼちゃ": (150.0, "切れ"), "かまぼこ": (30.0, "枚"),
    "きゅうり": (100.0, "本"), "こんにゃく": (100.0, "枚"),
    "こんぶ": (10.0, "枚"), "ごぼう": (150.0, "本"),
    "さけ": (100.0, "切れ"), "さつまいも": (150.0, "個"),
    "さといも": (50.0, "個"), "さば": (100.0, "切れ"),
    "さやいんげん": (100.0, "束"), "さんま": (120.0, "尾"),
    "ししゃも": (20.0, "尾"), "しめじ": (100.0, "パック"),
    "しょうが": (10.0, "片"), "しらす干し": (15.0, "大さじ"),
    "じゃがいも": (150.0, "個"), "そうめん": (50.0, "把"),
    "たい": (100.0, "切れ"), "たこ": (100.0, "切れ"),
    "たまねぎ": (150.0, "個"), "たらこ": (50.0, "杯"),
    "だいこん": (600.0, "本"), "ながいも": (400.0, "本"),
    "なす": (120.0, "個"), "にんじん": (120.0, "本"),
    "ねぎ": (80.0, "本"), "はくさい": (1000.0, "個"),
    "ひじき": (10.0, "袋"), "ぶり": (100.0, "切れ"),
    "ほうれんそう": (200.0, "束"), "ほたて貝": (30.0, "個"),
    "まぐろ": (100.0, "切れ"), "みかん": (80.0, "個"),
    "もやし": (100.0, "パック"), "ゆでうどん": (200.0, "玉"),
    "りんご": (180.0, "個"), "れんこん": (100.0, "切れ"),
    "わかめ": (10.0, "束"),
    "アスパラガス": (100.0, "束"), "アボカド": (150.0, "個"),
    "オレンジ": (180.0, "個"), "キウイフルーツ": (100.0, "個"),
    "キャベツ": (300.0, "玉"), "スパゲッティ": (100.0, "人前"),
    "ソーセージ": (30.0, "本"), "チーズ(国産品)": (20.0, "切れ"),
    "トマト": (150.0, "個"), "ナッツ": (15.0, "大さじ"),
    "ハム": (30.0, "枚"), "バター": (15.0, "大さじ"),
    "バナナ": (120.0, "本"), "パイナップル": (1400.0, "個"),
    "ピーマン": (60.0, "個"), "ブロッコリー": (150.0, "房"),
    "ベーコン": (30.0, "枚"), "ヨーグルト": (100.0, "個"),
    "レタス": (300.0, "玉"), "中華麺": (100.0, "玉"),
    "塩さけ": (100.0, "切れ"), "塩さば": (100.0, "切れ"),
    "小麦粉": (120.0, "カップ"), "干しあじ": (30.0, "尾"),
    "干ししいたけ": (10.0, "個"), "柿": (150.0, "個"),
    "油揚げ": (20.0, "枚"), "煮干し": (10.0, "杯"),
    "牛乳": (200.0, "コップ"), "牛肉(国産品)": (100.0, "切れ"),
    "牛肉(輸入品)": (100.0, "切れ"), "生しいたけ": (100.0, "パック"),
    "納豆": (40.0, "パック"), "豆乳": (200.0, "コップ"),
    "豆腐": (300.0, "丁"), "豚肉(国産品，バラ)": (100.0, "切れ"),
    "豚肉(輸入品，ロース)": (100.0, "切れ"), "食パン": (35.0, "枚"),
    "鶏卵": (50.0, "個"), "鶏肉": (100.0, "切れ"),
}

# 1単位未満のときの分数の言い換え（四捨五入で1/4刻みに丸めた値 -> 文言）。
_FRACTION_WORDS = {0.25: "四分の一", 0.5: "半分", 0.75: "四分の三"}


def describe_portion(name: str, grams: float) -> str:
    """必要グラム数を日常単位の表現に換算する（例: "約1.5本分" / "半分（約0.5本分）"）。

    対応表にない品目はグラム数のまま返す。カウントは1/4刻みに丸める。
    1/8単位未満は分数にすると過大表示になるため「ごく少量（約○g）」にする。
    """
    portion = PORTIONS.get(name)
    if portion is None:
        return f"約{round(grams)}g"
    unit_grams, unit = portion
    if grams / unit_grams < 0.125:
        return f"ごく少量（約{round(grams)}g）"
    count = max(0.25, round(grams / unit_grams * 4) / 4)
    number = f"{count:g}"
    if count < 1:
        return f"{_FRACTION_WORDS[count]}（約{number}{unit}分）"
    return f"約{number}{unit}分"


def _to_float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _effective_per_gram(row: dict, nutrient: str) -> float:
    """1g (購入重) あたりの栄養素量 (可食部ベース)。欠損は 0。"""
    value = _to_float(row.get(nutrient))
    waste = _to_float(row.get(WASTE_COLUMN)) or 0.0
    return 0.0 if value is None else value * (1.0 - waste / 100.0) / 100.0


def _solve(rows: list[dict], energy_min: float, energy_max: float,
           targets: dict[str, float]) -> object | None:
    """HiGHS で LP を解き、linprog の結果を返す (実行不能なら None)。"""
    cost = np.array([_to_float(r[PRICE_COLUMN]) / 100.0 for r in rows])
    # A_ub x <= b_ub で表すため、">= 目標" は符号を反転して入れる。
    a_ub: list[np.ndarray] = []
    b_ub: list[float] = []
    for nutrient, target in targets.items():
        a_ub.append(np.array([-_effective_per_gram(r, nutrient) for r in rows]))
        b_ub.append(-target)
    # エネルギー上限 / 下限
    a_ub.append(np.array([_effective_per_gram(r, "エネルギー") for r in rows]))
    b_ub.append(energy_max)
    a_ub.append(np.array([-_effective_per_gram(r, "エネルギー") for r in rows]))
    b_ub.append(-energy_min)
    # 脂質: 下限比 >= 0.20*E、 上限比 <= 0.30*E (kcal換算)
    energy = np.array([_effective_per_gram(r, "エネルギー") for r in rows])
    fat = np.array([_effective_per_gram(r, "脂質") for r in rows])
    carb = np.array([_effective_per_gram(r, "炭水化物") for r in rows])
    a_ub.append(energy * FAT_RATIO_RANGE[0] - FAT_KCAL_PER_G * fat)
    b_ub.append(0.0)
    a_ub.append(FAT_KCAL_PER_G * fat - energy * FAT_RATIO_RANGE[1])
    b_ub.append(0.0)
    a_ub.append(energy * CARB_RATIO_RANGE[0] - CARB_KCAL_PER_G * carb)
    b_ub.append(0.0)
    a_ub.append(CARB_KCAL_PER_G * carb - energy * CARB_RATIO_RANGE[1])
    b_ub.append(0.0)

    result = linprog(cost, A_ub=np.array(a_ub), b_ub=np.array(b_ub),
                     bounds=(0.0, None), method="highs")
    if result.status != 0 or result.x is None:
        return None
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="都道府県×地域×性別で最安値の1日食料構成をLPで計算し DuckDB に追加する")
    parser.add_argument("--preprocess-dir", type=Path, default=DEFAULT_PREPROCESS_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB ファイル (build_duckdb.py の出力を前提)")
    args = parser.parse_args()

    path = args.preprocess_dir / PREPROCESS_FILE
    if not path.exists():
        raise SystemExit(
            f"前処理 CSV が見つかりません: {path}\n"
            "（先に `uv run python main.py` を実行してください）"
        )
    if not args.db.exists():
        raise SystemExit(
            f"DuckDB が見つかりません: {args.db}\n"
            "（先に `uv run python dashboard/build_duckdb.py` を実行してください）"
        )

    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit(f"前処理 CSV が空です: {path}")

    latest = max(r["調査年月"] for r in rows)
    groups = sorted({
        (r["都道府県"], r["地域"])
        for r in rows if r["調査年月"] == latest
    })

    summary_rows: list[tuple] = []
    item_rows: list[tuple] = []
    achievement_rows: list[tuple] = []
    infeasible: list[str] = []

    for prefecture, region in groups:
        group_rows = [
            r for r in rows
            if r["調査年月"] == latest and r["都道府県"] == prefecture
            and r["地域"] == region
            and (_to_float(r.get(PRICE_COLUMN)) or 0.0) > 0
        ]
        if not group_rows:
            continue
        for sex, (energy_min, energy_max, targets) in TARGETS.items():
            result = _solve(group_rows, energy_min, energy_max, targets)
            if result is None:
                infeasible.append(f"{prefecture} / {region} / {sex}")
                summary_rows.append(
                    (latest, prefecture, region, sex, energy_min, energy_max,
                     None, None, 0, "実行不能")
                )
                continue
            selected = [
                (row, grams) for row, grams in zip(group_rows, result.x)
                if grams > GRAM_EPSILON
            ]
            total_cost = sum(grams * _to_float(r[PRICE_COLUMN]) / 100.0
                             for r, grams in selected)
            achieved = {
                name: sum(_effective_per_gram(r, name) * grams
                          for r, grams in selected)
                for name, _ in NUTRIENT_UNITS
            }
            summary_rows.append(
                (latest, prefecture, region, sex, energy_min, energy_max,
                 achieved["エネルギー"], total_cost, len(selected), "最適解あり")
            )
            for row, grams in selected:
                # 各栄養素の列は「この必要グラム数を摂取したときの摂取量」
                # (可食部ベース)。グラム数は表示用に丸めるが、栄養素は
                # 丸め前のグラム数から計算する。
                item_rows.append(
                    (latest, prefecture, region, sex, row["品目名"],
                     round(grams, 1),
                     describe_portion(row["品目名"], grams),
                     _to_float(row.get(PRICE_COLUMN)),
                     grams * _to_float(row[PRICE_COLUMN]) / 100.0,
                     *(_effective_per_gram(row, name) * grams
                       for name, _ in NUTRIENT_UNITS))
                )
            for name in list(targets) + ["脂質", "炭水化物"]:
                if name in targets:
                    target: float | None = targets[name]
                    unit = UNIT_BY_NAME[name]
                elif name == "脂質":
                    target = FAT_RATIO_RANGE[0] * 100.0  # 達成率の分母は % で扱う
                    unit = "%"
                else:
                    target = CARB_RATIO_RANGE[0] * 100.0
                    unit = "%"
                # 脂質・炭水化物はエネルギー比 (%) で達成量を出す。
                achieved_value = (
                    (FAT_KCAL_PER_G * achieved["脂質"] / achieved["エネルギー"] * 100.0)
                    if name == "脂質"
                    else (CARB_KCAL_PER_G * achieved["炭水化物"] / achieved["エネルギー"] * 100.0)
                    if name == "炭水化物"
                    else achieved[name]
                )
                achievement_rows.append(
                    (latest, prefecture, region, sex, name, unit, target,
                     achieved_value,
                     100.0 * achieved_value / target if target else None)
                )

    con = duckdb.connect(str(args.db))
    try:
        con.execute("DROP TABLE IF EXISTS optimal_summary")
        con.execute("DROP TABLE IF EXISTS optimal_items")
        con.execute("DROP TABLE IF EXISTS optimal_achievements")
        con.execute(
            """
            CREATE TABLE optimal_summary (
                "調査年月" VARCHAR, "都道府県" VARCHAR, "地域" VARCHAR,
                "性別" VARCHAR, "エネルギー下限(kcal)" DOUBLE,
                "エネルギー上限(kcal)" DOUBLE, "達成エネルギー(kcal)" DOUBLE,
                "1日当たり費用(円)" DOUBLE, "品目数" INTEGER, "状態" VARCHAR
            )
            """
        )
        nutrient_cols = ", ".join(
            f'"{name}" DOUBLE' for name, _ in NUTRIENT_UNITS
        )
        con.execute(
            f"""
            CREATE TABLE optimal_items (
                "調査年月" VARCHAR, "都道府県" VARCHAR, "地域" VARCHAR,
                "性別" VARCHAR, "品目名" VARCHAR, "必要グラム数(g)" DOUBLE,
                "分量の目安" VARCHAR,
                "価格（円/100g）" DOUBLE, "品目金額(円)" DOUBLE,
                {nutrient_cols}
            )
            """
        )
        con.execute(
            """
            CREATE TABLE optimal_achievements (
                "調査年月" VARCHAR, "都道府県" VARCHAR, "地域" VARCHAR,
                "性別" VARCHAR, "栄養素" VARCHAR, "単位" VARCHAR,
                "目標量" DOUBLE, "達成量" DOUBLE, "達成率(%)" DOUBLE
            )
            """
        )
        con.executemany(
            'INSERT INTO optimal_summary VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            summary_rows,
        )
        placeholders = ", ".join(
            "?" for _ in range(9 + len(NUTRIENT_UNITS))
        )
        con.executemany(
            f"INSERT INTO optimal_items VALUES ({placeholders})",
            item_rows,
        )
        con.executemany(
            'INSERT INTO optimal_achievements VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            achievement_rows,
        )
    finally:
        con.close()

    print(
        f"Done! 調査年月={latest} グループ={len(groups)} 性別={len(TARGETS)} "
        f"optimal_summary={len(summary_rows)} rows, "
        f"optimal_items={len(item_rows)} rows, "
        f"optimal_achievements={len(achievement_rows)} rows -> {args.db}"
    )
    if infeasible:
        print(f"WARNING: 実行不能なグループ {len(infeasible)} 件: {infeasible}")


if __name__ == "__main__":
    main()
