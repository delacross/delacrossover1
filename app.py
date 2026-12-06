import importlib
import os
from datetime import datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

import data.api_clients as _api_clients
import data.bet_tracker as _bet_tracker

importlib.reload(_api_clients)
importlib.reload(_bet_tracker)

from data import get_demo_live_matches, get_demo_pre_matches
from data.api_clients import ESPN_LEAGUES, ApiFootballClient, EspnPublicClient, TheOddsApiClient
from data.bet_tracker import BetTracker
from engine import LiveMatchInput, PreMatchInput, analyze_live_match, analyze_pre_match

load_dotenv()

st.set_page_config(
    page_title="1H Over 0.5 Soccer Edge Engine",
    page_icon="⚽",
    layout="wide",
)

tracker = BetTracker()

# --- Sidebar Configuration ---
st.sidebar.title("⚽ 1H Over 0.5 Engine")
data_mode = st.sidebar.radio(
    "Data Source",
    [
        "Free Live Feed (No Key Needed)",
        "Free-Tier Keys (API-Football / Odds API)",
        "Demo Mode (Sample Slate)",
    ],
    index=0,
)

selected_espn_leagues = list(ESPN_LEAGUES.keys())
if data_mode == "Free Live Feed (No Key Needed)":
    selected_espn_leagues = st.sidebar.multiselect(
        "Leagues",
        options=list(ESPN_LEAGUES.keys()),
        default=list(ESPN_LEAGUES.keys()),
        format_func=lambda k: ESPN_LEAGUES[k][0],
    )

def _get_secret(key: str) -> str:
    val = os.getenv(key, "")
    if val:
        return val
    try:
        return str(st.secrets.get(key, ""))
    except Exception:
        return ""


api_fb_key = _get_secret("API_FOOTBALL_KEY")
odds_api_key = _get_secret("THE_ODDS_API_KEY")

if data_mode == "Free-Tier Keys (API-Football / Odds API)":
    api_fb_key = st.sidebar.text_input("API-Football Key (100/day)", value=api_fb_key, type="password")
    odds_api_key = st.sidebar.text_input("The Odds API Key (500/mo)", value=odds_api_key, type="password")

st.sidebar.divider()
st.sidebar.subheader("Bankroll & Filters")
bankroll = st.sidebar.number_input("Bankroll ($)", min_value=50.0, value=1000.0, step=50.0)
min_edge = st.sidebar.slider("Min Edge % Filter", min_value=-5.0, max_value=10.0, value=2.0, step=0.5)
min_prob = st.sidebar.slider("Min Model Prob %", min_value=50.0, max_value=85.0, value=68.0, step=1.0)

st.sidebar.divider()
st.sidebar.caption(
    "**1H O0.5 Rule of Thumb:** At 1.35 odds, breakeven is 74.1%. "
    "Always watch for **RLM Warnings** (high public Over % + rising odds = sharp Under resistance)."
)

# --- Header ---
st.title("⚽ Soccer 1st Half Over 0.5 — Edge & Live Monitor")
st.caption("Combines 1H xG Poisson modeling, 1H goal consistency, public/sharp market signals, and live in-play pressure.")

tab_pre, tab_live, tab_mkt, tab_tracker = st.tabs(
    ["📋 Pre-Match Scanner", "⚡ Live In-Play Monitor", "📊 Market & Sharp Signals", "📈 Bet & CLV Tracker"]
)

# ==============================================================================
# DATA LOADING
# ==============================================================================
pre_matches = []
live_matches = []

if data_mode == "Free Live Feed (No Key Needed)":
    try:
        espn_pre, espn_live = EspnPublicClient().get_matches(selected_espn_leagues)
        pre_matches = espn_pre
        live_matches = espn_live
    except Exception as exc:
        st.warning(f"Free live feed error ({exc}). Falling back to Demo Mode.")
        pre_matches = get_demo_pre_matches()
        live_matches = get_demo_live_matches()
elif data_mode == "Free-Tier Keys (API-Football / Odds API)":
    fb_client = ApiFootballClient(api_fb_key)
    odds_client = TheOddsApiClient(odds_api_key)
    if not fb_client.is_configured and not odds_client.is_configured:
        st.info("Enter your free API-Football or The Odds API key in the sidebar, or switch to 'Free Live Feed (No Key Needed)'.")
        pre_matches = get_demo_pre_matches()
        live_matches = get_demo_live_matches()
    else:
        # Also pull ESPN free feed as base and enrich/check API-Football
        espn_pre, espn_live = EspnPublicClient().get_matches(selected_espn_leagues)
        pre_matches = espn_pre or get_demo_pre_matches()
        live_matches = espn_live
        try:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            raw_fixtures = fb_client.get_today_fixtures(today_str) if fb_client.is_configured else []
            fb_live = fb_client.get_live_1h_fixtures() if fb_client.is_configured else []
            st.success(f"API-Football connected: {len(raw_fixtures)} today fixtures, {len(fb_live)} live 1H matches.")
        except Exception as exc:
            st.warning(f"API-Football fetch issue ({exc}).")
else:
    pre_matches = get_demo_pre_matches()
    live_matches = get_demo_live_matches()

# ==============================================================================
# TAB 1: PRE-MATCH SCANNER
# ==============================================================================
with tab_pre:
    if not pre_matches:
        st.info("No upcoming pre-match fixtures found right now for the selected leagues. Try selecting more leagues or switching to Demo Mode.")
    results = [(m, analyze_pre_match(m)) for m in pre_matches]

    strong_count = sum(1 for _, r in results if r.confidence_tier == "A+ STRONG")
    value_count = sum(1 for _, r in results if r.confidence_tier == "B VALUE")
    rlm_count = sum(1 for _, r in results if r.market_signal == "RLM_WARNING")
    best_edge = max((r.edge_pct for _, r in results), default=0.0)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("A+ Strong Picks", strong_count, help="Best bets: Model probability >= 72% and Edge >= +4% with no sharp-money warning.")
    c2.metric("B Value Picks", value_count, help="Solid value bets: Model probability >= 68% and Edge >= +2%.")
    c3.metric("RLM Traps Flagged", rlm_count, help="Reverse Line Movement traps: Lots of casual bets on Over, but big/sharp bettors are pushing the odds the other way.")
    c4.metric("Top Edge %", f"{best_edge:+.2f}%", help="Highest advantage over the bookmaker's odds on today's slate. Positive % = good value.")

    rows = []
    for m, r in results:
        rows.append(
            {
                "League": m.league,
                "Match": f"{m.home_team} vs {m.away_team}",
                "Kickoff": m.kickoff_utc,
                "Model Prob %": round(r.model_prob * 100, 1),
                "Implied %": round(r.implied_prob * 100, 1),
                "Fair Odds": r.fair_odds,
                "Book Odds": r.book_odds,
                "Edge %": r.edge_pct,
                "Public/Money %": f"{m.public_ticket_pct:.0f}% / {m.public_money_pct:.0f}%",
                "Signal": r.market_signal,
                "Tier": r.confidence_tier,
                "Stake ($)": round(bankroll * (r.recommended_units / 100.0), 2),
            }
        )

    df_pre = pd.DataFrame(rows)
    filtered_df = df_pre[(df_pre["Edge %"] >= min_edge) & (df_pre["Model Prob %"] >= min_prob)]

    hdr_pre1, hdr_pre2 = st.columns([4, 1])
    hdr_pre1.subheader("Filtered Value Slate")
    with hdr_pre2.popover("ℹ️ What do these columns mean?", use_container_width=True):
        st.markdown(
            """
            - **Model Prob %**: Our app's estimated chance of at least 1 goal in the 1st half.
            - **Implied %**: The chance the bookmaker's odds suggest (`1 ÷ Book Odds`).
            - **Fair Odds**: What the odds *should* be based on our model. If **Book Odds > Fair Odds**, you're getting a good price.
            - **Edge %**: `Model Prob % - Implied %`. Positive means the bet has long-term value (+EV).
            - **Public/Money %**: `% of total bets` vs `% of total cash` on the Over.
            - **Signal**:
              - `SHARP_BACKED`: Big money agrees with the Over.
              - `STEAM_OVER`: Full-time Over 2.5 odds dropped fast, 1H Over 0.5 hasn't caught up yet.
              - `RLM_WARNING`: Public loves Over, but odds are rising (sharp bettors are on Under) — **Avoid**.
              - `NEUTRAL`: Balanced market action.
            - **Tier**: `A+ STRONG` (best), `B VALUE` (good), `PASS` (skip), `AVOID (RLM)` (trap).
            - **Stake ($)**: Recommended bet size based on your bankroll (Quarter-Kelly).
            """
        )
    if filtered_df.empty:
        st.info("No matches meet your current Min Edge % / Min Prob % filters. Showing full slate below.")
    else:
        st.dataframe(filtered_df, use_container_width=True, hide_index=True)

    with st.expander("View All Pre-Match Fixtures & Reasoning Breakdown", expanded=True):
        if pre_matches:
            st.dataframe(df_pre, use_container_width=True, hide_index=True)
            selected_label = st.selectbox(
                "Inspect Match Breakdown & Log Pick",
                [f"{m.home_team} vs {m.away_team} ({m.league})" for m in pre_matches],
            )
            idx = [f"{m.home_team} vs {m.away_team} ({m.league})" for m in pre_matches].index(selected_label)
            sel_m, sel_r = results[idx]

            col_a, col_b = st.columns([2, 1])
            with col_a:
                r_hdr1, r_hdr2 = st.columns([3, 1])
                r_hdr1.markdown(f"**Tier:** `{sel_r.confidence_tier}` | **Signal:** `{sel_r.market_signal}` | **1H λ:** `{sel_r.expected_1h_lambda}`")
                with r_hdr2.popover("ℹ️ Explain Reasoning"):
                    st.markdown(
                        """
                        - **1H λ (Lambda)**: Expected number of goals in the 1st half (e.g., `1.40` means 1.4 expected goals before halftime).
                        - **Poisson**: Standard math formula that turns Expected Goals (`λ`) into a % chance of at least 1 goal.
                        - **1H Consistency**: How often these two teams actually have a 1st-half goal in recent games (ignores 4-0 blowouts skewing averages).
                        - **League Base**: The average 1st-half goal rate for that league (e.g., Bundesliga ~77%, La Liga ~68%).
                        - **RLM Warning**: Public is betting Over, but odds went *up* — meaning sharp/pro bettors are betting Under.
                        - **FT O2.5 Steam Lag**: Full-Time Over 2.5 odds dropped sharply, so 1H Over 0.5 is likely underpriced.
                        """
                    )
                for reason in sel_r.reasons:
                    st.write(f"- {reason}")
            with col_b:
                stake_units = max(0.5, sel_r.recommended_units) if sel_r.recommended_units > 0 else 1.0
                if st.button("Log Pre-Match Pick to Tracker", key=f"log_pre_{sel_m.match_id}"):
                    tracker.add_bet(
                        match=f"{sel_m.home_team} vs {sel_m.away_team}",
                        league=sel_m.league,
                        mode="Pre-Match",
                        odds_taken=sel_m.current_odds,
                        closing_odds=sel_m.sharp_book_odds or sel_m.current_odds,
                        units=stake_units,
                        model_prob=sel_r.model_prob,
                        market_signal=sel_r.market_signal,
                        match_id=sel_m.match_id,
                    )
                    st.success("Logged to Bet & CLV Tracker!")
        else:
            st.write("No pre-match fixtures available.")

    with st.expander("🛠️ Custom Pre-Match 1H O0.5 Analyzer"):
        with st.form("custom_pre_form"):
            fc1, fc2, fc3 = st.columns(3)
            c_home = fc1.text_input("Home Team", "Liverpool")
            c_away = fc2.text_input("Away Team", "Aston Villa")
            c_league = fc3.text_input("League", "Premier League")

            c_hxg = fc1.number_input("Home 1H xG", 0.1, 2.5, 0.92, 0.05)
            c_hxga = fc1.number_input("Home 1H xGA", 0.1, 2.5, 0.48, 0.05)
            c_axg = fc2.number_input("Away 1H xG", 0.1, 2.5, 0.72, 0.05)
            c_axga = fc2.number_input("Away 1H xGA", 0.1, 2.5, 0.61, 0.05)
            c_hfreq = fc3.slider("Home 1H Goal Freq %", 30, 95, 80) / 100.0
            c_afreq = fc3.slider("Away 1H Goal Freq %", 30, 95, 75) / 100.0

            c_open = fc1.number_input("1H O0.5 Opening Odds", 1.10, 2.50, 1.36, 0.01)
            c_curr = fc2.number_input("1H O0.5 Current Odds", 1.10, 2.50, 1.38, 0.01)
            c_pub = fc3.slider("Public Ticket % on Over", 10, 95, 66)
            c_mon = fc3.slider("Public Money % on Over", 10, 95, 74)

            submitted = st.form_submit_button("Run 1H O0.5 Model")
            if submitted:
                custom_in = PreMatchInput(
                    match_id="custom-pre",
                    league=c_league,
                    home_team=c_home,
                    away_team=c_away,
                    kickoff_utc="Custom",
                    home_1h_xg=c_hxg,
                    home_1h_xga=c_hxga,
                    away_1h_xg=c_axg,
                    away_1h_xga=c_axga,
                    home_1h_goal_freq=c_hfreq,
                    away_1h_goal_freq=c_afreq,
                    opening_odds=c_open,
                    current_odds=c_curr,
                    public_ticket_pct=float(c_pub),
                    public_money_pct=float(c_mon),
                )
                cres = analyze_pre_match(custom_in)
                st.success(
                    f"**{cres.confidence_tier}** | Model Prob: **{cres.model_prob*100:.1f}%** | "
                    f"Fair Odds: **{cres.fair_odds:.2f}** | Edge: **{cres.edge_pct:+.2f}%** | "
                    f"Signal: `{cres.market_signal}`"
                )
                for rline in cres.reasons:
                    st.write(f"- {rline}")

# ==============================================================================
# TAB 2: LIVE IN-PLAY 1H MONITOR
# ==============================================================================
with tab_live:
    live_hdr1, live_hdr2, live_hdr3 = st.columns([3, 1, 1])
    live_hdr1.subheader("Live 1st Half In-Play Scanner (Target Window: 12'–35' at 0–0)")
    with live_hdr2.popover("ℹ️ Explain Live Stats", use_container_width=True):
        st.markdown(
            """
            - **Target Window (12'–35' at 0–0)**: Best time to bet 1H Over 0.5 live—odds have risen (often 1.75+), and you can see if teams are attacking.
            - **SOT (H-A)**: Shots on Target (Home - Away). More SOT = higher chance of a goal soon.
            - **Shots (H-A)**: Total shots attempted (Home - Away).
            - **Pre-Match 1H λ**: Expected 1st-half goals before kickoff (used as the baseline pace).
            - **Alerts**:
              - `LIVE TRIGGER`: Fast attacking pace + good live odds (+4% edge or more).
              - `WATCH / SMALL`: Mild value, watch closely.
              - `PASS`: Too slow ("Dead Half") or odds aren't good enough.
            """
        )
    if live_hdr3.button("🔄 Refresh Live Feed", use_container_width=True):
        st.rerun()

    if not live_matches:
        st.info("No matches are currently in the 1st Half across the selected leagues. Use the Live In-Play Calculator below or switch to Demo Mode to test live alerts.")
    else:
        live_rows = []
        for lm in live_matches:
            lr = analyze_live_match(lm)
            live_rows.append(
                {
                    "League": lm.league,
                    "Match": f"{lm.home_team} vs {lm.away_team}",
                    "Min": f"{lm.minute}'",
                    "Score": f"{lm.home_goals}-{lm.away_goals}",
                    "SOT (H-A)": f"{lm.home_shots_on_target}-{lm.away_shots_on_target}",
                    "Shots (H-A)": f"{lm.home_total_shots}-{lm.away_total_shots}",
                    "Live Odds": lm.live_1h_over05_odds,
                    "Model Prob %": round(lr.model_prob * 100, 1),
                    "Edge %": lr.edge_pct,
                    "Alert": lr.confidence_tier,
                    "Stake ($)": round(bankroll * (lr.recommended_units / 100.0), 2),
                }
            )

        st.dataframe(pd.DataFrame(live_rows), use_container_width=True, hide_index=True)

    if data_mode != "Demo Mode (Sample Slate)":
        other_live = EspnPublicClient().get_other_live_matches(selected_espn_leagues)
        if other_live:
            with st.expander(f"Currently Live in HT / 2nd Half ({len(other_live)} matches — 1H Market Closed)"):
                st.dataframe(pd.DataFrame(other_live), use_container_width=True, hide_index=True)

    with st.expander("⚡ Live In-Play Calculator (Test Any Live Match You're Watching)", expanded=True):
        with st.form("live_calc_form"):
            lc1, lc2, lc3, lc4 = st.columns(4)
            l_match = lc1.text_input("Match", "Inter vs AC Milan")
            l_min = lc2.slider("Minute (1H)", 1, 44, 20)
            l_lambda = lc3.number_input("Pre-Match 1H λ", 0.5, 2.5, 1.35, 0.05)
            l_odds = lc4.number_input("Live 1H O0.5 Odds", 1.15, 6.0, 1.90, 0.05)

            l_hsot = lc1.number_input("Home Shots on Target", 0, 15, 2)
            l_asot = lc2.number_input("Away Shots on Target", 0, 15, 2)
            l_hshots = lc3.number_input("Home Total Shots", 0, 25, 5)
            l_ashots = lc4.number_input("Away Total Shots", 0, 25, 4)

            l_red = st.checkbox("Red Card in 1st Half?")
            live_sub = st.form_submit_button("Evaluate Live Entry")
            if live_sub:
                live_in = LiveMatchInput(
                    match_id="custom-live",
                    league="Live",
                    home_team=l_match.split("vs")[0].strip() if "vs" in l_match else l_match,
                    away_team=l_match.split("vs")[1].strip() if "vs" in l_match else "Away",
                    minute=l_min,
                    home_goals=0,
                    away_goals=0,
                    pre_match_1h_lambda=l_lambda,
                    home_shots_on_target=l_hsot,
                    away_shots_on_target=l_asot,
                    home_total_shots=l_hshots,
                    away_total_shots=l_ashots,
                    live_1h_over05_odds=l_odds,
                    red_card_home=l_red,
                )
                lres = analyze_live_match(live_in)
                st.info(
                    f"**{lres.confidence_tier}** | Live Model Prob: **{lres.model_prob*100:.1f}%** | "
                    f"Fair Odds: **{lres.fair_odds:.2f}** | Edge: **{lres.edge_pct:+.2f}%** | "
                    f"Recommended Stake: **${bankroll * (lres.recommended_units / 100.0):.2f}**"
                )
                for rline in lres.reasons:
                    st.write(f"- {rline}")

# ==============================================================================
# TAB 3: MARKET & SHARP SIGNALS
# ==============================================================================
with tab_mkt:
    mkt_hdr1, mkt_hdr2 = st.columns([4, 1])
    mkt_hdr1.subheader("Public Tickets vs. Money % & Line Movement")
    with mkt_hdr2.popover("ℹ️ Explain Market Chart", use_container_width=True):
        st.markdown(
            """
            - **Public Ticket %**: Percentage of individual bets placed on Over (mostly casual bettors).
            - **Public Money %**: Percentage of total dollars/cash wagered on Over (shows where big/sharp bettors are putting money).
            - **Why it matters**: If 80% of *bets* are on Over, but only 50% of the *money* is on Over, big bettors are on the Under!
            """
        )
    if pre_matches:
        fig = go.Figure()
        match_names = [f"{m.home_team} vs {m.away_team}" for m in pre_matches]
        fig.add_trace(go.Bar(name="Public Ticket % (Over)", x=match_names, y=[m.public_ticket_pct for m in pre_matches]))
        fig.add_trace(go.Bar(name="Public Money % (Over)", x=match_names, y=[m.public_money_pct for m in pre_matches]))
        fig.update_layout(barmode="group", yaxis_title="Percentage (%)", height=380)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No pre-match fixtures loaded for market comparison.")

    st.markdown(
        """
        **How to read this chart:**
        - **Money % > Ticket % + Odds Shortening** $\\to$ **Sharp Backed** (big bettors agree with the Over).
        - **High Ticket % (70%+) + Odds Drifting UP** $\\to$ **RLM Warning** (public is on Over, but sharp money is resisting on Under 0.5).
        """
    )

# ==============================================================================
# TAB 4: BET & CLV TRACKER / PICKS & OUTCOMES HISTORY
# ==============================================================================
with tab_tracker:
    trk_hdr1, trk_hdr2 = st.columns([4, 1])
    trk_hdr1.subheader("Picks & Outcomes History (Auto-Settled + CLV)")
    with trk_hdr2.popover("ℹ️ Explain Tracker Stats", use_container_width=True):
        st.markdown(
            """
            - **Win Rate**: % of settled picks that won.
            - **Net Units**: Total profit or loss in betting units (`1u` = 1% of bankroll).
            - **ROI %**: Return on Investment (`Net Units ÷ Total Units Staked`).
            - **Avg CLV % (Closing Line Value)**: Measures if you beat the closing odds before kickoff. Positive CLV means you're beating the market long-term!
            - **Auto-Settle**: Automatically checks ESPN for 1st-half goals and marks picks `WON` or `LOST`.
            """
        )

    # Auto-settle pending picks when using live feed
    auto_col1, auto_col2 = st.columns([3, 1])
    with auto_col2:
        force_sync = st.button("🔄 Auto-Settle Pending Picks", use_container_width=True)
    if data_mode != "Demo Mode (Sample Slate)" or force_sync:
        try:
            newly_settled = tracker.auto_settle_pending(EspnPublicClient())
            if newly_settled > 0:
                auto_col1.success(f"Auto-settled {newly_settled} pending pick(s) from live/completed 1H results!")
        except Exception as exc:
            if force_sync:
                auto_col1.warning(f"Auto-settle check failed: {exc}")

    summ = tracker.summary()
    t1, t2, t3, t4, t5, t6 = st.columns(6)
    t1.metric("Total Picks", summ["total_bets"])
    t2.metric("Settled", summ["settled"])
    t3.metric("Win Rate", f"{summ['win_rate']:.1f}%")
    t4.metric("Net Units", f"{summ['net_units']:+.2f}u")
    t5.metric("ROI %", f"{summ['roi_pct']:+.2f}%")
    t6.metric("Avg CLV", f"{summ['avg_clv_pct']:+.2f}%")

    bets = tracker.load_bets()
    if not bets:
        st.info("No picks logged yet. Log a pick from the Pre-Match Scanner tab to start tracking outcomes, ROI & CLV.")
    else:
        df_bets = pd.DataFrame(bets)
        if "outcome_detail" not in df_bets.columns:
            df_bets["outcome_detail"] = ""

        # Cumulative Profit Curve for settled picks
        settled_df = df_bets[df_bets["status"].isin(["WON", "LOST"])].copy()
        if not settled_df.empty:
            settled_df["cum_units"] = settled_df["profit_units"].cumsum()
            fig_pnl = go.Figure()
            fig_pnl.add_trace(
                go.Scatter(
                    x=list(range(1, len(settled_df) + 1)),
                    y=settled_df["cum_units"],
                    mode="lines+markers",
                    name="Cumulative Units",
                    text=settled_df["match"] + " (" + settled_df["status"] + ")",
                )
            )
            fig_pnl.update_layout(
                title="Cumulative Profit (Units)",
                xaxis_title="Settled Pick #",
                yaxis_title="Net Units",
                height=280,
            )
            st.plotly_chart(fig_pnl, use_container_width=True)

        # Filter & History Table
        status_filter = st.multiselect(
            "Filter Outcomes",
            options=["WON", "LOST", "PENDING"],
            default=["WON", "LOST", "PENDING"],
        )
        view_df = df_bets[df_bets["status"].isin(status_filter)] if status_filter else df_bets
        display_cols = [
            c
            for c in [
                "timestamp",
                "match",
                "league",
                "mode",
                "odds_taken",
                "closing_odds",
                "units",
                "status",
                "outcome_detail",
                "profit_units",
                "market_signal",
            ]
            if c in view_df.columns
        ]
        st.dataframe(view_df[display_cols].iloc[::-1], use_container_width=True, hide_index=True)

        st.download_button(
            "⬇️ Export Picks & Outcomes History (CSV)",
            data=df_bets.to_csv(index=False).encode("utf-8"),
            file_name="1h_o05_picks_history.csv",
            mime="text/csv",
        )

        pending = [b for b in bets if b["status"] == "PENDING"]
        if pending:
            with st.expander("Manual Override (Settle Pending Pick Manually)"):
                sel_bet_id = st.selectbox("Select Pending Bet", [f"{b['id']} | {b['match']} @ {b['odds_taken']}" for b in pending])
                bid = sel_bet_id.split(" | ")[0]
                sc1, sc2, sc3 = st.columns(3)
                new_close = sc1.number_input("Closing Odds", 1.05, 10.0, 1.35, 0.01, key="settle_close")
                if sc2.button("Mark WON"):
                    tracker.update_status(bid, "WON", closing_odds=new_close, outcome_detail="Manual WON")
                    st.rerun()
                if sc3.button("Mark LOST"):
                    tracker.update_status(bid, "LOST", closing_odds=new_close, outcome_detail="Manual LOST")
                    st.rerun()
