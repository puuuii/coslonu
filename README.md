# coslonu

日本の地域ごと × 栄養素ごとの価格・栄養素データを前処理し、単一の統合 CSV（`data/preprocess/preprocess.csv`）にまとめる月次更新 MVP です。

## 実行方法

```powershell
uv run python main.py
```

月次で最新データを取り直す場合：

```powershell
uv run python main.py --refresh
```

処理は `raw取り込み → 前処理` の2段階で、`uv run python main.py` が最初から最後まで実行します。

## 元データの保存

ダウンロードした原本 Excel は、前処理後も `data/raw/` に残ります。

- ファイル名は `{種別}_{対象年月/なし}_{SHA256先頭12文字}.xlsx`（例: `estat_retail_202512_abcdef123456.xlsx` / `mext_honhyo_abcdef123456.xlsx`）で、同一内容を再ダウンロードしても重複しません。
- 同じファイル名で上書きしないため、`--refresh` しても過去月の原本は残ります。
- 各ファイルの隣に `.meta.json`（出所URL・取得日時・SHA256・サイズ・対象年月）があります。
- `data/raw/*.xlsx` は容量が大きいため Git 管理外です（`.meta.json` のみ管理）。原本はローカルに残し、必要なら SHA256 で同一性を確認してください。

## 前処理データ

`data/preprocess/` に単一の統合 CSV を置きます（raw Excel から再生成可能で、Git 管理外）。

- `preprocess.csv` — 価格・品目マッピング・栄養素を結合した行（`調査年月`(yyyymm), `都道府県`, `地域`, `品目名`, `廃棄率(%)`, 対象20栄養素（日本語名・100g当たり）, `価格（円/100g）`）。価格は購入単位の価格を 100g 当たりに換算した値です。欠損値は空欄（null）。`都道府県` は e-Stat の地域コードから導出します。



## ダッシュボードの起動

`data/preprocess/preprocess.csv` から DuckDB を作り、Bruin DAC で表示する（詳細は `dashboard/README.md`）。
初回・月次更新時は前処理と DuckDB 取り込み・定義再生成まで行う：

```powershell
uv run python main.py
uv run python dashboard/build_duckdb.py
uv run python dashboard/compute_optimal.py
uv run python dashboard/generate_dashboard.py

# dashboard/ の中から起動すること（親ディレクトリから --dir dashboard では接続できない）
cd dashboard
dac serve --dir . --open
# -> http://localhost:8321（停止は Ctrl+C）
```

## 構成

- `main.py` — データ取得・前処理 CSV 出力スクリプト
- `mapping.csv` — 小売物価統計調査の品目コードと日本食品標準成分表 `food_id`・購入単位重量（g）の対応表
- `data/raw/` — ダウンロードした元 Excel の原本アーカイブ（ハッシュ付き・上書きしない。Excel本体はGit管理外、`.meta.json` のみ管理）
- `data/preprocess/` — 前処理済み単一 CSV `preprocess.csv`（再生成可能なため Git 管理外）

- `dashboard/` — Bruin DAC ダッシュボード。`data/preprocess/preprocess.csv` を DuckDB に取り込み、`dashboards/all_data.yml` で全行・全列そのまま表表示するほか、`dashboards/top5.yml` で都道府県×地域フィルタ後の各栄養素 100円＆100g当たり TOP5 を栄養素ごとの表（20 表）で表示する。`dashboards/optimal.yml` では線形計画法で計算した都道府県×地域×性別ごとの最安値の1日食料構成（品目・必要グラム数・1日当たり金額）を示す。デフォルトは `東京都` / `東京都区部`（詳細は `dashboard/README.md`）

## 出典

- 価格データ: 政府統計の総合窓口(e-Stat) 総務省「小売物価統計調査（動向編）主要品目の都市別小売価格」を加工して作成
- 栄養価データ: 文部科学省「日本食品標準成分表（八訂）増補2023年」を加工して作成
