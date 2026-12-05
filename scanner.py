"""かいどきスキャン コアエンジン（単一モジュール・簡素化版）

元の設計思想・計算式に100%準拠:
  - Senti指標 : Wilder RSI(12)（TradingView Pine `ta.rsi(close, 12)` と同一）
  - 前提条件  : データ1000営業日以上 かつ 終値 ≧ MA1000（長期上昇トレンド）
  - 条件1（監視候補）: 直近5営業日以内に Senti < 閾値（Scan A: 30 / Scan B: 35）
  - 条件2（反発候補）: 条件1 かつ 直近3営業日以内に閾値を上抜け かつ 最新 Senti > 閾値
  - 条件3（最終候補）: 条件2から以下を除外
      1) 週足下降トレンド: 週足（金曜終値）の52週MAが4週前より低下
      2) 財務ゲート（地雷除け）: ETF・金融業以外で「流動比率<1.0 / ROE<0 / FCF<0」が2つ以上
"""
from __future__ import annotations

import base64
import html as html_lib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

plt.rcParams["axes.unicode_minus"] = False

TICKERS_CSV = Path(__file__).resolve().parent / "tickers.csv"

BG = "#0b1622"
PANEL_BG = "#0f1e2e"
FG = "#c9d6e2"
GRID = "#1e3246"


# ---------------------------------------------------------------------------
# ティッカー管理・URL
# ---------------------------------------------------------------------------

def _yf_symbol(ticker: str) -> str:
    """Yahoo Finance 用シンボル変換（米国株 BRK.B → BRK-B、日本株 .T は維持）。"""
    return ticker if ticker.endswith(".T") else ticker.replace(".", "-")


def quote_url(ticker: str) -> str:
    """Yahoo Finance の銘柄ページURL。"""
    return f"https://finance.yahoo.com/quote/{_yf_symbol(ticker)}"


def load_tickers() -> pd.DataFrame:
    if not TICKERS_CSV.exists():
        return pd.DataFrame(columns=["ticker", "group", "name"])
    df = pd.read_csv(TICKERS_CSV, dtype=str).fillna("")
    for col in ("ticker", "group", "name"):
        if col not in df.columns:
            df[col] = ""
    df["ticker"] = df["ticker"].str.strip().str.upper()
    df = df[df["ticker"] != ""].drop_duplicates(subset=["ticker"], keep="first")
    return df[["ticker", "group", "name"]].reset_index(drop=True)


def save_tickers(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy().fillna("")
    out["ticker"] = out["ticker"].astype(str).str.strip().str.upper()
    out = out[out["ticker"] != ""].drop_duplicates(subset=["ticker"], keep="first")
    out = out[["ticker", "group", "name"]].reset_index(drop=True)
    out.to_csv(TICKERS_CSV, index=False)
    return out


# ---------------------------------------------------------------------------
# データ取得（yfinance）
# ---------------------------------------------------------------------------

def download_prices(tickers: list[str], period: str = "5y", chunk: int = 60) -> tuple[dict[str, pd.Series], list[str]]:
    """調整後終値を一括取得する。戻り値: (ticker -> Series, 失敗リスト)"""
    prices: dict[str, pd.Series] = {}
    failed: list[str] = []
    for i in range(0, len(tickers), chunk):
        batch = tickers[i : i + chunk]
        syms = [_yf_symbol(t) for t in batch]
        try:
            df = yf.download(
                syms, period=period, group_by="ticker",
                auto_adjust=True, progress=False, threads=True,
            )
        except Exception:
            df = pd.DataFrame()
        multi = isinstance(df.columns, pd.MultiIndex)
        for t, sym in zip(batch, syms):
            s = pd.Series(dtype=float)
            try:
                s = (df[sym]["Close"] if multi else df["Close"]).dropna()
            except Exception:
                pass
            if len(s) == 0:
                failed.append(t)
            else:
                s.name = t
                prices[t] = s
    return prices, failed


def fetch_infos(tickers: list[str], workers: int = 8) -> dict[str, dict]:
    """条件2通過銘柄など必要な銘柄だけ yfinance .info を並列取得する。"""
    out: dict[str, dict] = {}
    if not tickers:
        return out

    def _one(t: str) -> tuple[str, dict]:
        try:
            return t, (yf.Ticker(_yf_symbol(t)).info or {})
        except Exception:
            return t, {}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for t, info in ex.map(_one, tickers):
            out[t] = info
    return out


# ---------------------------------------------------------------------------
# Senti指標 & スキャン判定
# ---------------------------------------------------------------------------

def compute_senti(close: pd.Series, period: int = 12) -> pd.Series:
    """Wilder RSI(12) — Pine Script `ta.rsi(close, 12)` と完全一致する実装。"""
    delta = close.diff().dropna()
    up = delta.clip(lower=0.0)
    dn = -delta.clip(upper=0.0)
    if len(up) < period:
        return pd.Series(np.nan, index=close.index)

    u_arr = up.to_numpy(dtype=float)
    d_arr = dn.to_numpy(dtype=float)
    rma_u = np.empty(len(u_arr))
    rma_d = np.empty(len(d_arr))
    rma_u[: period - 1] = np.nan
    rma_d[: period - 1] = np.nan
    rma_u[period - 1] = u_arr[:period].mean()
    rma_d[period - 1] = d_arr[:period].mean()

    alpha = 1.0 / period
    for i in range(period, len(u_arr)):
        rma_u[i] = alpha * u_arr[i] + (1.0 - alpha) * rma_u[i - 1]
        rma_d[i] = alpha * d_arr[i] + (1.0 - alpha) * rma_d[i - 1]

    with np.errstate(divide="ignore", invalid="ignore"):
        rs = rma_u / rma_d
        vals = np.where(rma_d == 0, 100.0, 100.0 - 100.0 / (1.0 + rs))

    out = pd.Series(np.nan, index=close.index)
    out.loc[up.index] = vals
    return out


def weekly_ma52_down(close: pd.Series) -> bool:
    """週足（金曜終値）の52週移動平均が4週前より低下しているか。"""
    weekly = close.resample("W-FRI").last().dropna()
    ma52 = weekly.rolling(52).mean().dropna()
    if len(ma52) < 5:
        return False
    return bool(ma52.iloc[-1] < ma52.iloc[-5])


def financial_gate(info: dict) -> list[str]:
    """簡易財務チェック（ETF・金融業は対象外）。悪いサインのリストを返す。"""
    qtype = (info.get("quoteType") or "").upper()
    sector = info.get("sector") or ""
    if qtype == "ETF" or sector == "Financial Services":
        return []
    bad: list[str] = []
    cr = info.get("currentRatio")
    if cr is not None and cr < 1.0:
        bad.append(f"流動比率{cr:.2f}")
    roe = info.get("returnOnEquity")
    if roe is not None and roe < 0.0:
        bad.append(f"ROE{roe * 100:.1f}%")
    fcf = info.get("freeCashflow")
    if fcf is not None and fcf < 0:
        bad.append("FCFマイナス")
    return bad


def run_scan_pipeline(
    prices: dict[str, pd.Series],
    tickers_df: pd.DataFrame,
    infos_getter,
    as_of: Optional[str] = None,
) -> dict:
    """全銘柄をスキャンし、Scan A(30) / Scan B(35) の3段階結果を返す。"""
    csv_names = dict(zip(tickers_df["ticker"], tickers_df["name"]))
    csv_groups = dict(zip(tickers_df["ticker"], tickers_df["group"]))
    order = {t: i for i, t in enumerate(tickers_df["ticker"])}

    insufficient: list[dict] = []
    below_ma1000: list[str] = []
    base_items: list[dict] = []
    latest_dates: list[pd.Timestamp] = []

    for ticker, full_close in prices.items():
        close = full_close.loc[:as_of] if as_of else full_close
        if len(close) == 0:
            continue
        senti = compute_senti(close, 12)
        s_now = float(senti.iloc[-1]) if not np.isnan(senti.iloc[-1]) else np.nan
        days = len(close)
        latest_dates.append(close.index[-1])

        if days < 1000:
            insufficient.append({
                "ticker": ticker,
                "name": csv_names.get(ticker, ""),
                "days": days,
                "senti": round(s_now, 2) if not np.isnan(s_now) else None,
            })
            continue

        ma1000 = float(close.rolling(1000).mean().iloc[-1])
        price = float(close.iloc[-1])
        if price < ma1000:
            below_ma1000.append(ticker)
            continue

        base_items.append({
            "ticker": ticker,
            "group": csv_groups.get(ticker, ""),
            "name": csv_names.get(ticker, ""),
            "order": order.get(ticker, 9999),
            "price": price,
            "ma1000": ma1000,
            "senti": s_now,
            "weekly_down": weekly_ma52_down(close),
            "close": close,
            "senti_series": senti,
        })

    def _stage12(thr: float) -> tuple[list[dict], list[dict]]:
        c1, c2 = [], []
        for item in base_items:
            st = item["senti_series"]
            if (st.iloc[-5:] < thr).any():
                c1.append(item)
                crossed = (st > thr) & (st.shift(1) <= thr)
                if item["senti"] > thr and crossed.iloc[-3:].any():
                    c2.append(item)
        c1.sort(key=lambda r: r["order"])
        c2.sort(key=lambda r: r["order"])
        return c1, c2

    a_c1, a_c2 = _stage12(30.0)
    b_c1, b_c2 = _stage12(35.0)

    # 条件2通過銘柄（＋名前補完したい上位監視銘柄）の .info を取得
    near_dip = sorted(base_items, key=lambda r: r["senti"])[:12]
    info_targets = sorted(
        {r["ticker"] for r in (a_c2 + b_c2 + a_c1 + b_c1 + near_dip)}
    )
    infos = infos_getter(tuple(info_targets))

    def _resolve_name(t: str) -> str:
        n = (csv_names.get(t) or "").strip()
        if n:
            return n
        inf = infos.get(t, {})
        return inf.get("shortName") or inf.get("longName") or ""

    for lst in (base_items, insufficient):
        for r in lst:
            if not r.get("name"):
                r["name"] = _resolve_name(r["ticker"])

    def _stage3(c2_list: list[dict]) -> tuple[list[dict], list[dict]]:
        c3, excl = [], []
        for item in c2_list:
            reasons: list[str] = []
            if item["weekly_down"]:
                reasons.append("週足下降トレンド（52週MAが4週前より低下）")
            bad = financial_gate(infos.get(item["ticker"], {}))
            if len(bad) >= 2:
                reasons.append(f"財務ゲート（{'・'.join(bad)}）")
            if reasons:
                excl.append({**item, "reason": "／".join(reasons)})
            else:
                c3.append(item)
        return c3, excl

    a_c3, a_excl = _stage3(a_c2)
    b_c3, b_excl = _stage3(b_c2)

    # 最終候補の統合リスト（Scan A・B両方に出た銘柄を先頭に表示）
    a3_set = {r["ticker"] for r in a_c3}
    final_union: list[dict] = []
    seen: set[str] = set()
    for r in a_c3 + b_c3:
        if r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        badge = "A・B両方" if r["ticker"] in a3_set and any(x["ticker"] == r["ticker"] for x in b_c3) else (
            "Scan A" if r["ticker"] in a3_set else "Scan B"
        )
        final_union.append({**r, "badge": badge})

    data_date = max(latest_dates).strftime("%Y-%m-%d") if latest_dates else ""
    return {
        "data_date": data_date,
        "total_checked": len(prices),
        "below_ma1000_count": len(below_ma1000),
        "insufficient": sorted(insufficient, key=lambda r: order.get(r["ticker"], 9999)),
        "A": {"cond1": a_c1, "cond2": a_c2, "cond3": a_c3, "excluded": a_excl},
        "B": {"cond1": b_c1, "cond2": b_c2, "cond3": b_c3, "excluded": b_excl},
        "final": final_union,
        "near_dip": near_dip,
    }


# ---------------------------------------------------------------------------
# ミニチャート描画（日本語フォント不要の純数値軸・元デザイン準拠）
# ---------------------------------------------------------------------------

def _signal_points(senti_1y: pd.Series, arm_lvl: float = 30.0, cross_lvl: float = 35.0) -> list[pd.Timestamp]:
    """Senti が arm_lvl 未満まで下がってから cross_lvl 以上へ回復した日付一覧。"""
    armed = False
    pts: list[pd.Timestamp] = []
    for dt, val in senti_1y.items():
        if np.isnan(val):
            continue
        if val < arm_lvl:
            armed = True
        elif armed and val >= cross_lvl:
            pts.append(dt)
            armed = False
    return pts


def make_chart_png(close: pd.Series, senti: pd.Series, bars: int = 252) -> bytes:
    """直近約1年（252営業日）の株価+MA200 / Senti ミニチャートPNGを返す。"""
    ma200 = close.rolling(200).mean()
    c_1y = close.iloc[-bars:]
    m_1y = ma200.iloc[-bars:]
    s_1y = senti.iloc[-bars:]

    sig_dates = _signal_points(s_1y, arm_lvl=30.0, cross_lvl=35.0)
    # 浅い押し目（Scan Bのみ）で30未満がない場合は35ライン上抜けを補助表示
    if not sig_dates:
        sig_dates = _signal_points(s_1y, arm_lvl=35.0, cross_lvl=35.0)

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(5.2, 3.6), dpi=110, sharex=True,
        gridspec_kw={"height_ratios": [2.1, 1.0], "hspace": 0.05},
    )
    fig.patch.set_facecolor(BG)
    for ax in (ax1, ax2):
        ax.set_facecolor(PANEL_BG)
        ax.tick_params(colors=FG, labelsize=8.5)
        ax.grid(True, color=GRID, linewidth=0.5, alpha=0.55)
        for sp in ax.spines.values():
            sp.set_color("#29415a")

    ax1.plot(c_1y.index, c_1y.values, color="#6ec3f4", linewidth=1.6)
    ax1.plot(m_1y.index, m_1y.values, color="#f0f6fc", linewidth=1.4)

    ax2.plot(s_1y.index, s_1y.values, color="#2ecc71", linewidth=1.4)
    ax2.axhline(35, color="#ef5350", linestyle="--", linewidth=1.0, alpha=0.9)
    ax2.axhline(30, color="#ef5350", linestyle="--", linewidth=1.0, alpha=0.9)
    ax2.set_ylim(10, 92)
    ax2.set_yticks([25, 50, 75])

    if sig_dates:
        ax2.scatter(
            sig_dates, [35.0] * len(sig_dates),
            color="#facc15", s=42, zorder=5, edgecolors="none",
        )
        last_sig = sig_dates[-1]
        ax1.axvline(last_sig, color="#a3e635", linewidth=1.2, alpha=0.9)
        ax2.axvline(last_sig, color="#a3e635", linewidth=1.2, alpha=0.9)

    ax2.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 単体HTMLレポート生成（保存・共有用）
# ---------------------------------------------------------------------------

def build_html_report(scan: dict, failed: list[str]) -> str:
    """最終候補（0件時は監視候補）のミニチャートを埋め込んだ単体HTMLを生成する。"""
    targets = scan["final"] if scan["final"] else scan["B"]["cond1"]
    section_title = (
        f"最終候補（{len(scan['final'])}銘柄）"
        if scan["final"]
        else f"最終候補 0銘柄 ／ 参考：Scan B 監視候補（{len(targets)}銘柄）"
    )

    cards_html = []
    for r in targets:
        png = make_chart_png(r["close"], r["senti_series"])
        b64 = base64.b64encode(png).decode("ascii")
        badge = r.get("badge", "監視候補")
        badge_cls = "both" if badge == "A・B両方" else "single"
        t_esc = html_lib.escape(r["ticker"])
        n_esc = html_lib.escape(r.get("name") or "")
        url = html_lib.escape(quote_url(r["ticker"]))
        cards_html.append(
            f'<div class="card {badge_cls}">'
            f'<div class="hd"><div><a href="{url}" target="_blank" rel="noopener">{t_esc}</a>'
            f'<span class="badge">{html_lib.escape(badge)}</span></div>'
            f'<span class="senti">Senti {r["senti"]:.2f}</span></div>'
            f'<div class="nm">{n_esc}</div>'
            f'<img src="data:image/png;base64,{b64}" alt="{t_esc}">'
            f"</div>"
        )

    body_cards = (
        f'<div class="grid">{"".join(cards_html)}</div>'
        if cards_html
        else '<p class="empty">現在、条件に該当する銘柄はありません（押し目待ち局面）。</p>'
    )

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>かいどきスキャン ({scan['data_date']})</title>
<style>
  body {{ background:#0b1622; color:#e6edf3; font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Yu Gothic",sans-serif; margin:0; padding:24px; }}
  .wrap {{ max-width:1120px; margin:0 auto; }}
  h1 {{ font-size:22px; margin:0 0 6px; }}
  .meta {{ color:#8fa6bc; font-size:13px; margin-bottom:20px; }}
  .summary {{ display:flex; gap:12px; flex-wrap:wrap; margin-bottom:24px; }}
  .sbox {{ background:#112233; border:1px solid #243b53; border-radius:10px; padding:12px 18px; flex:1 1 260px; }}
  .sbox b {{ color:#7dd3fc; display:block; margin-bottom:4px; }}
  h2 {{ font-size:17px; color:#7dd3fc; border-bottom:1px solid #243b53; padding-bottom:6px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:14px; }}
  .card {{ background:#112233; border:1px solid #243b53; border-radius:10px; padding:12px; }}
  .card.both {{ border-color:#22c55e; }}
  .hd {{ display:flex; justify-content:space-between; align-items:center; }}
  .hd a {{ color:#67e8f9; font-weight:700; font-size:16px; text-decoration:none; }}
  .hd a:hover {{ text-decoration:underline; }}
  .badge {{ font-size:11px; background:#1e3a5f; color:#bae6fd; padding:2px 7px; border-radius:99px; margin-left:8px; }}
  .card.both .badge {{ background:#14532d; color:#86efac; }}
  .senti {{ font-size:13px; color:#cbd5e1; font-weight:600; }}
  .nm {{ font-size:12px; color:#94a3b8; margin:4px 0 8px; min-height:16px; }}
  .card img {{ width:100%; border-radius:6px; display:block; }}
  .empty {{ color:#94a3b8; padding:20px; background:#112233; border-radius:8px; }}
  .foot {{ color:#64748b; font-size:12px; margin-top:28px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>📈 かいどきスキャン</h1>
  <div class="meta">データ基準日: {scan['data_date']} ／ チェック銘柄: {scan['total_checked']}件（取得失敗: {len(failed)}件）</div>
  <div class="summary">
    <div class="sbox"><b>Scan A（深い押し目・Senti 30）</b>監視 {len(scan['A']['cond1'])} → 反発 {len(scan['A']['cond2'])} → <b>最終候補 {len(scan['A']['cond3'])}</b></div>
    <div class="sbox"><b>Scan B（浅い押し目・Senti 35）</b>監視 {len(scan['B']['cond1'])} → 反発 {len(scan['B']['cond2'])} → <b>最終候補 {len(scan['B']['cond3'])}</b></div>
  </div>
  <h2>{html_lib.escape(section_title)}</h2>
  {body_cards}
  <div class="foot">上段: 株価（水色）とMA200（白） ／ 下段: Senti（緑・RSI12）、赤破線=30/35、黄丸=過去サイン、黄緑縦線=直近サイン。投資勧誘ではありません。</div>
</div>
</body>
</html>
"""
