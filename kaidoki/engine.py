"""スキャンエンジン。

ロジック（note「かいどきスキャン」のコンセプト再現）:
  前提   : 株価 ≧ MA1000（≒週足200MA）。データ1000営業日未満は「MA1000不足」として別掲。
  条件1  : 直近N営業日以内に Senti が閾値を下回った（最新値は問わない）→ 監視
  条件2  : 条件1 かつ 現在 Senti > 閾値 かつ 直近N営業日以内に閾値を上抜け（反発・上昇再開）
  条件3  : 条件2 から「週の流れが下向き（52週MAが4週前より低い）」と
           「財務が悪い（流動比率・ROE・FCF のうち2つ以上が基準未満、ETFは対象外）」
           を除外して絞り込み

Senti について:
  本来の Senti 指標は作者の有料インジケーター（TradingView Pine Script）で、
  計算式は非公開。本アプリでは 0-100 の RSI(14) を Senti の近似として使う
  （作者の公開情報でも Senti は RSI 的な 0-100 オシレーターと説明されている）。
  閾値 30 / 35 はそのまま流用できる。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

import numpy as np
import pandas as pd
import yfinance as yf

# ---------------------------------------------------------------------------
# 価格データ取得
# ---------------------------------------------------------------------------

def _normalize(ticker: str) -> str:
    """Yahoo Finance 用のティッカー表記に変換する。

    米国株の BRK.B は BRK-B と書く必要があるが、日本株の 7011.T はそのまま。
    """
    if ticker.endswith(".T"):
        return ticker
    return ticker.replace(".", "-")


def download_prices(
    tickers: list[str],
    period: str = "5y",
    chunk: int = 50,
    progress: Optional[Callable[[float], None]] = None,
) -> tuple[dict[str, pd.Series], list[str]]:
    """複数銘柄の日足終値（調整後）を一括取得する。

    戻り値: (ticker -> Close Series の dict, 取得失敗ティッカーのリスト)
    """
    result: dict[str, pd.Series] = {}
    failed: list[str] = []
    tickers = list(tickers)
    for i in range(0, len(tickers), chunk):
        batch = tickers[i : i + chunk]
        norm = [_normalize(t) for t in batch]
        try:
            df = yf.download(
                norm,
                period=period,
                group_by="ticker",
                auto_adjust=True,
                progress=False,
                threads=True,
            )
        except Exception:
            df = pd.DataFrame()
        multi = isinstance(df.columns, pd.MultiIndex)
        for t, nt in zip(batch, norm):
            s = pd.Series(dtype=float)
            try:
                if multi:
                    s = df[nt]["Close"].dropna()
                elif len(batch) == 1:
                    s = df["Close"].dropna()
            except (KeyError, TypeError):
                s = pd.Series(dtype=float)
            if len(s) == 0:
                failed.append(t)
            else:
                s.name = t
                result[t] = s
        if progress is not None:
            progress(min(1.0, (i + chunk) / max(1, len(tickers))))
    return result, failed


# ---------------------------------------------------------------------------
# テクニカル指標
# ---------------------------------------------------------------------------

def compute_senti(close: pd.Series, period: int = 14) -> pd.Series:
    """Senti 近似 = RSI(14)（Wilder 平滑化、0-100）。"""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss
    senti = 100.0 - (100.0 / (1.0 + rs))
    return senti


def find_cross_ups(senti: pd.Series, threshold: float) -> pd.DatetimeIndex:
    """Senti が閾値を下から上抜けた日付一覧を返す。"""
    above = senti > threshold
    crossed = above & (~above.shift(1, fill_value=False))
    if len(crossed):
        crossed.iloc[0] = False
    return senti.index[crossed.fillna(False)]


def scan_ticker(
    ticker: str,
    close: pd.Series,
    threshold: float,
    lookback: int = 5,
) -> dict:
    """1銘柄のスキャン結果を返す。"""
    senti = compute_senti(close)
    ma1000 = close.rolling(1000).mean()
    ma252 = close.rolling(252).mean()

    days = len(close)
    price = float(close.iloc[-1])
    s_latest = float(senti.iloc[-1])
    data_date = close.index[-1]

    ma1000_latest = float(ma1000.iloc[-1]) if days >= 1000 else None
    base_ok = bool(days >= 1000 and ma1000_latest is not None and price >= ma1000_latest)

    # 条件1: 直近 lookback 営業日以内に閾値を下回った
    recent = senti.iloc[-lookback:]
    cond1 = bool((recent < threshold).any())
    min_recent = float(recent.min())

    # 条件2: 条件1 かつ 現在値が閾値より上 かつ 直近に上抜け（反発・上昇再開）
    crosses = find_cross_ups(senti, threshold)
    last_cross = crosses[-1] if len(crosses) else None
    last_cross_within = False
    if last_cross is not None:
        pos = close.index.get_loc(last_cross)
        last_cross_within = (len(close) - 1 - int(pos)) < lookback
    cond2 = bool(cond1 and s_latest > threshold and last_cross_within)

    # 週の流れ: 52週MA（252日MA）が4週前（20営業日前）より低いか
    ma252_now = float(ma252.iloc[-1])
    ma252_20 = float(ma252.iloc[-21]) if days >= 21 else ma252_now
    weekly_down = bool(ma252_now < ma252_20)

    return {
        "ticker": ticker,
        "days": days,
        "data_date": data_date,
        "price": price,
        "senti": s_latest,
        "min_senti_recent": min_recent,
        "ma1000": ma1000_latest,
        "base_ok": base_ok,
        "cond1": cond1,
        "cond2": cond2,
        "last_cross": last_cross,
        "weekly_down": weekly_down,
        "close": close,
        "senti_series": senti,
    }


def run_scan(
    prices: dict[str, pd.Series],
    threshold: float,
    lookback: int = 5,
) -> dict:
    """全銘柄をスキャンし、条件別の振り分け結果を返す。"""
    results = [scan_ticker(t, s, threshold, lookback) for t, s in prices.items()]
    insufficient = [r for r in results if r["days"] < 1000]
    eligible = [r for r in results if r["days"] >= 1000]
    below_ma = [r for r in eligible if not r["base_ok"]]
    base = [r for r in eligible if r["base_ok"]]
    cond1 = [r for r in base if r["cond1"]]
    cond2 = [r for r in base if r["cond2"]]
    return {
        "threshold": threshold,
        "all": results,
        "insufficient": sorted(insufficient, key=lambda r: r["ticker"]),
        "below_ma1000": below_ma,
        "cond1": sorted(cond1, key=lambda r: r["senti"]),
        "cond2": sorted(cond2, key=lambda r: r["senti"]),
    }


# ---------------------------------------------------------------------------
# 財務情報（条件3の絞り込み用）
# ---------------------------------------------------------------------------

def fetch_info(tickers: list[str], workers: int = 8) -> dict[str, dict]:
    """yfinance の .info を並列取得する（条件2銘柄など少数だけ呼ぶ想定）。"""
    out: dict[str, dict] = {}

    def one(t: str) -> tuple[str, dict]:
        try:
            info = yf.Ticker(_normalize(t)).info or {}
        except Exception:
            info = {}
        return t, info

    if not tickers:
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for t, info in ex.map(one, tickers):
            out[t] = info
    return out


def financial_check(
    info: dict,
    cr_threshold: float = 1.0,
    roe_threshold: float = 0.03,
) -> tuple[bool, list[str], str]:
    """財務チェック。戻り値: (is_etf, 悪い項目リスト, 会社名)。

    悪い項目の定義（欠損値は「悪くない」として扱う）:
      - 流動比率 currentRatio < 1.0
      - ROE returnOnEquity < 3%
      - FCF freeCashflow < 0
    ETF は財務チェック対象外。
    """
    qtype = (info.get("quoteType") or "").upper()
    is_etf = qtype == "ETF"
    name = info.get("longName") or info.get("shortName") or ""
    if is_etf:
        return True, [], name
    bad: list[str] = []
    cr = info.get("currentRatio")
    if cr is not None and cr < cr_threshold:
        bad.append(f"流動比率 {cr:.2f}（<{cr_threshold}）")
    roe = info.get("returnOnEquity")
    if roe is not None and roe < roe_threshold:
        bad.append(f"ROE {roe * 100:.1f}%（<{roe_threshold * 100:.0f}%）")
    fcf = info.get("freeCashflow")
    if fcf is not None and fcf < 0:
        bad.append(f"FCF マイナス（{fcf / 1e8:.1f}億円）")
    return False, bad, name


def apply_condition3(
    cond2: list[dict],
    infos: dict[str, dict],
    cr_threshold: float = 1.0,
    roe_threshold: float = 0.03,
    bad_limit: int = 2,
) -> tuple[list[dict], list[dict]]:
    """条件2から除外理由付きで条件3を絞り込む。

    戻り値: (条件3銘柄, 除外銘柄[reason付き])
    """
    kept: list[dict] = []
    excluded: list[dict] = []
    for r in cond2:
        reasons: list[str] = []
        if r["weekly_down"]:
            reasons.append("週の流れが下向き（52週MAが4週前より低い）")
        is_etf, bad, name = financial_check(
            infos.get(r["ticker"], {}), cr_threshold, roe_threshold
        )
        r = {**r, "is_etf": is_etf, "company_name": name, "financial_bad": bad}
        if not is_etf and len(bad) >= bad_limit:
            reasons.append("財務が悪い（" + "・".join(bad) + "）")
        if reasons:
            excluded.append({**r, "reason": " / ".join(reasons)})
        else:
            kept.append(r)
    return kept, excluded
