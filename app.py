"""かいどきスキャン - シンプル1画面 Streamlit アプリ"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import streamlit as st

import scanner

st.set_page_config(page_title="かいどきスキャン", page_icon="📈", layout="wide")


# ---------------------------------------------------------------------------
# キャッシュ（価格データは1時間、企業財務情報は24時間保持）
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600, show_spinner=False)
def cached_prices(tickers: tuple[str, ...]):
    return scanner.download_prices(list(tickers), period="5y")


@st.cache_data(ttl=86400, show_spinner=False)
def cached_infos(tickers: tuple[str, ...]):
    return scanner.fetch_infos(list(tickers))


@st.cache_data(ttl=3600, show_spinner=False)
def cached_chart(ticker: str, as_of_str: str, close_vals: tuple, close_idx: tuple, senti_vals: tuple) -> bytes:
    idx = pd.DatetimeIndex(close_idx)
    c = pd.Series(list(close_vals), index=idx)
    s = pd.Series(list(senti_vals), index=idx)
    return scanner.make_chart_png(c, s)


def render_chart_grid(items: list[dict], as_of_key: str, cols_per_row: int = 3):
    """銘柄リストをカード＋ミニチャートのグリッドで表示する。"""
    for i in range(0, len(items), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, r in zip(cols, items[i : i + cols_per_row]):
            with col:
                with st.container(border=True):
                    badge = r.get("badge", "")
                    badge_md = f" `{badge}`" if badge else ""
                    url = scanner.quote_url(r["ticker"])
                    st.markdown(
                        f"**[{r['ticker']} ↗]({url})**{badge_md}　"
                        f"<span style='color:#94a3b8;font-size:0.9em'>{r.get('name','')}</span>",
                        unsafe_allow_html=True,
                    )
                    st.caption(f"Senti **{r['senti']:.2f}** ／ 終値 {r['price']:,.2f}")
                    c_tail = r["close"].iloc[-460:]
                    s_tail = r["senti_series"].iloc[-460:]
                    png = cached_chart(
                        r["ticker"], as_of_key,
                        tuple(c_tail.values), tuple(c_tail.index), tuple(s_tail.values),
                    )
                    st.image(png, use_container_width=True)


def make_df(items: list[dict], include_reason: bool = False) -> pd.DataFrame:
    rows = []
    for r in items:
        row = {
            "ティッカー": r["ticker"],
            "銘柄名": r.get("name", ""),
            "Senti": round(r["senti"], 2),
            "終値": round(r["price"], 2),
        }
        if include_reason:
            row["除外理由"] = r.get("reason", "")
        row["Yahoo Finance"] = scanner.quote_url(r["ticker"])
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# ヘッダー & 操作バー（1画面完結）
# ---------------------------------------------------------------------------

st.title("📈 かいどきスキャン")
st.caption(
    "長期上昇トレンド（株価 ≧ MA1000）にある日米株・ETFから、"
    "一時的な売られすぎ（Senti 30 / 35 未満）からの反発タイミングだけを抽出します。"
)

tickers_df = scanner.load_tickers()

ctrl1, ctrl2, ctrl3 = st.columns([2, 2, 2])
with ctrl1:
    mode = st.radio(
        "基準日", ["最新（直近終値）", "過去日を指定（検証用）"],
        horizontal=True, label_visibility="collapsed",
    )
with ctrl2:
    as_of_date = None
    if mode == "過去日を指定（検証用）":
        picked = st.date_input("データ基準日", value=date(2026, 11, 30), label_visibility="collapsed")
        as_of_date = picked.strftime("%Y-%m-%d")
with ctrl3:
    run_clicked = st.button("▶ スキャン実行", type="primary", use_container_width=True)

if run_clicked:
    st.session_state["has_scanned"] = True

if not st.session_state.get("has_scanned"):
    st.info(
        f"対象銘柄 **{len(tickers_df)}件**（米国株・ETF＋日本株）。"
        "上の **「▶ スキャン実行」** を押すと最新データで判定します。"
    )
else:
    with st.spinner("Yahoo Finance から株価データを取得・判定中..."):
        prices, failed = cached_prices(tuple(tickers_df["ticker"].tolist()))
        scan = scanner.run_scan_pipeline(prices, tickers_df, cached_infos, as_of=as_of_date)

    # ---- 1. サマリー（3段階の絞り込み） ----
    st.markdown(
        f"**データ基準日: `{scan['data_date']}`**　｜　"
        f"判定対象 {scan['total_checked']}銘柄（MA1000未満で対象外: {scan['below_ma1000_count']}件 ／ "
        f"MA1000日数不足: {len(scan['insufficient'])}件 ／ 取得失敗: {len(failed)}件）"
    )

    s_col1, s_col2 = st.columns(2)
    with s_col1:
        with st.container(border=True):
            st.markdown("##### Scan A（深い押し目：Senti 30）")
            m1, m2, m3 = st.columns(3)
            m1.metric("① 監視候補", f"{len(scan['A']['cond1'])} 銘柄", help="直近5営業日以内に Senti < 30")
            m2.metric("② 反発候補", f"{len(scan['A']['cond2'])} 銘柄", help="直近3営業日以内に30を上抜け")
            m3.metric("③ 最終候補", f"{len(scan['A']['cond3'])} 銘柄", help="週足上向き＋財務チェック通過")
    with s_col2:
        with st.container(border=True):
            st.markdown("##### Scan B（浅い押し目：Senti 35）")
            m1, m2, m3 = st.columns(3)
            m1.metric("① 監視候補", f"{len(scan['B']['cond1'])} 銘柄", help="直近5営業日以内に Senti < 35")
            m2.metric("② 反発候補", f"{len(scan['B']['cond2'])} 銘柄", help="直近3営業日以内に35を上抜け")
            m3.metric("③ 最終候補", f"{len(scan['B']['cond3'])} 銘柄", help="週足上向き＋財務チェック通過")

    st.caption(
        "💡 **元の設計思想**: 毎日候補をひねり出すのではなく、「売られすぎ→反発」が起きた日だけ最終候補が点灯します。"
        "相場が落ち着いている日は 0〜数件になるのが正常な挙動です。"
    )

    # ---- 2. 最終候補（買いどき点灯）ミニチャート ----
    st.subheader(f"🎯 最終候補（{len(scan['final'])}銘柄）")
    st.caption(
        "チャート上段: 株価（水色）・MA200（白） ／ 下段: Senti（緑）、赤破線=30・35、"
        "黄丸=過去の反発サイン、黄緑縦線=直近サイン。銘柄名クリックで Yahoo Finance へ移動します。"
    )
    if scan["final"]:
        render_chart_grid(scan["final"], scan["data_date"], cols_per_row=3)
    else:
        st.success(
            "現在、最終候補（反発確定サイン）は **0銘柄** です — 新しい押し目または反発待ちの局面です。"
            "（過去日モードで `2026-11-30` や `2026-11-27` を選ぶと、押し目局面での点灯例を確認できます）"
        )

    # ---- 3. 監視候補・押し目接近中（反発待ちスタンバイ） ----
    final_set = {r["ticker"] for r in scan["final"]}
    standby = [
        {**r, "badge": "30割れ監視" if r["senti"] < 30 else ("35割れ監視" if r["senti"] < 35 else "条件1監視")}
        for r in scan["B"]["cond1"]
        if r["ticker"] not in final_set
    ]
    if standby:
        st.subheader(f"👀 監視候補・反発待ち（{len(standby)}銘柄）")
        st.caption("直近5営業日以内に Senti 35（または30）を下回った銘柄です。ここからラインを上抜けると反発候補に進みます。")
        render_chart_grid(standby[:9], scan["data_date"], cols_per_row=3)
    elif not scan["final"]:
        st.subheader("👀 Sentiが低い順トップ6（押し目接近チェック）")
        st.caption("MA1000以上の銘柄のうち、現在 Senti が低く押し目水準（35）に近い銘柄です。")
        render_chart_grid(scan["near_dip"][:6], scan["data_date"], cols_per_row=3)

    st.divider()

    # ---- 4. 詳細テーブル・HTML保存（折りたたみでスッキリ収納） ----
    with st.expander("📋 段階別の全リスト・除外理由・MA1000不足を見る"):
        link_cfg = {"Yahoo Finance": st.column_config.LinkColumn("Yahoo Finance", display_text="開く")}
        t1, t2, t3, t4 = st.tabs(["Scan A（Senti 30）", "Scan B（Senti 35）", "条件3 除外理由", "MA1000不足・取得失敗"])
        with t1:
            st.markdown(f"**最終候補（{len(scan['A']['cond3'])}）**")
            df = make_df(scan["A"]["cond3"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
            st.markdown(f"**反発候補（{len(scan['A']['cond2'])}）**")
            df = make_df(scan["A"]["cond2"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
            st.markdown(f"**監視候補（{len(scan['A']['cond1'])}）**")
            df = make_df(scan["A"]["cond1"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
        with t2:
            st.markdown(f"**最終候補（{len(scan['B']['cond3'])}）**")
            df = make_df(scan["B"]["cond3"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
            st.markdown(f"**反発候補（{len(scan['B']['cond2'])}）**")
            df = make_df(scan["B"]["cond2"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
            st.markdown(f"**監視候補（{len(scan['B']['cond1'])}）**")
            df = make_df(scan["B"]["cond1"])
            st.dataframe(df, use_container_width=True, hide_index=True, column_config=link_cfg if not df.empty else None)
        with t3:
            excl_union = {r["ticker"]: r for r in (scan["A"]["excluded"] + scan["B"]["excluded"])}
            df_ex = make_df(list(excl_union.values()), include_reason=True)
            if df_ex.empty:
                st.caption("除外された銘柄はありません。")
            else:
                st.dataframe(df_ex, use_container_width=True, hide_index=True, column_config=link_cfg)
        with t4:
            st.markdown(f"**MA1000不足（上場1000営業日未満: {len(scan['insufficient'])}件）**")
            st.dataframe(pd.DataFrame(scan["insufficient"]), use_container_width=True, hide_index=True)
            if failed:
                st.warning(f"データ取得失敗: {', '.join(failed)}")

    html_report = scanner.build_html_report(scan, failed)
    st.download_button(
        "⬇ ミニチャート付き単体HTMLを保存",
        data=html_report,
        file_name=f"kaidoki_scan_{scan['data_date']}.html",
        mime="text/html",
    )

# ---- 5. 対象銘柄の編集（常時最下部に折りたたみ） ----
with st.expander(f"⚙️ 対象銘柄リストの編集（現在 {len(tickers_df)}銘柄）"):
    st.caption("日本株は末尾に `.T` を付けます（例: `7203.T`）。保存すると `tickers.csv` が更新されます。")
    edited_df = st.data_editor(
        tickers_df, num_rows="dynamic", use_container_width=True, hide_index=True,
        column_config={
            "ticker": st.column_config.TextColumn("ティッカー", required=True),
            "group": st.column_config.TextColumn("グループ"),
            "name": st.column_config.TextColumn("銘柄名（任意）"),
        },
    )
    if st.button("💾 銘柄リストを保存"):
        saved = scanner.save_tickers(edited_df)
        st.cache_data.clear()
        st.success(f"{len(saved)}銘柄を保存しました。")
        st.rerun()
