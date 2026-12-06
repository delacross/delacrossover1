from data.api_clients import EspnPublicClient, american_to_decimal
from data.bet_tracker import BetTracker
from engine import LiveMatchInput, PreMatchInput, analyze_live_match, analyze_pre_match


def test_pre_match_strong_value():
    m = PreMatchInput(
        match_id="t1",
        league="Bundesliga",
        home_team="Leverkusen",
        away_team="Stuttgart",
        kickoff_utc="17:30",
        home_1h_xg=0.98,
        home_1h_xga=0.45,
        away_1h_xg=0.76,
        away_1h_xga=0.68,
        home_1h_goal_freq=0.84,
        away_1h_goal_freq=0.78,
        league_1h_goal_rate=0.77,
        home_1h_shots_on_target=2.8,
        away_1h_shots_on_target=2.1,
        tactical_tempo_factor=1.10,
        opening_odds=1.34,
        current_odds=1.36,
        public_ticket_pct=65.0,
        public_money_pct=78.0,
    )
    res = analyze_pre_match(m)
    assert res.model_prob > 0.75
    assert res.edge_pct > 0
    assert res.confidence_tier in ("A+ STRONG", "B VALUE")


def test_pre_match_rlm_warning_blocks_bet():
    m = PreMatchInput(
        match_id="t2",
        league="La Liga",
        home_team="Real Madrid",
        away_team="Getafe",
        kickoff_utc="20:00",
        home_1h_xg=0.75,
        home_1h_xga=0.30,
        away_1h_xg=0.25,
        away_1h_xga=0.50,
        home_1h_goal_freq=0.70,
        away_1h_goal_freq=0.55,
        opening_odds=1.34,
        current_odds=1.42,
        public_ticket_pct=82.0,
        public_money_pct=50.0,
    )
    res = analyze_pre_match(m)
    assert res.market_signal == "RLM_WARNING"
    assert res.confidence_tier == "AVOID (RLM)"
    assert res.recommended_units == 0.0


def test_live_high_pressure_trigger():
    lm = LiveMatchInput(
        match_id="l1",
        league="Premier League",
        home_team="Arsenal",
        away_team="Brighton",
        minute=19,
        home_goals=0,
        away_goals=0,
        pre_match_1h_lambda=1.42,
        home_shots_on_target=3,
        away_shots_on_target=1,
        home_total_shots=7,
        away_total_shots=3,
        live_1h_xg_so_far=0.82,
        live_1h_over05_odds=1.90,
    )
    res = analyze_live_match(lm)
    assert res.confidence_tier == "LIVE TRIGGER"
    assert res.edge_pct >= 4.0
    assert res.recommended_units > 0


def test_live_already_scored():
    lm = LiveMatchInput(
        match_id="l2",
        league="Eredivisie",
        home_team="Ajax",
        away_team="Feyenoord",
        minute=25,
        home_goals=1,
        away_goals=0,
        pre_match_1h_lambda=1.40,
        home_shots_on_target=2,
        away_shots_on_target=1,
        home_total_shots=4,
        away_total_shots=3,
    )
    res = analyze_live_match(lm)
    assert res.model_prob == 1.0
    assert res.market_signal == "SETTLED_WIN"


def test_american_to_decimal():
    assert american_to_decimal("-110") == 1.909
    assert american_to_decimal("+100") == 2.0
    assert american_to_decimal("+150") == 2.5


def test_is_first_half_clock():
    assert EspnPublicClient.is_first_half_clock("17'") is True
    assert EspnPublicClient.is_first_half_clock("45'+2'") is True
    assert EspnPublicClient.is_first_half_clock("46'") is False
    assert EspnPublicClient.is_first_half_clock("90'+3'") is False


def test_auto_settle_pending(tmp_path):
    class MockEspn:
        def check_1h_outcome(self, match_id, match_name, date_yyyymmdd=None):
            if "Arsenal" in match_name:
                return "WON", "1H Goal at 14'"
            return "LOST", "0-0 in 1st Half"

    tracker = BetTracker(path=tmp_path / "bets.json")
    tracker.add_bet("Arsenal vs Brighton", "Premier League", "Pre-Match", 1.40, 1.35, 2.0, 0.78, "SHARP_BACKED")
    tracker.add_bet("Torino vs Lecce", "Serie A", "Pre-Match", 1.50, 1.50, 1.0, 0.65, "NEUTRAL")

    settled = tracker.auto_settle_pending(MockEspn())
    assert settled == 2
    summ = tracker.summary()
    assert summ["settled"] == 2
    assert summ["win_rate"] == 50.0
    assert summ["net_units"] == -0.2  # +0.80 - 1.00 = -0.20


def test_heavy_favorite_mismatch_boosts_prob():
    base = PreMatchInput(
        match_id="fav-1",
        league="Bundesliga",
        home_team="Bayern",
        away_team="Bochum",
        kickoff_utc="14:30",
        home_1h_xg=0.80,
        home_1h_xga=0.40,
        away_1h_xg=0.45,
        away_1h_xga=0.60,
        home_1h_goal_freq=0.75,
        away_1h_goal_freq=0.70,
        fav_moneyline_odds=None,
    )
    with_fav = PreMatchInput(
        **{**base.__dict__, "fav_moneyline_odds": 1.32},
    )
    r_base = analyze_pre_match(base)
    r_fav = analyze_pre_match(with_fav)
    assert r_fav.model_prob > r_base.model_prob
    assert any("Heavy Favorite Mismatch" in r for r in r_fav.reasons)


def test_live_corner_surge_boosts_prob():
    base_live = LiveMatchInput(
        match_id="c1",
        league="Premier League",
        home_team="Liverpool",
        away_team="Brentford",
        minute=20,
        home_goals=0,
        away_goals=0,
        pre_match_1h_lambda=1.35,
        home_shots_on_target=1,
        away_shots_on_target=0,
        home_total_shots=4,
        away_total_shots=1,
        home_corners=1,
        away_corners=0,
        live_1h_over05_odds=1.90,
    )
    with_corners = LiveMatchInput(
        **{**base_live.__dict__, "home_corners": 5, "away_corners": 1},
    )
    r_base = analyze_live_match(base_live)
    r_corn = analyze_live_match(with_corners)
    assert r_corn.model_prob > r_base.model_prob
    assert any("Live Corner Surge" in r for r in r_corn.reasons)


def test_ml_steam_lag_signal():
    m = PreMatchInput(
        match_id="ml-1",
        league="Serie A",
        home_team="Napoli",
        away_team="Udinese",
        kickoff_utc="18:00",
        home_1h_xg=0.78,
        home_1h_xga=0.38,
        away_1h_xg=0.45,
        away_1h_xga=0.58,
        home_1h_goal_freq=0.74,
        away_1h_goal_freq=0.68,
        opening_odds=1.38,
        current_odds=1.38,
        fav_ml_open_odds=1.80,
        fav_moneyline_odds=1.62,
    )
    res = analyze_pre_match(m)
    assert res.market_signal == "ML_STEAM_LAG"
    assert any("ML Steam Lag" in r for r in res.reasons)
