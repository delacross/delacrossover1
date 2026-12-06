import math
from typing import List, Tuple

from engine.models import LiveMatchInput, PredictionResult, PreMatchInput


def _clamp(val: float, low: float, high: float) -> float:
    return max(low, min(high, val))


def _kelly_units(prob: float, decimal_odds: float, fraction: float = 0.25, max_units: float = 3.0) -> Tuple[float, float]:
    """Return (kelly_fraction_of_bankroll, recommended_units_on_100u_scale)."""
    if decimal_odds <= 1.01 or prob <= 0.0:
        return 0.0, 0.0
    b = decimal_odds - 1.0
    full_kelly = (prob * decimal_odds - 1.0) / b
    if full_kelly <= 0.0:
        return 0.0, 0.0
    frac_kelly = min(full_kelly * fraction, max_units / 100.0)
    units = round(frac_kelly * 100.0, 2)
    return round(frac_kelly, 4), units


def _evaluate_market_signals(data: PreMatchInput) -> Tuple[str, float, List[str]]:
    """
    Analyze public ticket %, money %, line movement, and FT Over 2.5 correlation.
    Returns (signal_label, probability_adjustment, reasons).
    """
    reasons: List[str] = []
    odds_drift = data.current_odds - data.opening_odds
    money_gap = data.public_money_pct - data.public_ticket_pct
    ft_drop = data.ft_over25_open_odds - data.ft_over25_curr_odds

    # 1. Reverse Line Movement (RLM): Heavy public Over tickets, yet odds drift UP (market fading Over)
    if data.public_ticket_pct >= 70.0 and odds_drift >= 0.04:
        reasons.append(
            f"RLM Warning: {data.public_ticket_pct:.0f}% public tickets on Over, "
            f"yet odds drifted {data.opening_odds:.2f} -> {data.current_odds:.2f} (sharp Under resistance)."
        )
        return "RLM_WARNING", -0.045, reasons

    # 2. Sharp-backed move: Money % significantly exceeds Ticket % and odds shortened
    if money_gap >= 10.0 and odds_drift <= -0.02:
        reasons.append(
            f"Sharp Money: Money ({data.public_money_pct:.0f}%) leads Tickets ({data.public_ticket_pct:.0f}%), "
            f"odds steamed {data.opening_odds:.2f} -> {data.current_odds:.2f}."
        )
        return "SHARP_BACKED", 0.018, reasons

    # 3. Full-Time Over 2.5 steam lag: FT O2.5 dropped sharply while 1H O0.5 stayed flat
    if ft_drop >= 0.08 and odds_drift >= -0.01:
        reasons.append(
            f"FT O2.5 Steam Lag: FT Over 2.5 dropped {data.ft_over25_open_odds:.2f} -> {data.ft_over25_curr_odds:.2f}, "
            f"1H O0.5 has not fully adjusted yet."
        )
        return "STEAM_OVER", 0.015, reasons

    # 4. Moneyline Steam Lag: Favorite ML shortened sharply while 1H O0.5 stayed flat
    if data.fav_ml_open_odds is not None and data.fav_moneyline_odds is not None:
        ml_drop = data.fav_ml_open_odds - data.fav_moneyline_odds
        if ml_drop >= 0.12 and odds_drift >= -0.01:
            reasons.append(
                f"ML Steam Lag: Favorite ML shortened {data.fav_ml_open_odds:.2f} -> {data.fav_moneyline_odds:.2f} "
                f"while 1H O0.5 stayed flat."
            )
            return "ML_STEAM_LAG", 0.015, reasons

    # 4. Sharp-book vs retail-book discrepancy
    if data.sharp_book_odds is not None and data.current_odds - data.sharp_book_odds >= 0.05:
        reasons.append(
            f"Soft Retail Line: Sharp book sits at {data.sharp_book_odds:.2f} vs current {data.current_odds:.2f}."
        )
        return "SHARP_BACKED", 0.012, reasons

    reasons.append("Market Action: Neutral / balanced public & sharp flow.")
    return "NEUTRAL", 0.0, reasons


def analyze_pre_match(data: PreMatchInput) -> PredictionResult:
    """Compute pre-match 1st Half Over 0.5 probability, edge, market signal, and stake."""
    reasons: List[str] = []

    exp_home_1h = (data.home_1h_xg + data.away_1h_xga) / 2.0
    exp_away_1h = (data.away_1h_xg + data.home_1h_xga) / 2.0
    raw_lambda = (exp_home_1h + exp_away_1h) * data.tactical_tempo_factor * data.motivation_factor
    adj_lambda = max(0.25, raw_lambda * (1.0 + data.lineup_impact))

    poisson_prob = 1.0 - math.exp(-adj_lambda)
    consistency_prob = (data.home_1h_goal_freq + data.away_1h_goal_freq) / 2.0

    base_prob = (0.55 * poisson_prob) + (0.30 * consistency_prob) + (0.15 * data.league_1h_goal_rate)

    # Slight shot-volume nudge if both teams generate strong 1H shots on target
    combined_sot = data.home_1h_shots_on_target + data.away_1h_shots_on_target
    if combined_sot >= 4.2:
        base_prob += 0.015
        reasons.append(f"High 1H Shots on Target profile ({combined_sot:.1f} combined avg).")
    elif combined_sot <= 2.4:
        base_prob -= 0.02
        reasons.append(f"Low 1H Shot volume ({combined_sot:.1f} combined avg).")

    reasons.append(
        f"1H xG Lambda: {adj_lambda:.2f} (Poisson {poisson_prob*100:.1f}% | "
        f"1H Consistency {consistency_prob*100:.1f}% | League Base {data.league_1h_goal_rate*100:.1f}%)."
    )

    if data.lineup_impact <= -0.05:
        reasons.append(f"Lineup Downgrade applied ({data.lineup_impact*100:+.0f}%).")
    elif data.motivation_factor >= 1.05:
        reasons.append(f"High Motivation / Must-win factor ({data.motivation_factor:.2f}x).")

    if data.fav_moneyline_odds is not None:
        if data.fav_moneyline_odds <= 1.48:
            base_prob += 0.025
            reasons.append(f"Heavy Favorite Mismatch (ML {data.fav_moneyline_odds:.2f}): strong early-press expectation (+2.5%).")
        elif data.fav_moneyline_odds <= 1.65:
            base_prob += 0.012
            reasons.append(f"Clear Favorite (ML {data.fav_moneyline_odds:.2f}): above-average 1H attacking edge (+1.2%).")

    signal, mkt_adj, mkt_reasons = _evaluate_market_signals(data)
    reasons.extend(mkt_reasons)

    model_prob = _clamp(base_prob + mkt_adj, 0.05, 0.95)
    implied_prob = 1.0 / max(1.01, data.current_odds)
    fair_odds = round(1.0 / model_prob, 3)
    edge_pct = round((model_prob - implied_prob) * 100.0, 2)

    kelly_frac, units = _kelly_units(model_prob, data.current_odds)

    if signal == "RLM_WARNING":
        confidence_tier = "AVOID (RLM)"
        units = 0.0
        kelly_frac = 0.0
    elif edge_pct >= 4.0 and model_prob >= 0.72:
        confidence_tier = "A+ STRONG"
    elif edge_pct >= 2.0 and model_prob >= 0.68:
        confidence_tier = "B VALUE"
    else:
        confidence_tier = "PASS"
        units = 0.0

    return PredictionResult(
        match_id=data.match_id,
        model_prob=round(model_prob, 4),
        implied_prob=round(implied_prob, 4),
        fair_odds=fair_odds,
        book_odds=data.current_odds,
        edge_pct=edge_pct,
        kelly_fraction=kelly_frac,
        recommended_units=units,
        market_signal=signal,
        confidence_tier=confidence_tier,
        expected_1h_lambda=round(adj_lambda, 3),
        reasons=reasons,
    )


def analyze_live_match(data: LiveMatchInput) -> PredictionResult:
    """Compute live in-play 1st Half Over 0.5 probability & entry alert."""
    reasons: List[str] = []

    if data.home_goals + data.away_goals >= 1:
        return PredictionResult(
            match_id=data.match_id,
            model_prob=1.0,
            implied_prob=1.0,
            fair_odds=1.0,
            book_odds=data.live_1h_over05_odds,
            edge_pct=0.0,
            kelly_fraction=0.0,
            recommended_units=0.0,
            market_signal="SETTLED_WIN",
            confidence_tier="WON (1H GOAL SCORED)",
            expected_1h_lambda=0.0,
            reasons=[f"Goal already scored ({data.home_goals}-{data.away_goals} at {data.minute}')."],
        )

    minute = max(1, min(45, data.minute))
    remaining_frac = max(0.02, (45.0 - minute) / 45.0)
    base_rem_lambda = data.pre_match_1h_lambda * (remaining_frac ** 0.92)

    total_sot = data.home_shots_on_target + data.away_shots_on_target
    total_shots = data.home_total_shots + data.away_total_shots
    total_corners = data.home_corners + data.away_corners

    # Normalize live attacking tempo to a 45-min pace
    pace_scale = 45.0 / minute
    projected_sot = total_sot * pace_scale
    projected_shots = total_shots * pace_scale

    pressure_mult = 1.0
    if projected_sot >= 5.0 or (data.live_1h_xg_so_far is not None and data.live_1h_xg_so_far >= 0.65):
        pressure_mult = 1.32
        reasons.append(f"High Live Pressure: {total_sot} SOT, {total_shots} shots, {total_corners} corners in {minute}'.")
    elif projected_sot >= 3.0 or projected_shots >= 10.0:
        pressure_mult = 1.15
        reasons.append(f"Active 1H Tempo: {total_sot} SOT and {total_shots} shots in {minute}'.")
    elif minute >= 20 and total_sot == 0 and total_shots <= 3:
        pressure_mult = 0.72
        reasons.append(f"Dead Half Warning: 0 SOT and only {total_shots} shots after {minute}'.")
    else:
        reasons.append(f"Moderate Tempo: {total_sot} SOT, {total_shots} shots at {minute}'.")

    projected_corners = total_corners * pace_scale
    if total_corners >= 4 and projected_corners >= 9.0:
        pressure_mult *= 1.12
        reasons.append(f"Live Corner Surge: {total_corners} corners in {minute}' (sustained box pressure, +12%).")

    if data.red_card_home or data.red_card_away:
        pressure_mult *= 1.15
        reasons.append("1H Red Card detected: space opening up (+15% goal rate).")

    rem_lambda = base_rem_lambda * pressure_mult
    live_prob = _clamp(1.0 - math.exp(-rem_lambda), 0.03, 0.92)
    implied_prob = 1.0 / max(1.01, data.live_1h_over05_odds)
    fair_odds = round(1.0 / live_prob, 3)
    edge_pct = round((live_prob - implied_prob) * 100.0, 2)

    kelly_frac, units = _kelly_units(live_prob, data.live_1h_over05_odds)

    if 12 <= minute <= 35 and edge_pct >= 4.0 and pressure_mult >= 1.10:
        tier = "LIVE TRIGGER"
        signal = "HIGH_PRESSURE_EV"
    elif edge_pct >= 2.5 and minute <= 36:
        tier = "WATCH / SMALL"
        signal = "MILD_VALUE"
    else:
        tier = "PASS"
        signal = "NO_TRIGGER"
        units = 0.0
        kelly_frac = 0.0

    return PredictionResult(
        match_id=data.match_id,
        model_prob=round(live_prob, 4),
        implied_prob=round(implied_prob, 4),
        fair_odds=fair_odds,
        book_odds=data.live_1h_over05_odds,
        edge_pct=edge_pct,
        kelly_fraction=kelly_frac,
        recommended_units=units,
        market_signal=signal,
        confidence_tier=tier,
        expected_1h_lambda=round(rem_lambda, 3),
        reasons=reasons,
    )
