# かいどきスキャン

note「かいどきスキャン」のコンセプトを **GitHub + Streamlit** で再現したスキャンアプリです。
スキャンは画面上のボタンから手動実行します（VPN不要）。

## ロジック

- **前提**: 株価 ≧ MA1000（≒週足200MA）。データ1000営業日未満の銘柄は「MA1000不足」として別掲
- **条件1（監視）**: 直近5営業日以内に Senti が閾値を下回った（最新値は問わない）
- **条件2（反発・上昇再開）**: 条件1 かつ 現在 Senti > 閾値 かつ 直近5営業日以内に閾値を上抜け
- **条件3（絞り込み）**: 条件2 から以下を除外
  - 週の流れが下向き（52週MAが4週前より低い）
  - 財務が悪い（流動比率 < 1.0 / ROE < 3% / FCF < 0 のうち2つ以上。ETFは対象外）
- **Scan A**: 閾値 30 / **Scan B**: 閾値 35（サイドバーで変更可）

### Senti について

本来の Senti 指標は作者の有料インジケーター（TradingView Pine Script）で計算式は非公開のため、
本アプリでは **RSI(14) を Senti の近似**として使用しています（0-100 のオシレーターで閾値 30/35 は共通）。
近似であることを念頭に、シグナルの最終判断はチャートでご確認ください。

## 出力

- スキャン結果（条件1/2/3、除外理由、MA1000不足リスト、データ取得失敗）
- ミニチャート集（単体HTML。画像は base64 埋め込み、銘柄名は Yahoo Finance へのリンク）
- セクション別シート（Excel 8枚: Scan A/B × 条件1/2/3 + 除外理由 + MA1000不足）
- 実行履歴（`runs/` に JSON 保存）

## ローカル実行

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Cloud へのデプロイ

1. このフォルダを GitHub リポジトリに push
2. [Streamlit Cloud](https://share.streamlit.io/) でリポジトリを選択し、Main file を `app.py` に指定
3. Deploy

## ファイル構成

```
app.py                  # Streamlit アプリ本体
kaidoki/
  tickers.py            # 銘柄リスト（tickers.csv）の読み書き
  engine.py             # 価格取得・Senti近似・条件判定・財務チェック
  charts.py             # ミニチャートPNG生成・単体HTMLビルド
  fonts/
    IPAexGothic.ttf     # 日本語フォント（チャート用、同梱）
tickers.csv             # 銘柄リスト（米国株・ETF 149 + 日本株 28 = 177件）
runs/                   # 実行履歴・ミニチャート集の出力先
```

## 注意

- 投資判断の材料は自己責任でご利用ください。本アプリは情報提供を目的としたツールです。
- データは Yahoo Finance（yfinance 経由）から取得します。取得できない銘柄は結果画面に表示されます。
