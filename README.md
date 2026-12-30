# coslonu

日本の地域ごと × 栄養素ごとに、**100円当たりに摂取できる栄養素量（可食部・廃棄率考慮済）**を計算し、上位5食材（TOP5）を CSV に出力する月次更新 MVP です。

## 実行方法

```powershell
uv run python main.py
```

月次で最新データを取り直す場合：

```powershell
uv run python main.py --refresh
```

処理は `raw取り込み → 前処理 → ランキング` の3段階で、`uv run python main.py` が最初から最後まで実行します。
段階ごとに止めたい場合は：

```powershell
# raw取り込み＋前処理まで（ranking_top5.csv は作らない）
uv run python main.py --preprocess-only

# 取得せず、前処理CSVだけからランキングを作り直す
uv run python main.py --from-preprocess
```

## 元データの保存

ダウンロードした原本 Excel は、ランキング生成後も `data/raw/` に残ります。

- ファイル名は `{種別}_{対象年月/なし}_{SHA256先頭12文字}.xlsx`（例: `estat_retail_202512_abcdef123456.xlsx` / `mext_honhyo_abcdef123456.xlsx`）で、同一内容を再ダウンロードしても重複しません。
- 同じファイル名で上書きしないため、`--refresh` しても過去月の原本は残ります。
- 各ファイルの隣に `.meta.json`（出所URL・取得日時・SHA256・サイズ・対象年月）があります。
- `data/raw/*.xlsx` は容量が大きいため Git 管理外です（`.meta.json` のみ管理）。原本はローカルに残し、必要なら SHA256 で同一性を確認してください。

## 前処理データ

`data/preprocess/` に単一の統合 CSV を置きます（raw Excel から再生成可能で、Git 管理外）。

- `preprocess.csv` — 価格・品目マッピング・栄養素を結合した行（`survey_month`(yyyymm), `prefecture`, `region`, `food_name`, `item_name`, `food_name_note`, `廃棄率(%)`, 対象20栄養素（日本語名・100g当たり）, `price_unit`, `unit_grams`, `price_yen`）。欠損値は空欄（null）。`prefecture` は e-Stat の地域コードから導出します。

ランキングはこの前処理 CSV を読み直して作るため、raw Excel の再取得なしにランキングだけ作り直せます。

## 出力

- `output/ranking_top5.csv`（UTF-8 BOM）
  - 列: `survey_month`, `prefecture`, `region`, `nutrient_key`, `nutrient_name`, `nutrient_unit`, `rank`, `item_name`, `price_yen`, `price_unit`, `unit_grams`, `refuse_pct`, `edible_g_per_100yen`, `amount_per_100yen`, `mext_food_name`
  - 対象: 小売物価統計調査の全国主要都市（都道府県庁所在市・人口15万以上の市）× 主要20栄養素 × TOP5

## ダッシュボードの起動

`data/preprocess/preprocess.csv` から DuckDB を作り、Bruin DAC で表示する（詳細は `dashboard/README.md`）。
初回・月次更新時は前処理と DuckDB 取り込み・定義再生成まで行う：

```powershell
uv run python main.py --preprocess-only
uv run python dashboard/build_duckdb.py
uv run python dashboard/generate_dashboard.py

# dashboard/ の中から起動すること（親ディレクトリから --dir dashboard では接続できない）
cd dashboard
dac serve --dir . --open
# -> http://localhost:8321（停止は Ctrl+C）
```

## 構成

- `main.py` — データ取得・計算・CSV出力スクリプト
- `mapping.csv` — 小売物価統計調査の品目コードと日本食品標準成分表 `food_id`・購入単位重量（g）の対応表
- `data/raw/` — ダウンロードした元 Excel の原本アーカイブ（ハッシュ付き・上書きしない。Excel本体はGit管理外、`.meta.json` のみ管理）
- `data/preprocess/` — 前処理済み単一 CSV `preprocess.csv`（再生成可能なため Git 管理外）
- `output/ranking_top5.csv` — 生成されたランキングCSV（前処理 CSV から生成）
- `dashboard/` — Bruin DAC ダッシュボード。`data/preprocess/preprocess.csv` を DuckDB に取り込み、単一の `dashboards/all_data.yml` で `preprocess` テーブルを全行・全列そのまま表表示する（詳細は `dashboard/README.md`）

## 出典

- 価格データ: 政府統計の総合窓口(e-Stat) 総務省「小売物価統計調査（動向編）主要品目の都市別小売価格」を加工して作成
- 栄養価データ: 文部科学省「日本食品標準成分表（八訂）増補2023年」を加工して作成
