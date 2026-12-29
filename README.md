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

## 出力

- `output/ranking_top5.csv`（UTF-8 BOM）
  - 列: `survey_month`, `region`, `nutrient_key`, `nutrient_name`, `nutrient_unit`, `rank`, `item_code`, `item_name`, `price_yen`, `price_unit`, `unit_grams`, `refuse_pct`, `edible_g_per_100yen`, `amount_per_100yen`, `mext_food_id`, `mext_food_name`
  - 対象: 小売物価統計調査の全国主要都市（都道府県庁所在市・人口15万以上の市）× 主要20栄養素 × TOP5

## 構成

- `main.py` — データ取得・計算・CSV出力スクリプト
- `mapping.csv` — 小売物価統計調査の品目コードと日本食品標準成分表 `food_id`・購入単位重量（g）の対応表
- `data/` — 取得した元 Excel のローカルキャッシュ（Git管理外）
- `output/ranking_top5.csv` — 生成されたランキングCSV
- `dashboard/` — Bruin DAC ダッシュボード（詳細は `dashboard/README.md`）

## 出典

- 価格データ: 政府統計の総合窓口(e-Stat) 総務省「小売物価統計調査（動向編）主要品目の都市別小売価格」を加工して作成
- 栄養価データ: 文部科学省「日本食品標準成分表（八訂）増補2023年」を加工して作成
