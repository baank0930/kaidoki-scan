"""銘柄リストの読み込み・保存を担当するモジュール。

銘柄リストは tickers.csv（ticker, group, name）としてプロジェクト直下に保存する。
GitHub に push すればそのままバージョン管理できる。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
TICKERS_CSV = BASE_DIR / "tickers.csv"

COLUMNS = ["ticker", "group", "name"]


def load_tickers(path: Path = TICKERS_CSV) -> pd.DataFrame:
    """銘柄リストを読み込む。なければ空のDataFrameを返す。"""
    if not Path(path).exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(path, dtype=str).fillna("")
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[COLUMNS]
    df["ticker"] = df["ticker"].str.strip()
    df = df[df["ticker"] != ""].drop_duplicates(subset=["ticker"], keep="first")
    return df.reset_index(drop=True)


def save_tickers(df: pd.DataFrame, path: Path = TICKERS_CSV) -> pd.DataFrame:
    """銘柄リストを保存する（重複・空行を除去して正規化）。"""
    df = df.copy()
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[COLUMNS].fillna("")
    df["ticker"] = df["ticker"].astype(str).str.strip().str.upper()
    df = df[df["ticker"] != ""].drop_duplicates(subset=["ticker"], keep="first")
    df.to_csv(path, index=False, encoding="utf-8")
    return df.reset_index(drop=True)


def default_tickers() -> pd.DataFrame:
    """サンプル銘柄リスト（米国株・ETF 149 + 日本株 28 = 177件）。"""
    us = [
        "VTI", "VT", "VOO", "VWO", "VXUS", "VONG", "VHT", "VDE", "VFH", "VCR",
        "VDC", "VIS", "VAW", "VGT", "VOX", "VPU", "VNQ", "VIG", "VGSH", "VTWO",
        "VTV", "MGV", "VONE", "SPCX", "AAPL", "AJG", "MSFT", "NVDA", "AMZN",
        "GOOGL", "META", "BRK.B", "LLY", "AVGO", "JPM", "TSLA", "WMT", "UNH",
        "XOM", "V", "MA", "COST", "PG", "HD", "JNJ", "ABBV", "CVX", "MRK",
        "BAC", "CRM", "ACN", "NFLX", "AMD", "PEP", "KO", "TMO", "ADBE", "ORCL",
        "WFC", "LIN", "MCD", "QCOM", "TXN", "DHR", "AMGN", "GE", "HON", "AMAT",
        "ISRG", "IBM", "GS", "CAT", "RTX", "SPGI", "BLK", "INTU", "AXP", "SYK",
        "VRTX", "REGN", "PLD", "LOW", "BKNG", "ADI", "ELV", "GILD", "MDLZ",
        "ETN", "CB", "T", "C", "PANW", "LRCX", "MU", "SLB", "HCA", "KLAC",
        "BMY", "DE", "ADP", "CME", "WELL", "ICE", "SNPS", "CDNS", "APH", "EOG",
        "TGT", "DUK", "NKE", "EQIX", "COP", "CRWD", "PYPL", "AEP", "CMG",
        "GLDM", "NDAQ", "SIRI", "NVS", "SHY", "BND", "PTON", "TLT", "PONY",
        "DVN", "BA", "SMCI", "OXY", "IONQ", "RIO", "RSP", "TSM", "BWXT", "CRUS",
        "ANET", "MS", "DELL", "QQQ", "ARM", "CW", "SOXL", "CLS", "POWL", "OKTA",
        "STLD", "SCHW", "RL", "EXPE",
    ]
    jp = [
        "4683.T", "285A.T", "7013.T", "7011.T", "247A.T", "1605.T", "8058.T",
        "9984.T", "1570.T", "8544.T", "8053.T", "8031.T", "5803.T", "8316.T",
        "6702.T", "7203.T", "8001.T", "8308.T", "8306.T", "3626.T", "314A.T",
        "2516.T", "4751.T", "4452.T", "8035.T", "4684.T", "7921.T", "7974.T",
    ]
    rows = [{"ticker": t, "group": "米国株・ETF", "name": ""} for t in us]
    rows += [{"ticker": t, "group": "日本株", "name": ""} for t in jp]
    return pd.DataFrame(rows, columns=COLUMNS)
