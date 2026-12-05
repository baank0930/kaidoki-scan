"""ミニチャート生成と単体HTML（ミニチャート集）のビルド。

チャート凡例（サンプル再現）:
  上段: 株価 + MA200
  下段: Senti（RSI14近似）+ 閾値 30 / 35 の破線
  黄色丸: 過去の「閾値以下から上抜け」シグナル
  黄緑線: 最新シグナル
"""
from __future__ import annotations

import base64
import io
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .engine import find_cross_ups

# ---------------------------------------------------------------------------
# 日本語フォント（IPAexGothic を同梱し、font_manager に登録する）
# ※ japanize-matplotlib は Python 3.12+ で distutils が削除され使えないため、
#   フォントファイルをリポジトリに同梱して直接登録する方式にしている。
# ---------------------------------------------------------------------------
from pathlib import Path  # noqa: E402

_FONT_PATH = Path(__file__).resolve().parent / "fonts" / "IPAexGothic.ttf"
if _FONT_PATH.exists():
    from matplotlib import font_manager

    font_manager.fontManager.addfont(str(_FONT_PATH))
    plt.rcParams["font.family"] = "IPAexGothic"
plt.rcParams["axes.unicode_minus"] = False

BG = "#0b1622"
FG = "#e6edf3"
GRID = "#2a3b4d"


def quote_url(ticker: str) -> str:
    """Yahoo Finance の銘柄ページURL（yfinance のデータ元）。"""
    if ticker.endswith(".T"):
        return f"https://finance.yahoo.com/quote/{ticker}"
    return f"https://finance.yahoo.com/quote/{ticker.replace('.', '-')}"


def make_chart_png(
    ticker: str,
    name: str,
    close: pd.Series,
    senti: pd.Series,
    thr_a: float = 30.0,
    thr_b: float = 35.0,
    days: int = 126,
) -> bytes:
    """1銘柄のミニチャートPNGバイト列を返す。"""
    n = min(len(close), days)
    c = close.iloc[-n:]
    s = senti.iloc[-n:]
    ma200 = close.rolling(200).mean().iloc[-n:]

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(6.4, 3.4), dpi=150, sharex=True,
        gridspec_kw={"height_ratios": [1.4, 1.0], "hspace": 0.08},
    )
    fig.patch.set_facecolor(BG)

    # --- 上段: 株価 + MA200 ---
    ax1.set_facecolor(BG)
    ax1.plot(c.index, c.values, color="#7dd3fc", lw=1.2, label="株価")
    ax1.plot(ma200.index, ma200.values, color="#f59e0b", lw=1.0, label="MA200")
    ax1.tick_params(colors=FG, labelsize=8)
    for spine in ax1.spines.values():
        spine.set_color(GRID)
    ax1.grid(color=GRID, lw=0.4, alpha=0.6)
    ax1.legend(loc="upper left", fontsize=8, framealpha=0.3, labelcolor=FG)
    ax1.set_ylabel("価格", color=FG, fontsize=9)

    # --- 下段: Senti + 閾値線 + シグナル ---
    ax2.set_facecolor(BG)
    ax2.plot(s.index, s.values, color="#c4b5fd", lw=1.2, label="Senti(RSI14近似)")
    ax2.axhline(thr_a, color="#38bdf8", ls="--", lw=1.0, label=f"閾値 {thr_a:.0f}")
    ax2.axhline(thr_b, color="#fb923c", ls="--", lw=1.0, label=f"閾値 {thr_b:.0f}")
    ax2.set_ylim(0, 100)
    ax2.tick_params(colors=FG, labelsize=8)
    for spine in ax2.spines.values():
        spine.set_color(GRID)
    ax2.grid(color=GRID, lw=0.4, alpha=0.6)
    ax2.legend(loc="upper left", fontsize=8, framealpha=0.3, labelcolor=FG)
    ax2.set_ylabel("Senti", color=FG, fontsize=9)

    # 過去シグナル（黄色丸）: 閾値35の上抜け
    crosses = find_cross_ups(senti, thr_b)
    past = [d for d in crosses if d in s.index]
    if past:
        vals = [float(s.loc[d]) for d in past]
        ax2.scatter(past, vals, s=42, facecolors="none",
                    edgecolors="#facc15", linewidths=1.4, zorder=5)
        # 最新シグナル（黄緑）
        ax2.axvline(past[-1], color="#a3e635", lw=1.6, zorder=4)
        ax2.scatter([past[-1]], [vals[-1]], s=60, color="#a3e635", zorder=6)

    latest = float(s.iloc[-1])
    title = f"{ticker}  {name}   Senti {latest:.2f}" if name else f"{ticker}   Senti {latest:.2f}"
    fig.suptitle(title, color=FG, fontsize=11, fontweight="bold", x=0.02, ha="left")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _card_html(ticker: str, name: str, senti: float, img_b64: str) -> str:
    url = quote_url(ticker)
    name_html = f'<div class="nm">{name}</div>' if name else ""
    return (
        f'<div class="card">'
        f'<div class="hd"><a href="{url}" target="_blank" rel="noopener">{ticker}</a>'
        f'<span class="sv">Senti {senti:.2f}</span></div>'
        f"{name_html}"
        f'<img src="data:image/png;base64,{img_b64}" alt="{ticker}">'
        f"</div>"
    )


def build_html(
    sections: list[tuple[str, list[dict]]],
    meta: dict,
) -> str:
    """単体HTML（画像はbase64埋め込み）を生成する。

    sections: [(セクション見出し, [card,...]), ...]
      card = {"ticker", "name", "senti", "img_b64"}
    meta: {"run_at", "data_date", "total", "note"}
    """
    body_sections = []
    for title, cards in sections:
        cards_html = "".join(
            _card_html(c["ticker"], c.get("name", ""), c["senti"], c["img_b64"])
            for c in cards
        )
        body_sections.append(
            f'<h2>{title}（{len(cards)}件）</h2><div class="grid">{cards_html}</div>'
        )
    meta_line = (
        f"実行日時: {meta.get('run_at', '')} / データ日: {meta.get('data_date', '')} / "
        f"対象: {meta.get('total', '')}銘柄"
    )
    note = meta.get("note", "")
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>かいどきスキャン ミニチャート集</title>
<style>
  body {{ background:{BG}; color:{FG}; font-family: sans-serif; margin: 24px; }}
  h1 {{ font-size: 22px; }}
  h2 {{ font-size: 18px; margin-top: 36px; border-bottom: 1px solid {GRID}; padding-bottom: 6px; }}
  .meta {{ color: #9fb3c8; font-size: 13px; }}
  .note {{ color: #fbbf24; font-size: 12px; margin-top: 4px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 16px; }}
  .card {{ background: #10202f; border: 1px solid {GRID}; border-radius: 8px; padding: 10px; }}
  .hd {{ display: flex; justify-content: space-between; align-items: baseline; }}
  .hd a {{ color: #7dd3fc; font-weight: bold; font-size: 16px; text-decoration: underline; }}
  .sv {{ color: #c4b5fd; font-size: 13px; }}
  .nm {{ color: #9fb3c8; font-size: 12px; margin: 2px 0 6px; }}
  .card img {{ width: 100%; border-radius: 4px; }}
</style>
</head>
<body>
<h1>かいどきスキャン ミニチャート集</h1>
<div class="meta">{meta_line}</div>
<div class="note">{note}</div>
{''.join(body_sections)}
</body>
</html>
"""
