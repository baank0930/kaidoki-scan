"""かいどきスキャン - Streamlit アプリ

note「かいどきスキャン」のコンセプトを GitHub + Streamlit で再現したもの。
スキャンは画面上のボタンから手動実行する。

注意: 本来の Senti 指標は作者の有料インジケーターで計算式は非公開のため、
本アプリでは RSI(14) を Senti の近似として使用している（閾値 30 / 35 は共通）。
"""
from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from kaidoki import charts, engine, tickers as tkmod

BASE_DIR = Path(__file__).resolve().parent
RUNS_DIR = BASE_DIR / "runs"
RUNS_DIR.mkdir(exist_ok=True)

st.set_page_config(page_title="かいどきスキャン", page_icon="📈", layout="wide")

# 日本株の会社名（yfinance の longName は英語表記が多いため静的マップで補完）
JP_NAMES = {
    "4683.T": "LINEヤフー", "285A.T": "キオクシアホールディングス",
    "7013.T": "IHI", "7011.T": "三菱重工業", "1605.T": "INPEX",
    "8058.T": "三菱商事", "9984.T": "ソフトバンクグループ",
    "8001.T": "丸紅", "8031.T": "三井物産", "8308.T": "りそなホールディングス",
    "8306.T": "三菱UFJフィナンシャル・グループ",
    "8316.T": "三井住友フィナンシャルグループ", "7203.T": "トヨタ自動車",
    "6702.T": "富士通", "5803.T": "住友電気工業", "8035.T": "東京エレクトロン",
    "7974.T": "任天堂", "4452.T": "花王", "4751.T": "サイバーエージェント",
    "8544.T": "きらぼしFG", "4684.T": "オービック", "3626.T": "ソフトバンク",
}


# ---------------------------------------------------------------------------
# キャッシュ付きデータ取得
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600, show_spinner=False)
def get_prices(tickers_tuple: tuple[str, ...], period: str):
    return engine.download_prices(list(tickers_tuple), period=period)


@st.cache_data(ttl=86400, show_spinner=False)
def get_infos(tickers_tuple: tuple[str, ...]):
    return engine.fetch_info(list(tickers_tuple))


# ---------------------------------------------------------------------------
# ヘルパー
# ---------------------------------------------------------------------------

def resolve_names(tickers_df: pd.DataFrame, infos: dict) -> dict[str, str]:
    names: dict[str, str] = {}
    csv_names = dict(zip(tickers_df["ticker"], tickers_df["name"]))
    for t in tickers_df["ticker"]:
        name = (csv_names.get(t) or "").strip()
        if not name:
            name = JP_NAMES.get(t, "")
        if not name:
            info = infos.get(t, {})
            name = info.get("longName") or info.get("shortName") or ""
        names[t] = name
    return names


def rows_for(records: list[dict], names: dict[str, str]) -> pd.DataFrame:
    rows = []
    for r in records:
        rows.append({
            "銘柄": r["ticker"],
            "会社名": names.get(r["ticker"], ""),
            "Senti": round(r["senti"], 2),
            "株価": round(r["price"], 2),
            "直近5日最小": round(r["min_senti_recent"], 2),
            "直近上抜け日": r["last_cross"].date().isoformat() if r.get("last_cross") is not None else "",
            "Yahoo": charts.quote_url(r["ticker"]),
        })
    return pd.DataFrame(rows)


def save_run_history(result: dict, settings: dict) -> Path:
    run_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    def slim(records):
        return [
            {"ticker": r["ticker"], "senti": round(r["senti"], 2),
             "price": round(r["price"], 2),
             "last_cross": r["last_cross"].date().isoformat() if r.get("last_cross") is not None else ""}
            for r in records
        ]

    payload = {
        "run_at": run_at,
        "settings": settings,
        "counts": {
            "total": result["total"],
            "failed": result["failed"],
            "insufficient": [
                {"ticker": r["ticker"], "days": r["days"]} for r in result["insufficient"]
            ],
            "A": {"cond1": len(result["A"]["cond1"]), "cond2": len(result["A"]["cond2"]),
                  "cond3": len(result["A"]["cond3"]), "excluded": len(result["A"]["excluded"])},
            "B": {"cond1": len(result["B"]["cond1"]), "cond2": len(result["B"]["cond2"]),
                  "cond3": len(result["B"]["cond3"]), "excluded": len(result["B"]["excluded"])},
        },
        "A": {"cond1": slim(result["A"]["cond1"]), "cond2": slim(result["A"]["cond2"]),
              "cond3": slim(result["A"]["cond3"]),
              "excluded": [{"ticker": r["ticker"], "reason": r["reason"]} for r in result["A"]["excluded"]]},
        "B": {"cond1": slim(result["B"]["cond1"]), "cond2": slim(result["B"]["cond2"]),
              "cond3": slim(result["B"]["cond3"]),
              "excluded": [{"ticker": r["ticker"], "reason": r["reason"]} for r in result["B"]["excluded"]]},
    }
    path = RUNS_DIR / f"run_{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def build_excel(result: dict, names: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    sheets = {
        "ScanA_条件1": rows_for(result["A"]["cond1"], names),
        "ScanA_条件2": rows_for(result["A"]["cond2"], names),
        "ScanA_条件3": rows_for(result["A"]["cond3"], names),
        "ScanB_条件1": rows_for(result["B"]["cond1"], names),
        "ScanB_条件2": rows_for(result["B"]["cond2"], names),
        "ScanB_条件3": rows_for(result["B"]["cond3"], names),
        "除外理由": pd.DataFrame([
            {"Scan": s, "銘柄": r["ticker"], "会社名": names.get(r["ticker"], ""), "除外理由": r["reason"]}
            for s in ("A", "B") for r in result[s]["excluded"]
        ]),
        "MA1000不足": pd.DataFrame([
            {"銘柄": r["ticker"], "データ日数": r["days"]} for r in result["insufficient"]
        ]),
    }
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for sheet_name, df in sheets.items():
            df.to_excel(xw, sheet_name=sheet_name, index=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# サイドバー（スキャン設定）
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("⚙️ スキャン設定")
    thr_a = st.number_input("Scan A 閾値", min_value=1.0, max_value=99.0, value=30.0, step=1.0)
    thr_b = st.number_input("Scan B 閾値", min_value=1.0, max_value=99.0, value=35.0, step=1.0)
    lookback = st.number_input("条件1/2 の判定日数（営業日）", min_value=1, max_value=20, value=5, step=1)
    st.divider()
    st.subheader("条件3 財務チェック（ETFは対象外）")
    cr_thr = st.number_input("流動比率の基準（未満が悪い）", min_value=0.0, max_value=5.0, value=1.0, step=0.1)
    roe_thr = st.number_input("ROE の基準 %（未満が悪い）", min_value=0.0, max_value=50.0, value=3.0, step=0.5)
    bad_limit = st.number_input("悪い項目が何個以上で除外", min_value=1, max_value=3, value=2, step=1)
    st.divider()
    st.caption(
        "Senti は RSI(14) による近似（本来の Senti 指標は有料・計算式非公開）。"
        "前提: 株価 ≧ MA1000。データ1000営業日未満は「MA1000不足」として別掲。"
    )

settings = {
    "thr_a": float(thr_a), "thr_b": float(thr_b), "lookback": int(lookback),
    "cr_threshold": float(cr_thr), "roe_threshold": float(roe_thr) / 100.0,
    "bad_limit": int(bad_limit),
}

# ---------------------------------------------------------------------------
# メイン
# ---------------------------------------------------------------------------

st.title("📈 かいどきスキャン")
st.caption(
    "株価 ≧ MA1000（≒週足200MA）を前提に、Senti が閾値を下回って反発・上昇再開した銘柄を"
    "3段階（条件1 監視 → 条件2 反発 → 条件3 絞り込み）で抽出します。"
)

tickers_df = tkmod.load_tickers()
tab_scan, tab_chart, tab_tickers, tab_history = st.tabs(
    ["🔍 スキャン実行", "📊 ミニチャート集", "📋 銘柄リスト", "🕘 実行履歴"]
)

# ============================ スキャン実行 ============================
with tab_scan:
    st.subheader("スキャン実行（手動）")
    st.caption(f"対象銘柄: {len(tickers_df)}件（銘柄リストタブで編集できます）")
    if st.button("▶ スキャンを実行", type="primary", use_container_width=True):
        ticker_list = tickers_df["ticker"].tolist()
        with st.spinner("価格データを取得中...（初回は数十秒かかります）"):
            prices, failed = get_prices(tuple(ticker_list), "5y")
        scan_a = engine.run_scan(prices, settings["thr_a"], settings["lookback"])
        scan_b = engine.run_scan(prices, settings["thr_b"], settings["lookback"])
        need_info = sorted(
            {r["ticker"] for r in scan_a["cond2"]} | {r["ticker"] for r in scan_b["cond2"]}
        )
        with st.spinner(f"財務情報（条件2銘柄 {len(need_info)}件）を取得中..."):
            infos = get_infos(tuple(need_info))
        cond3_a, excl_a = engine.apply_condition3(
            scan_a["cond2"], infos, settings["cr_threshold"],
            settings["roe_threshold"], settings["bad_limit"],
        )
        cond3_b, excl_b = engine.apply_condition3(
            scan_b["cond2"], infos, settings["cr_threshold"],
            settings["roe_threshold"], settings["bad_limit"],
        )
        names = resolve_names(tickers_df, infos)
        data_dates = [r["data_date"] for r in scan_a["all"]]
        result = {
            "run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_date": max(data_dates).date().isoformat() if data_dates else "",
            "total": len(ticker_list),
            "failed": failed,
            "insufficient": scan_a["insufficient"],
            "below_ma1000": scan_a["below_ma1000"],
            "A": {"cond1": scan_a["cond1"], "cond2": scan_a["cond2"],
                  "cond3": cond3_a, "excluded": excl_a},
            "B": {"cond1": scan_b["cond1"], "cond2": scan_b["cond2"],
                  "cond3": cond3_b, "excluded": excl_b},
            "names": names,
            "prices": prices,
        }
        st.session_state["result"] = result
        save_run_history(result, settings)
        st.success(f"スキャン完了（{result['run_at']} / データ日 {result['data_date']}）")

    result = st.session_state.get("result")
    if result is None:
        st.info("「スキャンを実行」を押すと、銘柄リスト全件をスキャンします。")
    else:
        names = result["names"]
        c = st.columns(6)
        c[0].metric("対象", result["total"])
        c[1].metric(f"A 条件1 (≤{settings['thr_a']:.0f})", len(result["A"]["cond1"]))
        c[2].metric("A 条件2", len(result["A"]["cond2"]))
        c[3].metric("A 条件3", len(result["A"]["cond3"]))
        c[4].metric(f"B 条件1 (≤{settings['thr_b']:.0f})", len(result["B"]["cond1"]))
        c[5].metric("B 条件3", len(result["B"]["cond3"]))

        st.divider()
        sub_a, sub_b = st.tabs([f"Scan A（閾値 {settings['thr_a']:.0f}）", f"Scan B（閾値 {settings['thr_b']:.0f}）"])
        for tab, key in ((sub_a, "A"), (sub_b, "B")):
            with tab:
                for cond, label in (("cond1", "条件1（監視）"),
                                    ("cond2", "条件2（反発・上昇再開）"),
                                    ("cond3", "条件3（絞り込み済み）")):
                    with st.expander(f"{label}: {len(result[key][cond])}件", expanded=(cond == "cond3")):
                        df = rows_for(result[key][cond], names)
                        st.dataframe(
                            df, use_container_width=True, hide_index=True,
                            column_config={
                                "Yahoo": st.column_config.LinkColumn("Yahoo Finance", display_text="開く"),
                            } if not df.empty else None,
                        )

        st.divider()
        with st.expander(f"除外理由（条件2→3）: {len(result['A']['excluded']) + len(result['B']['excluded'])}件"):
            df_ex = pd.DataFrame([
                {"Scan": s, "銘柄": r["ticker"], "会社名": names.get(r["ticker"], ""), "除外理由": r["reason"]}
                for s in ("A", "B") for r in result[s]["excluded"]
            ])
            st.dataframe(df_ex, use_container_width=True, hide_index=True)

        with st.expander(f"MA1000不足（データ1000営業日未満）: {len(result['insufficient'])}件"):
            df_ins = pd.DataFrame([
                {"銘柄": r["ticker"], "データ日数": r["days"]} for r in result["insufficient"]
            ])
            st.dataframe(df_ins, use_container_width=True, hide_index=True)

        if result["failed"]:
            st.warning(f"データ取得失敗: {', '.join(result['failed'])}")
        st.caption(f"MA1000未満で前提から除外: {len(result['below_ma1000'])}件")

        st.download_button(
            "⬇ セクション別シート（Excel 8枚）",
            data=build_excel(result, names),
            file_name=f"kaidoki_sections_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

# ============================ ミニチャート集 ============================
with tab_chart:
    st.subheader("ミニチャート集（単体HTML）")
    result = st.session_state.get("result")
    if result is None:
        st.info("先に「スキャン実行」タブでスキャンを実行してください。")
    else:
        st.caption("条件1銘柄（Scan A/B の和集合）のチャートを base64 埋め込みの単体HTMLとして生成します。")
        if st.button("🖼 ミニチャート集HTMLを生成", type="primary"):
            names = result["names"]
            prices = result["prices"]
            union = sorted(
                {r["ticker"] for r in result["A"]["cond1"]}
                | {r["ticker"] for r in result["B"]["cond1"]}
            )
            by_ticker = {r["ticker"]: r for r in result["A"]["cond1"] + result["B"]["cond1"]}
            img_map: dict[str, str] = {}
            prog = st.progress(0, text="チャート生成中...")
            import base64 as _b64
            for i, t in enumerate(union):
                r = by_ticker[t]
                png = charts.make_chart_png(
                    t, names.get(t, ""), r["close"], r["senti_series"],
                    settings["thr_a"], settings["thr_b"],
                )
                img_map[t] = _b64.b64encode(png).decode()
                prog.progress((i + 1) / len(union), text=f"チャート生成中... {i + 1}/{len(union)}")
            prog.empty()

            def cards(records):
                return [
                    {"ticker": r["ticker"], "name": names.get(r["ticker"], ""),
                     "senti": r["senti"], "img_b64": img_map[r["ticker"]]}
                    for r in records
                ]

            sections = [
                (f"Scan A 条件1（閾値 {settings['thr_a']:.0f}・監視）", cards(result["A"]["cond1"])),
                (f"Scan A 条件2（反発・上昇再開）", cards(result["A"]["cond2"])),
                ("Scan A 条件3（絞り込み済み）", cards(result["A"]["cond3"])),
                (f"Scan B 条件1（閾値 {settings['thr_b']:.0f}・監視）", cards(result["B"]["cond1"])),
                ("Scan B 条件2（反発・上昇再開）", cards(result["B"]["cond2"])),
                ("Scan B 条件3（絞り込み済み）", cards(result["B"]["cond3"])),
            ]
            html = charts.build_html(sections, {
                "run_at": result["run_at"],
                "data_date": result["data_date"],
                "total": result["total"],
                "note": "Senti は RSI(14) による近似です。銘柄名クリックで Yahoo Finance の銘柄ページへ。",
            })
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = RUNS_DIR / f"minichart_{stamp}.html"
            out_path.write_text(html, encoding="utf-8")
            st.session_state["minichart_html"] = html
            st.session_state["minichart_path"] = str(out_path)
            st.success(f"生成完了: {out_path.name}（{len(union)}銘柄）")

        if st.session_state.get("minichart_html"):
            st.download_button(
                "⬇ ミニチャート集HTMLをダウンロード",
                data=st.session_state["minichart_html"],
                file_name=Path(st.session_state["minichart_path"]).name,
                mime="text/html",
            )
            st.caption("プレビュー（先頭3件）:")
            preview = (result["A"]["cond1"] + result["B"]["cond1"])[:3]
            seen = set()
            shown = 0
            for r in preview:
                if r["ticker"] in seen:
                    continue
                seen.add(r["ticker"])
                png = charts.make_chart_png(
                    r["ticker"], result["names"].get(r["ticker"], ""),
                    r["close"], r["senti_series"], settings["thr_a"], settings["thr_b"],
                )
                st.image(png, caption=r["ticker"], width=640)
                shown += 1
                if shown >= 3:
                    break

        st.divider()
        st.subheader("🔎 個別銘柄の詳細確認（yfinance・外部サイト不要）")
        st.caption("選択した銘柄のチャートと財務指標を yfinance から取得し、アプリ内で直接確認できます。")
        hit_tickers = list(dict.fromkeys(
            r["ticker"] for r in (result["A"]["cond1"] + result["B"]["cond1"])
        ))
        all_avail = [t for t in tickers_df["ticker"].tolist() if t in result["prices"]]
        ordered_choices = hit_tickers + [t for t in all_avail if t not in set(hit_tickers)]
        if ordered_choices:
            sel_t = st.selectbox(
                "銘柄を選択（条件1ヒット銘柄が先頭に並びます）",
                ordered_choices,
                format_func=lambda t: f"{t}  {result['names'].get(t, '')}".strip(),
            )
            s_close = result["prices"][sel_t]
            s_senti = engine.compute_senti(s_close)
            info_one = get_infos((sel_t,)).get(sel_t, {})
            disp_name = (
                result["names"].get(sel_t)
                or info_one.get("longName")
                or info_one.get("shortName")
                or ""
            )
            col_ch, col_info = st.columns([3, 2])
            with col_ch:
                png_one = charts.make_chart_png(
                    sel_t, disp_name, s_close, s_senti,
                    settings["thr_a"], settings["thr_b"],
                )
                st.image(png_one, use_container_width=True)
            with col_info:
                st.markdown(f"**{sel_t}** {disp_name}")
                st.markdown(f"[Yahoo Finance で開く ↗]({charts.quote_url(sel_t)})")
                cr = info_one.get("currentRatio")
                roe = info_one.get("returnOnEquity")
                fcf = info_one.get("freeCashflow")
                pe = info_one.get("trailingPE")
                pbr = info_one.get("priceToBook")
                dy = info_one.get("dividendYield")
                hi52 = info_one.get("fiftyTwoWeekHigh")
                lo52 = info_one.get("fiftyTwoWeekLow")
                qtype = info_one.get("quoteType") or "-"
                ma200_v = float(s_close.rolling(200).mean().iloc[-1]) if len(s_close) >= 200 else None
                ma1000_v = float(s_close.rolling(1000).mean().iloc[-1]) if len(s_close) >= 1000 else None
                detail_rows = [
                    ("種別", qtype),
                    ("最新株価", f"{float(s_close.iloc[-1]):,.2f}"),
                    ("最新Senti (RSI14)", f"{float(s_senti.iloc[-1]):.2f}"),
                    ("MA200 / MA1000", f"{ma200_v:,.2f} / {ma1000_v:,.2f}" if (ma200_v and ma1000_v) else "-"),
                    ("52週レンジ", f"{lo52:,.2f} 〜 {hi52:,.2f}" if (lo52 and hi52) else "-"),
                    ("PER / PBR", f"{pe:.1f}倍 / {pbr:.2f}倍" if (pe and pbr) else (f"{pe:.1f}倍 / -" if pe else "-")),
                    ("配当利回り", f"{dy * 100:.2f}%" if dy is not None and dy < 1 else (f"{dy:.2f}%" if dy is not None else "-")),
                    ("流動比率", f"{cr:.2f}" if cr is not None else "-（ETFまたはデータなし）"),
                    ("ROE", f"{roe * 100:.1f}%" if roe is not None else "-"),
                    ("FCF", f"{fcf / 1e8:,.1f} 億（通貨単位）" if fcf is not None else "-"),
                ]
                st.dataframe(
                    pd.DataFrame(detail_rows, columns=["項目", "値"]),
                    use_container_width=True, hide_index=True,
                )

# ============================ 銘柄リスト ============================
with tab_tickers:
    st.subheader("銘柄リストの管理")
    st.caption("tickers.csv に保存されます。GitHub に push すればバージョン管理できます。")
    edited = st.data_editor(
        tickers_df, num_rows="dynamic", use_container_width=True, key="ticker_editor",
        column_config={
            "ticker": st.column_config.TextColumn("ティッカー", required=True),
            "group": st.column_config.TextColumn("グループ"),
            "name": st.column_config.TextColumn("会社名（任意）"),
        },
    )
    col1, col2 = st.columns(2)
    with col1:
        if st.button("💾 保存する", type="primary", use_container_width=True):
            saved = tkmod.save_tickers(edited)
            st.success(f"{len(saved)}件を保存しました。")
            st.rerun()
    with col2:
        if st.button("↩ サンプル銘柄リストに戻す", use_container_width=True):
            tkmod.save_tickers(tkmod.default_tickers())
            st.success("サンプル銘柄リスト（177件）に戻しました。")
            st.rerun()

# ============================ 実行履歴 ============================
with tab_history:
    st.subheader("実行履歴")
    run_files = sorted(RUNS_DIR.glob("run_*.json"), reverse=True)
    if not run_files:
        st.info("まだ実行履歴がありません。スキャンを実行するとここに保存されます。")
    else:
        labels = [f.stem.replace("run_", "") for f in run_files]
        sel = st.selectbox("履歴を選択", labels)
        payload = json.loads((RUNS_DIR / f"run_{sel}.json").read_text(encoding="utf-8"))
        st.caption(f"実行日時: {payload['run_at']} / 設定: {payload['settings']}")
        cc = payload["counts"]
        st.write(
            f"対象 {cc['total']}件 / Scan A: 条件1 {cc['A']['cond1']} → 条件2 {cc['A']['cond2']} → "
            f"条件3 {cc['A']['cond3']}（除外 {cc['A']['excluded']}）/ "
            f"Scan B: 条件1 {cc['B']['cond1']} → 条件2 {cc['B']['cond2']} → "
            f"条件3 {cc['B']['cond3']}（除外 {cc['B']['excluded']}）"
        )
        for key in ("A", "B"):
            with st.expander(f"Scan {key} 条件3銘柄"):
                st.dataframe(pd.DataFrame(payload[key]["cond3"]), use_container_width=True, hide_index=True)
            with st.expander(f"Scan {key} 除外理由"):
                st.dataframe(pd.DataFrame(payload[key]["excluded"]), use_container_width=True, hide_index=True)
        with st.expander("MA1000不足"):
            st.dataframe(pd.DataFrame(cc["insufficient"]), use_container_width=True, hide_index=True)
