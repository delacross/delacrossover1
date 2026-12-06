from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class PreMatchInput:
    match_id: str
    league: str
    home_team: str
    away_team: str
    kickoff_utc: str

    # 1st-half underlying stats
    home_1h_xg: float
    home_1h_xga: float
    away_1h_xg: float
    away_1h_xga: float
    home_1h_goal_freq: float  # 0.0 - 1.0 (% of home games with >=1 1H goal)
    away_1h_goal_freq: float  # 0.0 - 1.0 (% of away games with >=1 1H goal)
    league_1h_goal_rate: float = 0.72

    home_1h_shots_on_target: float = 2.0
    away_1h_shots_on_target: float = 1.6

    # Context adjustments
    tactical_tempo_factor: float = 1.0  # 0.88 (low-block) to 1.15 (high-press)
    motivation_factor: float = 1.0      # 1.0 normal, 1.08 must-win/cup 2nd leg
    lineup_impact: float = 0.0          # -0.12 to +0.06

    # Odds & Market / Public Betting Data
    opening_odds: float = 1.40
    current_odds: float = 1.40
    sharp_book_odds: Optional[float] = None
    ft_over25_open_odds: float = 1.85
    ft_over25_curr_odds: float = 1.85
    fav_ml_open_odds: Optional[float] = None  # Opening decimal ML odds of the favorite
    fav_moneyline_odds: Optional[float] = None  # Closing/current decimal ML odds of the favorite
    public_ticket_pct: float = 65.0     # % of public bets on 1H O0.5
    public_money_pct: float = 65.0      # % of total money/handle on 1H O0.5


@dataclass
class LiveMatchInput:
    match_id: str
    league: str
    home_team: str
    away_team: str
    minute: int
    home_goals: int
    away_goals: int

    pre_match_1h_lambda: float
    home_shots_on_target: int
    away_shots_on_target: int
    home_total_shots: int
    away_total_shots: int
    home_corners: int = 0
    away_corners: int = 0
    live_1h_xg_so_far: Optional[float] = None
    live_1h_over05_odds: float = 1.75
    red_card_home: bool = False
    red_card_away: bool = False


@dataclass
class PredictionResult:
    match_id: str
    model_prob: float
    implied_prob: float
    fair_odds: float
    book_odds: float
    edge_pct: float
    kelly_fraction: float
    recommended_units: float
    market_signal: str
    confidence_tier: str
    expected_1h_lambda: float
    reasons: List[str] = field(default_factory=list)
