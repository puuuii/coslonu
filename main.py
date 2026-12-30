"""地域ごと × 栄養素ごとの「100円当たり栄養価」TOP5ランキングCSV生成MVP。

データソース（いずれも無料・登録不要）:
1. 総務省「小売物価統計調査（動向編）」主要品目の都市別小売価格（e-Stat 公開Excel）
   - 最新月を自動検出して取得（月次更新）
2. 文部科学省「日本食品標準成分表（八訂）増補2023年」本表（Excel）

処理の流れ:
    1. raw取り込み: e-Stat / 文部科学省の Excel を data/raw/ に保存する
    2. 前処理: raw を結合し data/preprocess/preprocess.csv ひとつに保存する
    3. ランキング: data/preprocess/preprocess.csv を読み直して output/ranking_top5.csv を作る

使い方:
    uv run python main.py
    uv run python main.py --refresh          # キャッシュを無視して再取得
    uv run python main.py --preprocess-only # raw取り込み＋前処理まで（ランキングを作らない）
    uv run python main.py --from-preprocess # 前処理CSVだけからランキングを作り直す（取得しない）
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import openpyxl
import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
# ダウンロードした原本 Excel はここにハッシュ付きの不変ファイルとして残す。
# 同じファイル名で上書きしないため、--refresh しても過去月の原本が消えない。
RAW_DIR = DATA_DIR / "raw"
PREPROCESS_DIR = DATA_DIR / "preprocess"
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

# 都道府県コード（JIS X 0401 先頭2桁）-> 都道府県名。
# e-Stat Excel の「地域コード」行から都市ごとの都道府県を導出するために使う。
PREFECTURES: dict[str, str] = {
    "01": "北海道", "02": "青森県", "03": "岩手県", "04": "宮城県", "05": "秋田県",
    "06": "山形県", "07": "福島県", "08": "茨城県", "09": "栃木県", "10": "群馬県",
    "11": "埼玉県", "12": "千葉県", "13": "東京都", "14": "神奈川県", "15": "新潟県",
    "16": "富山県", "17": "石川県", "18": "福井県", "19": "山梨県", "20": "長野県",
    "21": "岐阜県", "22": "静岡県", "23": "愛知県", "24": "三重県", "25": "滋賀県",
    "26": "京都府", "27": "大阪府", "28": "兵庫県", "29": "奈良県", "30": "和歌山県",
    "31": "鳥取県", "32": "島根県", "33": "岡山県", "34": "広島県", "35": "山口県",
    "36": "徳島県", "37": "香川県", "38": "愛媛県", "39": "高知県", "40": "福岡県",
    "41": "佐賀県", "42": "長崎県", "43": "熊本県", "44": "大分県", "45": "宮崎県",
    "46": "鹿児島県", "47": "沖縄県",
}

# 前処理CSVの廃棄率列名（旧 refuse_pct）。栄養素列も NUTRIENTS の日本語名を使う。
REFUSE_COLUMN = "廃棄率(%)"


def to_yyyymm(value: object) -> str:
    """'2026年11月' / '202611' / '2026-11' / '2026110' 等を '202611' に正規化する。"""
    if value is None:
        return ""
    s = str(value).strip()
    m = re.match(r"(\d{4})[^\d](\d{1,2})", s)
    if m:
        return f"{m.group(1)}{int(m.group(2)):02d}"
    m = re.match(r"(\d{4})(\d{2})", s)
    return m.group(1) + m.group(2) if m else ""


def _sidecar_path(raw_path: Path) -> Path:
    return raw_path.with_suffix(".meta.json")


def _load_sidecar(raw_path: Path) -> dict:
    try:
        return json.loads(_sidecar_path(raw_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_raw(content: bytes, stem: str, source_url: str, extra: dict | None = None) -> Path:
    """ダウンロード内容を `data/raw/{stem}_{sha256[:12]}.xlsx` に不変ファイルとして保存する。

    既に同じ内容（同じハッシュ）のファイルがあれば再利用し、書き換えない。
    隣に同名の `.meta.json`（出所URL・取得日時・SHA256・サイズ）を残す。
    """
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    dest = RAW_DIR / f"{stem}_{digest[:12]}.xlsx"
    if not dest.exists():
        tmp = RAW_DIR / f".{dest.name}.tmp"
        tmp.write_bytes(content)
        tmp.replace(dest)
    meta_path = _sidecar_path(dest)
    if not meta_path.exists():
        meta = {
            "source_url": source_url,
            "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "sha256": digest,
            "size_bytes": len(content),
            **(extra or {}),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def _latest_raw(prefix: str) -> Path | None:
    """prefix で始まる原本のうち、取得日時が最も新しいものを返す（無ければ None）。"""
    candidates = sorted(RAW_DIR.glob(f"{prefix}_*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True) if RAW_DIR.exists() else []
    if not candidates:
        return None
    # メタ情報の fetched_at があればそれを優先し、無ければ mtime 順（candidates[0]）
    def fetched_at(p: Path) -> str:
        return str(_load_sidecar(p).get("fetched_at", ""))
    return max(candidates, key=fetched_at) if any(fetched_at(p) for p in candidates) else candidates[0]


def fetch_mext_excel(session: requests.Session, refresh: bool) -> Path:
    """文部科学省から最新の食品成分表（第2章本表相当の表全体Excel）を取得する。"""
    if not refresh:
        existing = _latest_raw("mext_honhyo")
        if existing is not None:
            print(f"Using archived MEXT: {existing}")
            return existing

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
    path = _save_raw(xr.content, "mext_honhyo", target_url)
    print(f"Downloaded MEXT: {target_url} ({len(xr.content):,} bytes) -> {path}")
    return path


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
    if not refresh:
        existing = _latest_raw("estat_retail")
        if existing is not None:
            ym_label = str(_load_sidecar(existing).get("ym_label", "")).strip()
            print(f"Using archived e-Stat: {existing} ({ym_label or '年月不明'})")
            return existing, ym_label

    ym_label, excel_url = find_latest_estat_food_excel_url(session)
    xr = session.get(excel_url, timeout=60)
    xr.raise_for_status()
    # ファイル名に対象年月を入れ、過去月と区別して残す（例: estat_retail_202512_<hash>.xlsx）
    ym_match = re.search(r"(\d{4})年(\d{1,2})月", ym_label)
    stem = f"estat_retail_{ym_match.group(1)}{int(ym_match.group(2)):02d}" if ym_match else "estat_retail"
    path = _save_raw(xr.content, stem, excel_url, extra={"ym_label": ym_label})
    print(f"Downloaded e-Stat ({ym_label}): {excel_url} ({len(xr.content):,} bytes) -> {path}")
    return path, ym_label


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
                "price_unit": row["unit_label"].strip(),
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

    foods: dict[str, dict[str, float | str | None]] = {}
    for row in rows:
        if not row or len(row) < 5 or row[1] is None:
            continue
        food_id = str(row[1]).strip()
        if food_id not in needed_food_ids:
            continue
        # 欠損（Tr / - 等）は 0.0 に置き換えず None のまま残す（CSV では空欄=null）。
        entry: dict[str, float | str | None] = {
            "food_name": str(row[3]).strip() if row[3] is not None else None,
            "REFUSE": to_float(row[col_index["REFUSE"]]),
        }
        for tag, _, _ in NUTRIENTS:
            entry[tag] = to_float(row[col_index[tag]])
        foods[food_id] = entry

    wb.close()

    unmatched = sorted(needed_food_ids - set(foods.keys()))
    if unmatched:
        print(f"[WARN] 成分表に存在しない food_id: {unmatched}")
    return foods


def load_estat_prices(path: Path, mapping: dict[str, dict[str, str | float]]) -> tuple[str, list[str], dict[str, dict[str, float]], dict[str, str | None]]:
    """e-Stat 小売物価統計調査Excelから (対象年月yyyymm, 都市リスト, {都市: {品目コード: 価格}}, {都市: 都道府県名}) を抽出。

    都道府県は 10行目のヘッダー行の上に置かれた「地域コード」行（9行目）から取る。
    地域コードの先頭2桁が都道府県コード（JIS X 0401）なので PREFECTURES で変換する。
    """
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

    prefecture_by_city: dict[str, str | None] = {}
    code_row = rows[9] if len(rows) > 9 else []
    for col_i, city in city_cols:
        code = str(code_row[col_i]).strip() if col_i < len(code_row) and code_row[col_i] is not None else ""
        prefecture_by_city[city] = PREFECTURES.get(code[:2]) if len(code) >= 2 else None

    ym = ""
    prices_by_city: dict[str, dict[str, float]] = {city: {} for _, city in city_cols}

    for row in rows[11:]:
        if len(row) <= 15 or row[9] is None:
            continue
        code = str(row[9]).strip()
        if code not in mapping:
            continue
        if not ym and row[8] is not None:
            ym = to_yyyymm(row[8])
        for col_i, city in city_cols:
            if col_i >= len(row):
                continue
            price = to_float(row[col_i])
            if price is not None and price > 0:
                prices_by_city[city][code] = price

    cities = [city for _, city in city_cols]
    return ym, cities, prices_by_city, prefecture_by_city


# ---------------------------------------------------------------------------
# 前処理レイヤー: raw Excel -> data/preprocess/preprocess.csv（単一ファイル）
# 列: survey_month(yyyymm), prefecture, region, food_name, item_name,
#     food_name_note, 廃棄率(%), 栄養素20列（日本語名・100g当たり）、
#     price_unit, unit_grams, price_yen
# 欠損値は空欄（null）で書き出す。food_id / item_code は統合時に落とすため、
# ランキングはこの行をそのまま使って計算する。
# ---------------------------------------------------------------------------

PREPROCESS_PATH_NAME = "preprocess.csv"
# 旧3分割版のファイル名。統合版を書く際に残置を防ぐため削除する。
_LEGACY_PREPROCESS_NAMES = ("dim_food_nutrients.csv", "dim_item_mapping.csv", "fact_item_prices.csv")


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def write_preprocess(
    mext_path: Path,
    estat_path: Path,
    mapping: dict[str, dict[str, str | float]],
    preprocess_dir: Path = PREPROCESS_DIR,
    ym_label: str = "",
) -> Path:
    """raw Excel を読み、価格・品目マッピング・栄養素を結合した単一の
    前処理 CSV `preprocess_dir/preprocess.csv` を書き出す。

    mapping に無い品目・価格が無い/0以下の価格は入れない。
    成分表に無い food_id は food_name・栄養素・廃棄率を null（空欄）にする。
    欠損値は 0.0 に置き換えず None のままにする（_write_csv が空欄にする）。
    """
    needed_food_ids = {str(v["food_id"]) for v in mapping.values()}
    foods = load_mext_nutrients(mext_path, needed_food_ids)
    ym, cities, prices_by_city, prefecture_by_city = load_estat_prices(estat_path, mapping)
    survey_month = ym or to_yyyymm(ym_label)
    if not survey_month:
        raise RuntimeError("前処理: 対象年月を特定できませんでした（e-Stat の年月行と sidecar の ym_label が両方空です）。")

    nutrient_names = [name for _, name, _ in NUTRIENTS]
    rows = []
    for city in cities:
        for code, price in prices_by_city.get(city, {}).items():
            meta = mapping[code]
            food = foods.get(str(meta["food_id"]))
            rows.append(
                {
                    "survey_month": survey_month,
                    "prefecture": prefecture_by_city.get(city),
                    "region": city,
                    "food_name": food.get("food_name") if food else None,
                    "item_name": meta["item_name"],
                    "food_name_note": meta["food_name_note"],
                    REFUSE_COLUMN: food.get("REFUSE") if food else None,
                    **{name: (food.get(tag) if food else None) for tag, name, _ in NUTRIENTS},
                    "price_unit": meta["price_unit"],
                    "unit_grams": float(meta["unit_grams"]),
                    "price_yen": price,
                }
            )

    fieldnames = [
        "survey_month", "prefecture", "region", "food_name", "item_name",
        "food_name_note", REFUSE_COLUMN, *nutrient_names,
        "price_unit", "unit_grams", "price_yen",
    ]
    for legacy in _LEGACY_PREPROCESS_NAMES:
        (preprocess_dir / legacy).unlink(missing_ok=True)
    path = preprocess_dir / PREPROCESS_PATH_NAME
    print(f"Preprocess: {path} ({_write_csv(path, fieldnames, rows)} rows) [{survey_month}]")
    return path


def _csv_float(value: object) -> float | None:
    """CSV の空欄（null）を None、それ以外は float にする。"""
    if value is None or str(value).strip() == "":
        return None
    return float(str(value))


def read_preprocess(preprocess_dir: Path = PREPROCESS_DIR) -> list[dict]:
    """統合済み前処理CSV（preprocess.csv）を読み、行のリストとして返す。

    栄養素は日本語列名から INFOODS タグへ戻し、欠損（空欄）は None のまま保持する。
    各行は survey_month, prefecture, region, food_name, item_name, food_name_note,
    REFUSE, 栄養素タグ..., price_unit, unit_grams, price_yen を持つ。
    """
    path = preprocess_dir / PREPROCESS_PATH_NAME
    if not path.exists():
        raise FileNotFoundError(f"前処理CSVがありません: {path}（先に `uv run python main.py` か `--preprocess-only` で生成してください）")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        missing = [name for _, name, _ in NUTRIENTS if name not in fieldnames]
        if REFUSE_COLUMN not in fieldnames or missing:
            raise RuntimeError(f"{path} に必要な列がありません: {[REFUSE_COLUMN, *missing]}")
        rows = [
            {
                "survey_month": row["survey_month"],
                "prefecture": row.get("prefecture") or None,
                "region": row["region"],
                "food_name": row.get("food_name") or None,
                "item_name": row["item_name"],
                "food_name_note": row.get("food_name_note") or "",
                "REFUSE": _csv_float(row.get(REFUSE_COLUMN)),
                **{tag: _csv_float(row.get(name)) for tag, name, _ in NUTRIENTS},
                "price_unit": row["price_unit"],
                "unit_grams": _csv_float(row["unit_grams"]),
                "price_yen": _csv_float(row["price_yen"]),
            }
            for row in reader
        ]
    if not rows:
        raise RuntimeError(f"{path} が空です。")
    return rows


def build_top5_csv(rows: list[dict], out_path: Path) -> int:
    """前処理CSVの行から全都市 × 全栄養素の100円当たり栄養価TOP5をCSVに出力する。

    栄養素が null / 0以下の行は対象外。廃棄率が null の行は廃棄率0として計算する
    （前処理CSVでは null のまま保持）。
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "survey_month", "prefecture", "region", "nutrient_key", "nutrient_name",
        "nutrient_unit", "rank", "item_name", "price_yen", "price_unit",
        "unit_grams", "refuse_pct", "edible_g_per_100yen", "amount_per_100yen",
        "mext_food_name",
    ]
    rows_by_region: dict[str, list[dict]] = {}
    for row in rows:
        rows_by_region.setdefault(row["region"], []).append(row)
    rows_written = 0
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for city, city_rows in rows_by_region.items():
            for n_key, n_name, n_unit in NUTRIENTS:
                scored = []
                for row in city_rows:
                    nutrient_per_100g = row.get(n_key)
                    price = row.get("price_yen")
                    unit_grams = row.get("unit_grams")
                    if nutrient_per_100g is None or nutrient_per_100g <= 0 or not price or not unit_grams:
                        continue
                    refuse_pct = row.get("REFUSE") or 0.0
                    edible_g_per_100yen = (PER_YEN / price) * unit_grams * (1.0 - refuse_pct / 100.0)
                    amount_per_100yen = nutrient_per_100g * (edible_g_per_100yen / 100.0)
                    scored.append((amount_per_100yen, row, refuse_pct, edible_g_per_100yen))
                scored.sort(key=lambda x: x[0], reverse=True)
                for rank, (amount, row, refuse_pct, edible_g) in enumerate(scored[:TOP_N], start=1):
                    writer.writerow(
                        {
                            "survey_month": row["survey_month"],
                            "prefecture": row["prefecture"],
                            "region": city,
                            "nutrient_key": n_key,
                            "nutrient_name": n_name,
                            "nutrient_unit": n_unit,
                            "rank": rank,
                            "item_name": row["item_name"],
                            "price_yen": round(row["price_yen"], 1),
                            "price_unit": row["price_unit"],
                            "unit_grams": row["unit_grams"],
                            "refuse_pct": refuse_pct,
                            "edible_g_per_100yen": round(edible_g, 1),
                            "amount_per_100yen": round(amount, 3),
                            "mext_food_name": row["food_name"],
                        }
                    )
                    rows_written += 1
    return rows_written


def main() -> None:
    parser = argparse.ArgumentParser(description="地域別×栄養素別 100円当たり栄養価 TOP5 CSV 生成")
    parser.add_argument("--refresh", action="store_true", help="キャッシュを使わず最新データを再取得")
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR / "ranking_top5.csv", help="出力CSVパス")
    parser.add_argument("--preprocess-dir", type=Path, default=PREPROCESS_DIR, help="前処理CSVの入出力ディレクトリ")
    parser.add_argument("--preprocess-only", action="store_true", help="raw取り込み＋前処理まで行い、ランキングは作らない")
    parser.add_argument("--from-preprocess", action="store_true", help="取得・前処理をせず、前処理CSVだけからランキングを作り直す")
    args = parser.parse_args()
    if args.preprocess_only and args.from_preprocess:
        parser.error("--preprocess-only と --from-preprocess は同時に指定できません")

    if args.from_preprocess:
        # ランキングは raw Excel ではなく前処理CSVだけから作る。
        rows = read_preprocess(args.preprocess_dir)
        rows_written = build_top5_csv(rows=rows, out_path=args.out)
        print(f"Done! {rows[0]['survey_month']} | {len({r['region'] for r in rows})} regions x {len(NUTRIENTS)} nutrients x TOP{TOP_N} -> {rows_written} rows")
        print(f"Output: {args.out}")
        print(f"Preprocess: {args.preprocess_dir}")
        return

    # 1. raw取り込み -> 2. 前処理CSVへ正規化
    mapping = load_mapping(MAPPING_PATH)
    with requests.Session() as session:
        session.headers.update(HEADERS)
        mext_path = fetch_mext_excel(session, refresh=args.refresh)
        estat_path, ym_label = fetch_estat_excel(session, refresh=args.refresh)
    write_preprocess(mext_path, estat_path, mapping, preprocess_dir=args.preprocess_dir, ym_label=ym_label)
    if args.preprocess_only:
        print(f"Preprocess done -> {args.preprocess_dir} (ranking skipped)")
        print(f"Raw sources kept in: {RAW_DIR} (mext: {mext_path.name} / e-stat: {estat_path.name})")
        return

    # 3. ランキングは書き出した前処理CSVを読み直して作る。
    rows = read_preprocess(args.preprocess_dir)
    rows_written = build_top5_csv(rows=rows, out_path=args.out)
    print(f"Done! {rows[0]['survey_month']} | {len({r['region'] for r in rows})} regions x {len(NUTRIENTS)} nutrients x TOP{TOP_N} -> {rows_written} rows")
    print(f"Output: {args.out}")
    print(f"Preprocess: {args.preprocess_dir}")
    print(f"Raw sources kept in: {RAW_DIR} (mext: {mext_path.name} / e-stat: {estat_path.name})")


if __name__ == "__main__":
    main()
