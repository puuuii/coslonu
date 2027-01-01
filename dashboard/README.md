# dashboard — Bruin DAC ダッシュボード

`data/preprocess/preprocess.csv` を DuckDB に取り込み、3 つのダッシュボードで表示する。
`prefecture` / `region` のフィルタ付き（フィルタ名は DAC 識別子として英字のまま、SQL の列名は日本語）。デフォルトは `東京都` /
`東京都区部`、どちらも `All` を選ぶと絞り込みを外せる。フィルタ候補は
`options.query` で DuckDB から都度取得する。

- `dashboards/all_data.yml` — `preprocess` テーブルの全行・全列をそのまま表で表示する（集計・計算なし）。
- `dashboards/top5.yml` — 栄養素別 TOP5。都道府県×地域でフィルタしたうえで、
  各栄養素ごとに 100円で摂取できる栄養素量（廃棄率考慮済み）の TOP5 を **栄養素の数（20）だけの表** で表示する。
  表示は順位・品目名・計 3 つの指標のみ（調査年月・都道府県・地域・廃棄率・価格は表示しない）。
  3 つの指標は ①100円で摂取できる栄養素量（順位の基準）、②100円で摂取できる品目量（可食部・g）、
  ③100gの品目で摂取できる栄養素量（廃棄率考慮済み: 栄養素 × (1 − 廃棄率/100)）。
  計算は `generate_dashboard.py` の定義で、最新の `調査年月` のみ対象。
  フィルタ適用後の集合全体から TOP5 を取る（`All` × `All` の場合は全地域横断の TOP5）。
- `dashboards/optimal.yml` — 最安値の1日食料構成（線形計画法）。都道府県×地域×性別
  （`sex` フィルタ、デフォルト `男性`）ごとに、エネルギーを日本人の食事摂取基準
  2020年・30-49歳の身体活動レベル I〜III の範囲内に抑え、他の栄養素の1日目標量
  （同基準の EAI / AI）と脂質・炭水化物のエネルギー比範囲を満たす中で
  1日当たり総額を最小化した品目と必要グラム数を表示する。DAC は SQL のみなので、
  `compute_optimal.py` が scipy (HiGHS) で事前計算し、DuckDB の
  `optimal_summary` / `optimal_items` / `optimal_achievements` に格納してから表示する。
  品目表は品目名・必要グラム数・分量の目安（日常単位への換算。例: バナナなら「約1.5本分」、うるち米なら「約2お茶碗分」。`compute_optimal.py` の `PORTIONS` が品目ごとの1単位のグラム数を定義する）・価格・品目金額のあとに各栄養素の
  摂取量（そのグラム数を摂取したときの値、廃棄率考慮済み）で、
  末尾に各列の合計行（「合計」）がある。達成量表は栄養素ごとの目標量・達成量・達成率。推奨量の一覧は
  `compute_optimal.py` の `TARGETS` を参照。実行不能のグループはサマリに
  「実行不能」として残す（現データでは全 162 件が最適解あり）。

## 前提

- `dac` と `bruin` CLI（クエリ実行に `bruin query` を shell out するため両方必要）
  - Windows: `powershell -ExecutionPolicy Bypass -File dashboard/install.ps1`
    （公式リリース zip を `~/.local/bin` に展開。公式 install.sh は sh 前提）
  - その他 OS: 公式スクリプト `curl -LsSf https://getbruin.com/install/dac | sh`
- `uv`（Python 環境）

## 実行手順

```powershell
# 1. 前処理 CSV を生成（初回 / 月次更新時）
uv run python main.py

# 2. preprocess CSV -> DuckDB へ取り込み、LP で最安値構成を計算し、ダッシュボード定義を再生成
uv run python dashboard/build_duckdb.py
uv run python dashboard/compute_optimal.py
uv run python dashboard/generate_dashboard.py

# 3. バリデーション（クエリ実行まで検証する dac check も可）
#    ※ dashboard/ の中から実行すること（理由は「注意」を参照）
cd dashboard
dac validate --dir .
dac check --dir .

# 4. サーバー起動
dac serve --dir . --open
# -> http://localhost:8321
```

PowerShell からは `dashboard/run-dac.ps1`（例: `.\run-dac.ps1 serve --dir . --open`）で
`dashboard/` を cwd にして dac を実行することもできる。

## 構成

- `.bruin.yml` — DuckDB 接続 `local_duckdb`（`data/preprocess.duckdb`, read_only）
- `build_duckdb.py` — `data/preprocess/preprocess.csv` → `data/preprocess.duckdb`（`preprocess` テーブルのみ）
- `compute_optimal.py` — 最新月・都道府県×地域×性別ごとに LP (scipy/HiGHS) で最安値の1日食料構成を計算し、DuckDB に `optimal_*` の 3 テーブルを追加する
- `generate_dashboard.py` — `dashboards/all_data.yml`、`dashboards/top5.yml`、`dashboards/optimal.yml` を生成（都道府県・地域フィルタ付き、デフォルトは東京都・東京都区部。`optimal.yml` は性別フィルタもありデフォルトは男性）
- `dashboards/all_data.yml` — `preprocess` テーブルの全行・全列を表表示する
- `dashboards/top5.yml` — 栄養素ごとに 100円で摂取できる栄養素量の TOP5 を表表示する（20 表、指標は計 3 つ）
- `dashboards/optimal.yml` — LP で計算した最安値構成（サマリ・品目・達成量の 3 表）
- `install.ps1` — Windows 向け dac / bruin インストール

## 注意

- `dac serve` / `dac check` は `dashboard/` の中から実行すること。
  `bruin query` は cwd から Git リポジトリの root を探すため、親ディレクトリから
  `--dir dashboard` で起動すると接続できない。よって `dashboard/` は独立して `git init` 済み。
- `dashboard/data/*.duckdb` は生成物（Git 管理外）。
- DuckDB は 1.x に固定している。2.x が作ったファイルを Bruin が ADBC 2.0.0
  ドライバで開こうとして Windows で失敗するため（`pyproject.toml` 参照）。
- `dac serve` は `Ctrl+C` で停止する。
- ダッシュボード名を変えたのに `API error 404: dashboard not found: <旧名>` になる場合は、
  旧定義のまま起動中の `dac serve` が 8321 を占有している。`Ctrl+C` で止めてから
  `dac serve --dir . --open` で再起動すること（2回目の起動はポート使用中でも既存サーバに
  つながってしまい、新しい定義が反映されない）。
