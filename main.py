"""地域ごと × 栄養素ごとの「100円当たり栄養価」TOP5ランキングCSV生成MVP。

データソース（いずれも無料・登録不要）:
1. 総務省「小売物価統計調査（動向編）」主要品目の都市別小売価格（e-Stat 公開Excel）
   - 最新月を自動検出して取得（月次更新）
2. 文部科学省「日本食品標準成分表（八訂）増補2023年」本表（Excel）

使い方:
    uv run python main.py
    uv run python main.py --refresh   # キャッシュを無視して再取得
"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from urllib.parse import urljoin

import openpyxl
import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
MAPPING_PATH = BASE_DIR / "mapping.csv"

MEXT_PAGE_URL = "https://www.mext.go.jp/a_menu/syokuhinseibun/mext_00001.html"
ESTAT_LIST_URL = (
    "https://www.e-stat.go.jp/stat-search/files"
    "?page=1&layout=datalist&cycle=1&toukei=00200571&tstat=000000680001&tclass1val=0"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

# ランキング対象の栄養素: (成分識別子INFOODSタグ, 表示名, 単位)
NUTRIENTS: list[tuple[str, str, str]] = [
    ("ENERC_KCAL", "エネルギー", "kcal"),
    ("PROT-", "たんぱく質", "g"),
    ("FAT-", "脂質", "g"),
    ("CHOCDF-", "炭水化物", "g"),
    ("FIB-", "食物繊維", "g"),
    ("K", "カリウム", "mg"),
    ("CA", "カルシウム", "mg"),
    ("MG", "マグネシウム", "mg"),
    ("P", "リン", "mg"),
    ("FE", "鉄", "mg"),
    ("ZN", "亜鉛", "mg"),
    ("VITA_RAE", "ビタミンA", "μg"),
    ("VITD", "ビタミンD", "μg"),
    ("TOCPHA", "ビタミンE", "mg"),
    ("THIA", "ビタミンB1", "mg"),
    ("RIBF", "ビタミンB2", "mg"),
    ("VITB6A", "ビタミンB6", "mg"),
    ("VITB12", "ビタミンB12", "μg"),
    ("FOL", "葉酸", "μg"),
    ("VITC", "ビタミンC", "mg"),
]

TOP_N = 5
PER_YEN = 100.0


def fetch_mext_excel(session: requests.Session, refresh: bool) -> Path:
    """文部科学省から最新の食品成分表（第2章本表相当の表全体Excel）を取得する。"""
    cache_path = DATA_DIR / "mext_honhyo.xlsx"
    if cache_path.exists() and not refresh:
        return cache_path

    r = session.get(MEXT_PAGE_URL, timeout=30)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or "utf-8"
    soup = BeautifulSoup(r.text, "html.parser")

    # 「第2章（データ）」(表全体を含む最大サイズのxlsx) を選択
    target_url = None
    for a in soup.find_all("a", href=True):
        txt = " ".join(a.get_text().split())
        href = a["href"]
        if href.lower().endswith(".xlsx") and "第2章（データ）" in txt:
            target_url = urljoin(r.url, href)
            break
    if not target_url:
        raise RuntimeError("文部科学省ページから食品成分表 Excel のリンクが見つかりませんでした。")

    xr = session.get(target_url, timeout=60)
    xr.raise_for_status()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(xr.content)
    print(f"Downloaded MEXT: {target_url} ({len(xr.content):,} bytes)")
    return cache_path


def find_latest_estat_food_excel_url(session: requests.Session) -> tuple[str, str]:
    """e-Stat 小売物価統計調査（動向編）から最新月の食品価格Excel URLを取得する。"""
    r = session.get(ESTAT_LIST_URL, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    # ページ内の各月リンク (year=YYYY0&month=XXXXXXXX, 末尾2桁が01..12) を新しい順に並べる
    month_links: list[tuple[int, int, str]] = []
    for a in soup.find_all("a", href=True):
        href = urljoin(r.url, a["href"])
        if "tstat=000000680001" not in href:
            continue
        my = re.search(r"year=(\d{4})0(?:&|$)", href)
        mm = re.search(r"month=\d{6}(\d{2})(?:&|$)", href)
        if my and mm:
            month_links.append((int(my.group(1)), int(mm.group(1)), href))

    month_links = sorted(set(month_links), reverse=True)
    if not month_links:
        raise RuntimeError("e-Stat ページから月次リンクが見つかりませんでした。")

    # 最新月から順に確認し、食品表(1001 うるち米〜)が存在する最新月を採用（最大6か月分まで探索）
    for _year, _month, month_url in month_links[:6]:
        mr = session.get(month_url, timeout=30)
        mr.raise_for_status()
        msoup = BeautifulSoup(mr.text, "html.parser")
        hit = _extract_food_excel_from_articles(msoup, mr.url)
        if hit:
            return hit

    raise RuntimeError("e-Stat から「主要品目の都市別小売価格（1001 うるち米〜）」Excel が見つかりませんでした。")


def _extract_food_excel_from_articles(soup: BeautifulSoup, base_url: str) -> tuple[str, str] | None:
    """ページ内の article 要素から『主要品目の都市別小売価格』『1001』を含む通常EXCELリンクを抽出。"""
    for art in soup.select("article"):
        txt = " ".join(art.get_text().split())
        if "主要品目の都市別小売価格" in txt and "1001" in txt:
            m_ym = re.search(r"(\d{4}年\d{1,2}月)", txt)
            ym_label = m_ym.group(1) if m_ym else "unknown"
            for a in art.find_all("a", href=True):
                label = " ".join(a.get_text().split())
                href = a["href"]
                if "file-download" in href and "fileKind=0" in href and "閲覧用" not in label:
                    return ym_label, urljoin(base_url, href)
    return None


def fetch_estat_excel(session: requests.Session, refresh: bool) -> tuple[Path, str]:
    """e-Stat 小売物価統計調査の最新月食品価格 Excel を取得する。"""
    cache_path = DATA_DIR / "estat_retail_latest.xlsx"
    meta_path = DATA_DIR / "estat_retail_latest.meta"
    if cache_path.exists() and meta_path.exists() and not refresh:
        return cache_path, meta_path.read_text(encoding="utf-8").strip()

    ym_label, excel_url = find_latest_estat_food_excel_url(session)
    xr = session.get(excel_url, timeout=60)
    xr.raise_for_status()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(xr.content)
    meta_path.write_text(ym_label, encoding="utf-8")
    print(f"Downloaded e-Stat ({ym_label}): {excel_url} ({len(xr.content):,} bytes)")
    return cache_path, ym_label


def to_float(value: object) -> float | None:
    """食品成分表・価格表のセル文字列を数値化する。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    s = re.sub(r"[()†*,\s]", "", s)
    if s in ("", "-", "−", "…", "...", "Tr", "Y"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_mapping(path: Path) -> dict[str, dict[str, str | float]]:
    mapping: dict[str, dict[str, str | float]] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            code = row["item_code"].strip()
            mapping[code] = {
                "item_name": row["item_name"].strip(),
                "unit_label": row["unit_label"].strip(),
                "unit_grams": float(row["unit_grams"]),
                "food_id": row["food_id"].strip(),
                "food_name_note": row["food_name_note"].strip(),
            }
    return mapping


def load_mext_nutrients(path: Path, needed_food_ids: set[str]) -> dict[str, dict[str, float | str]]:
    """日本食品標準成分表（表全体シート）から必要food_idの廃棄率と対象栄養素を読み込む。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["表全体"]
    rows = ws.iter_rows(values_only=True)

    tag_row = None
    for idx, row in enumerate(rows):
        if idx == 11:
            tag_row = [str(c).strip() if c is not None else "" for c in row]
            break
    if not tag_row:
        wb.close()
        raise RuntimeError("食品成分表の成分識別子行（12行目）が読み取れませんでした。")

    col_index: dict[str, int] = {tag: i for i, tag in enumerate(tag_row) if tag}
    required_tags = ["REFUSE"] + [t for t, _, _ in NUTRIENTS]
    missing = [t for t in required_tags if t not in col_index]
    if missing:
        wb.close()
        raise RuntimeError(f"食品成分表に必要な成分識別子が見つかりません: {missing}")

    foods: dict[str, dict[str, float | str]] = {}
    for row in rows:
        if not row or len(row) < 5 or row[1] is None:
            continue
        food_id = str(row[1]).strip()
        if food_id not in needed_food_ids:
            continue
        refuse = to_float(row[col_index["REFUSE"]]) or 0.0
        entry: dict[str, float | str] = {
            "food_name": str(row[3]).strip() if row[3] is not None else "",
            "REFUSE": refuse,
        }
        for tag, _, _ in NUTRIENTS:
            val = to_float(row[col_index[tag]])
            entry[tag] = val if val is not None else 0.0
        foods[food_id] = entry

    wb.close()

    unmatched = sorted(needed_food_ids - set(foods.keys()))
    if unmatched:
        print(f"[WARN] 成分表に存在しない food_id: {unmatched}")
    return foods


def load_estat_prices(path: Path, mapping: dict[str, dict[str, str | float]]) -> tuple[str, list[str], dict[str, dict[str, float]]]:
    """e-Stat 小売物価統計調査Excelから (対象年月, 都市リスト, {都市: {品目コード: 価格}}) を抽出。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    header = rows[10]
    city_cols: list[tuple[int, str]] = []
    for i in range(15, len(header)):
        name = str(header[i]).strip() if header[i] is not None else ""
        if name:
            city_cols.append((i, name))

    ym = ""
    prices_by_city: dict[str, dict[str, float]] = {city: {} for _, city in city_cols}

    for row in rows[11:]:
        if len(row) <= 15 or row[9] is None:
            continue
        code = str(row[9]).strip()
        if code not in mapping:
            continue
        if not ym and row[8] is not None:
            ym = str(row[8]).strip()
        for col_i, city in city_cols:
            if col_i >= len(row):
                continue
            price = to_float(row[col_i])
            if price is not None and price > 0:
                prices_by_city[city][code] = price

    cities = [city for _, city in city_cols]
    return ym, cities, prices_by_city


def build_top5_csv(
    ym: str,
    cities: list[str],
    prices_by_city: dict[str, dict[str, float]],
    mapping: dict[str, dict[str, str | float]],
    foods: dict[str, dict[str, float | str]],
    out_path: Path,
) -> int:
    """全都市 × 全栄養素の100円当たり栄養価TOP5をCSVに出力する。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "survey_month",
        "region",
        "nutrient_key",
        "nutrient_name",
        "nutrient_unit",
        "rank",
        "item_code",
        "item_name",
        "price_yen",
        "price_unit",
        "unit_grams",
        "refuse_pct",
        "edible_g_per_100yen",
        "amount_per_100yen",
        "mext_food_id",
        "mext_food_name",
    ]
    rows_written = 0
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for city in cities:
            city_prices = prices_by_city.get(city, {})
            if not city_prices:
                continue

            for n_key, n_name, n_unit in NUTRIENTS:
                scored = []
                for code, price in city_prices.items():
                    meta = mapping[code]
                    food_id = str(meta["food_id"])
                    food = foods.get(food_id)
                    if not food:
                        continue
                    unit_grams = float(meta["unit_grams"])
                    refuse_pct = float(food["REFUSE"])
                    nutrient_per_100g = float(food[n_key])
                    if nutrient_per_100g <= 0:
                        continue

                    edible_g_per_100yen = (PER_YEN / price) * unit_grams * (1.0 - refuse_pct / 100.0)
                    amount_per_100yen = nutrient_per_100g * (edible_g_per_100yen / 100.0)
                    scored.append(
                        (
                            amount_per_100yen,
                            code,
                            meta,
                            price,
                            refuse_pct,
                            edible_g_per_100yen,
                            food_id,
                            str(food["food_name"]),
                        )
                    )

                scored.sort(key=lambda x: x[0], reverse=True)
                for rank, (amount, code, meta, price, refuse_pct, edible_g, food_id, mext_name) in enumerate(
                    scored[:TOP_N], start=1
                ):
                    writer.writerow(
                        {
                            "survey_month": ym,
                            "region": city,
                            "nutrient_key": n_key,
                            "nutrient_name": n_name,
                            "nutrient_unit": n_unit,
                            "rank": rank,
                            "item_code": code,
                            "item_name": meta["item_name"],
                            "price_yen": round(price, 1),
                            "price_unit": meta["unit_label"],
                            "unit_grams": meta["unit_grams"],
                            "refuse_pct": refuse_pct,
                            "edible_g_per_100yen": round(edible_g, 1),
                            "amount_per_100yen": round(amount, 3),
                            "mext_food_id": food_id,
                            "mext_food_name": mext_name,
                        }
                    )
                    rows_written += 1

    return rows_written


def main() -> None:
    parser = argparse.ArgumentParser(description="地域別×栄養素別 100円当たり栄養価 TOP5 CSV 生成")
    parser.add_argument("--refresh", action="store_true", help="キャッシュを使わず最新データを再取得")
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR / "ranking_top5.csv", help="出力CSVパス")
    args = parser.parse_args()

    mapping = load_mapping(MAPPING_PATH)
    needed_food_ids = {str(v["food_id"]) for v in mapping.values()}

    with requests.Session() as session:
        session.headers.update(HEADERS)
        mext_path = fetch_mext_excel(session, refresh=args.refresh)
        estat_path, ym_label = fetch_estat_excel(session, refresh=args.refresh)

    foods = load_mext_nutrients(mext_path, needed_food_ids)
    ym, cities, prices_by_city = load_estat_prices(estat_path, mapping)
    survey_month = ym or ym_label

    rows_written = build_top5_csv(
        ym=survey_month,
        cities=cities,
        prices_by_city=prices_by_city,
        mapping=mapping,
        foods=foods,
        out_path=args.out,
    )
    print(f"Done! {survey_month} | {len(cities)} regions x {len(NUTRIENTS)} nutrients x TOP{TOP_N} -> {rows_written} rows")
    print(f"Output: {args.out}")


if __name__ == "__main__":
    main()
