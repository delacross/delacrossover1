import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from engine.models import LiveMatchInput, PreMatchInput

CACHE_DIR = Path(__file__).resolve().parent / ".cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

ESPN_LEAGUES = {
    "eng.1": ("Premier League", 0.74),
    "eng.2": ("Championship", 0.72),
    "ger.1": ("Bundesliga", 0.77),
    "ger.2": ("2. Bundesliga", 0.76),
    "esp.1": ("La Liga", 0.68),
    "ita.1": ("Serie A", 0.70),
    "fra.1": ("Ligue 1", 0.71),
    "ned.1": ("Eredivisie", 0.78),
    "por.1": ("Primeira Liga", 0.70),
    "bel.1": ("Belgian Pro League", 0.75),
    "tur.1": ("Super Lig", 0.73),
    "sco.1": ("Scottish Premiership", 0.74),
    "uefa.champions": ("Champions League", 0.75),
    "uefa.europa": ("Europa League", 0.74),
}


def american_to_decimal(odds_str: str | int | float | None, default: float = 1.91) -> float:
    """Convert American odds (e.g. '-110', '+125') to decimal odds."""
    if odds_str is None:
        return default
    try:
        val = float(str(odds_str).replace("+", "").strip())
        if val == 0:
            return default
        if val > 0:
            return round(1.0 + (val / 100.0), 3)
        return round(1.0 + (100.0 / abs(val)), 3)
    except Exception:
        return default


def _read_cache(key: str, ttl_seconds: int) -> Optional[Any]:
    path = CACHE_DIR / f"{key}.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - payload.get("ts", 0) <= ttl_seconds:
            return payload.get("data")
    except Exception:
        return None
    return None


def _write_cache(key: str, data: Any) -> None:
    path = CACHE_DIR / f"{key}.json"
    try:
        path.write_text(json.dumps({"ts": time.time(), "data": data}), encoding="utf-8")
    except Exception:
        pass


class ApiFootballClient:
    """Free-tier client for API-Football (100 requests/day) with local TTL caching."""

    BASE_URL = "https://v3.football.api-sports.io"

    def __init__(self, api_key: str):
        self.api_key = api_key.strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _get(self, endpoint: str, params: Dict[str, Any], cache_key: str, ttl_seconds: int = 300) -> Dict[str, Any]:
        cached = _read_cache(cache_key, ttl_seconds)
        if cached is not None:
            return cached
        headers = {"x-apisports-key": self.api_key}
        resp = requests.get(f"{self.BASE_URL}/{endpoint}", headers=headers, params=params, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        _write_cache(cache_key, data)
        return data

    def get_live_1h_fixtures(self) -> List[Dict[str, Any]]:
        """Fetch currently live matches in the 1st Half (status == '1H')."""
        if not self.is_configured:
            return []
        data = self._get("fixtures", {"live": "all"}, cache_key="apifb_live", ttl_seconds=45)
        fixtures = data.get("response", [])
        return [f for f in fixtures if f.get("fixture", {}).get("status", {}).get("short") == "1H"]

    def get_today_fixtures(self, date_str: str) -> List[Dict[str, Any]]:
        """Fetch fixtures for YYYY-MM-DD (cached 30 mins to preserve free quota)."""
        if not self.is_configured:
            return []
        data = self._get("fixtures", {"date": date_str}, cache_key=f"apifb_date_{date_str}", ttl_seconds=1800)
        return data.get("response", [])


class TheOddsApiClient:
    """Free-tier client for The Odds API (500 requests/month) with local TTL caching."""

    BASE_URL = "https://api.the-odds-api.com/v4"

    def __init__(self, api_key: str):
        self.api_key = api_key.strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def get_soccer_totals(self, sport_key: str = "soccer_epl", regions: str = "eu,uk") -> List[Dict[str, Any]]:
        """Fetch totals odds for a soccer league (cached 15 mins to preserve 500 req/month)."""
        if not self.is_configured:
            return []
        cache_key = f"odds_{sport_key}_{regions.replace(',', '_')}"
        cached = _read_cache(cache_key, ttl_seconds=900)
        if cached is not None:
            return cached
        params = {
            "apiKey": self.api_key,
            "regions": regions,
            "markets": "totals",
            "oddsFormat": "decimal",
        }
        resp = requests.get(f"{self.BASE_URL}/sports/{sport_key}/odds", params=params, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        _write_cache(cache_key, data)
        return data


class EspnPublicClient:
    """Zero-key free public soccer feed via ESPN Scoreboard API (with TTL caching)."""

    BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer"

    def fetch_scoreboard(self, league_slug: str, ttl_seconds: int = 30) -> Dict[str, Any]:
        cache_key = f"espn_{league_slug}"
        cached = _read_cache(cache_key, ttl_seconds)
        if cached is not None:
            return cached
        resp = requests.get(f"{self.BASE_URL}/{league_slug}/scoreboard", timeout=10)
        resp.raise_for_status()
        data = resp.json()
        _write_cache(cache_key, data)
        return data

    @staticmethod
    def is_first_half_clock(display_clock: str, clock_seconds: float = 0.0) -> bool:
        """Return True if a goal clock belongs to the 1st half (1'-45' or 45'+X')."""
        dc = (display_clock or "").strip()
        if dc.startswith("45'+"):
            return True
        if dc.endswith("'"):
            base = dc[:-1]
            if base.isdigit():
                return int(base) <= 45
        return 0 < clock_seconds <= 2700.0

    def fetch_scoreboard_by_date(self, league_slug: str, date_yyyymmdd: Optional[str] = None, ttl_seconds: int = 90) -> Dict[str, Any]:
        suffix = f"_{date_yyyymmdd}" if date_yyyymmdd else ""
        cache_key = f"espn_{league_slug}{suffix}"
        cached = _read_cache(cache_key, ttl_seconds)
        if cached is not None:
            return cached
        params = {"dates": date_yyyymmdd} if date_yyyymmdd else {}
        resp = requests.get(f"{self.BASE_URL}/{league_slug}/scoreboard", params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        _write_cache(cache_key, data)
        return data

    def check_1h_outcome(
        self,
        match_id: str,
        match_name: str,
        date_yyyymmdd: Optional[str] = None,
    ) -> Tuple[str, str]:
        """
        Check ESPN scoreboard for a match's 1st Half Over 0.5 outcome.
        Returns (status, detail) where status is 'WON', 'LOST', or 'PENDING'.
        """
        raw_id = match_id.replace("espn-live-", "").replace("espn-", "")
        target_name = match_name.lower().strip()

        for slug in ESPN_LEAGUES:
            try:
                board = self.fetch_scoreboard_by_date(slug, date_yyyymmdd=date_yyyymmdd, ttl_seconds=60)
            except Exception:
                continue

            for ev in board.get("events", []):
                ev_id = str(ev.get("id", ""))
                comps = ev.get("competitions", [])
                if not comps:
                    continue
                comp = comps[0]
                competitors = comp.get("competitors", [])
                home = next((c for c in competitors if c.get("homeAway") == "home"), None)
                away = next((c for c in competitors if c.get("homeAway") == "away"), None)
                if not home or not away:
                    continue
                ev_name = f"{home.get('team', {}).get('displayName', '')} vs {away.get('team', {}).get('displayName', '')}".lower().strip()

                if ev_id != raw_id and ev_name != target_name:
                    continue

                # Check scoring plays in 1st half
                first_half_goals = []
                for d in comp.get("details", []):
                    if d.get("scoringPlay"):
                        clk = d.get("clock", {})
                        disp = clk.get("displayValue", "")
                        val = float(clk.get("value", 0.0) or 0.0)
                        if self.is_first_half_clock(disp, val):
                            first_half_goals.append(disp or f"{int(val // 60)}'")

                if first_half_goals:
                    return "WON", f"1H Goal at {', '.join(first_half_goals)}"

                status_obj = ev.get("status", {})
                state = status_obj.get("type", {}).get("state", "pre")
                status_name = status_obj.get("type", {}).get("name", "")
                period = int(status_obj.get("period", 1) or 1)
                clock = int(float(status_obj.get("clock", 0.0) or 0.0))

                # Also check live 1H score in case details lag slightly
                total_goals = int(home.get("score", 0) or 0) + int(away.get("score", 0) or 0)
                if state == "in" and period == 1 and clock <= 2700 and total_goals >= 1:
                    return "WON", f"1H Goal ({total_goals} scored in 1H)"

                # Match reached HT, 2H, or FT with no 1H goals -> LOST
                if state == "post" or status_name == "STATUS_HALFTIME" or period >= 2:
                    return "LOST", "0-0 in 1st Half"

                return "PENDING", f"In progress ({status_obj.get('displayClock', 'Pre')})"

        return "PENDING", "Match not found in active feed"

    @staticmethod
    def _extract_stat(competitor: Dict[str, Any], names: Tuple[str, ...], default: int = 0) -> int:
        for stat in competitor.get("statistics", []):
            if stat.get("name") in names:
                try:
                    return int(float(stat.get("displayValue", default)))
                except Exception:
                    return default
        return default

    def get_matches(
        self, leagues: Optional[List[str]] = None
    ) -> Tuple[List[PreMatchInput], List[LiveMatchInput]]:
        """Fetch real pre-match and live 1H matches across selected ESPN leagues."""
        target_leagues = leagues or list(ESPN_LEAGUES.keys())
        pre_matches: List[PreMatchInput] = []
        live_matches: List[LiveMatchInput] = []

        for slug in target_leagues:
            league_name, league_1h_rate = ESPN_LEAGUES.get(slug, (slug, 0.72))
            try:
                board = self.fetch_scoreboard(slug)
            except Exception:
                continue

            for ev in board.get("events", []):
                comps = ev.get("competitions", [])
                if not comps:
                    continue
                comp = comps[0]
                competitors = comp.get("competitors", [])
                home = next((c for c in competitors if c.get("homeAway") == "home"), None)
                away = next((c for c in competitors if c.get("homeAway") == "away"), None)
                if not home or not away:
                    continue

                home_name = home.get("team", {}).get("displayName", "Home")
                away_name = away.get("team", {}).get("displayName", "Away")
                status = ev.get("status", {})
                state = status.get("type", {}).get("state", "pre")
                status_name = status.get("type", {}).get("name", "")
                period = int(status.get("period", 1) or 1)
                clock_sec = float(status.get("clock", 0.0) or 0.0)
                minute = max(1, int(round(clock_sec / 60.0))) if clock_sec > 0 else 1

                # Extract real DraftKings FT Over 2.5 & Moneyline odds if available
                odds_list = comp.get("odds", [])
                ft_open, ft_curr = 1.91, 1.91
                fav_ml_open: Optional[float] = None
                fav_ml: Optional[float] = None
                if odds_list and isinstance(odds_list[0], dict):
                    total_obj = (odds_list[0].get("total") or {}).get("over") or {}
                    ft_open = american_to_decimal((total_obj.get("open") or {}).get("odds"), 1.91)
                    ft_curr = american_to_decimal((total_obj.get("close") or {}).get("odds"), ft_open)

                    ml_obj = odds_list[0].get("moneyline") or {}
                    home_close = american_to_decimal(((ml_obj.get("home") or {}).get("close") or {}).get("odds"), 0.0)
                    away_close = american_to_decimal(((ml_obj.get("away") or {}).get("close") or {}).get("odds"), 0.0)
                    home_open = american_to_decimal(((ml_obj.get("home") or {}).get("open") or {}).get("odds"), 0.0)
                    away_open = american_to_decimal(((ml_obj.get("away") or {}).get("open") or {}).get("odds"), 0.0)

                    if home_close > 1.01 and (away_close <= 1.01 or home_close <= away_close):
                        fav_ml = home_close
                        fav_ml_open = home_open if home_open > 1.01 else None
                    elif away_close > 1.01:
                        fav_ml = away_close
                        fav_ml_open = away_open if away_open > 1.01 else None

                # Derive implied 1H lambda from market FT Over 2.5 odds (lower O2.5 odds -> higher expected goals)
                implied_ft_o25 = 1.0 / max(1.15, ft_curr)
                est_1h_lambda = max(0.85, min(1.85, 0.75 + implied_ft_o25 * 0.95))
                est_1h_prob = 1.0 - math.exp(-est_1h_lambda)
                est_1h_odds = round(1.0 / max(0.55, est_1h_prob - 0.04), 2)

                if state == "pre":
                    pre_matches.append(
                        PreMatchInput(
                            match_id=f"espn-{ev.get('id')}",
                            league=league_name,
                            home_team=home_name,
                            away_team=away_name,
                            kickoff_utc=ev.get("date", "")[:16].replace("T", " ") + " UTC",
                            home_1h_xg=round(est_1h_lambda * 0.54, 2),
                            home_1h_xga=round(est_1h_lambda * 0.44, 2),
                            away_1h_xg=round(est_1h_lambda * 0.46, 2),
                            away_1h_xga=round(est_1h_lambda * 0.56, 2),
                            home_1h_goal_freq=league_1h_rate,
                            away_1h_goal_freq=league_1h_rate,
                            league_1h_goal_rate=league_1h_rate,
                            opening_odds=est_1h_odds,
                            current_odds=est_1h_odds,
                            ft_over25_open_odds=ft_open,
                            ft_over25_curr_odds=ft_curr,
                            fav_ml_open_odds=fav_ml_open,
                            fav_moneyline_odds=fav_ml,
                        )
                    )
                elif state == "in" and period == 1 and status_name != "STATUS_HALFTIME" and minute <= 48:
                    home_goals = int(home.get("score", 0) or 0)
                    away_goals = int(away.get("score", 0) or 0)
                    h_sot = self._extract_stat(home, ("shotsOnTarget", "shots_on_target"))
                    a_sot = self._extract_stat(away, ("shotsOnTarget", "shots_on_target"))
                    h_shots = self._extract_stat(home, ("totalShots", "shotsSummary"))
                    a_shots = self._extract_stat(away, ("totalShots", "shotsSummary"))
                    h_corners = self._extract_stat(home, ("wonCorners", "corners"))
                    a_corners = self._extract_stat(away, ("wonCorners", "corners"))

                    live_matches.append(
                        LiveMatchInput(
                            match_id=f"espn-live-{ev.get('id')}",
                            league=league_name,
                            home_team=home_name,
                            away_team=away_name,
                            minute=min(45, minute),
                            home_goals=home_goals,
                            away_goals=away_goals,
                            pre_match_1h_lambda=round(est_1h_lambda, 2),
                            home_shots_on_target=h_sot,
                            away_shots_on_target=a_sot,
                            home_total_shots=h_shots,
                            away_total_shots=a_shots,
                            home_corners=h_corners,
                            away_corners=a_corners,
                            live_1h_over05_odds=round(max(1.25, 1.35 + (min(45, minute) / 45.0) * 1.1), 2),
                        )
                    )

        return pre_matches, live_matches

    def get_other_live_matches(self, leagues: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Return currently live matches that are in HT or 2nd Half (1H market closed)."""
        target_leagues = leagues or list(ESPN_LEAGUES.keys())
        others: List[Dict[str, Any]] = []
        for slug in target_leagues:
            league_name, _ = ESPN_LEAGUES.get(slug, (slug, 0.72))
            try:
                board = self.fetch_scoreboard(slug)
            except Exception:
                continue
            for ev in board.get("events", []):
                status = ev.get("status", {})
                state = status.get("type", {}).get("state", "pre")
                status_name = status.get("type", {}).get("name", "")
                period = int(status.get("period", 1) or 1)
                if state == "in" and (period >= 2 or status_name == "STATUS_HALFTIME"):
                    comps = ev.get("competitions", [])
                    if not comps:
                        continue
                    competitors = comps[0].get("competitors", [])
                    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
                    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
                    if not home or not away:
                        continue
                    home_score = int(home.get("score", 0) or 0)
                    away_score = int(away.get("score", 0) or 0)

                    first_half_goals = []
                    for d in comps[0].get("details", []):
                        if d.get("scoringPlay"):
                            clk = d.get("clock", {})
                            disp = clk.get("displayValue", "")
                            val = float(clk.get("value", 0.0) or 0.0)
                            if self.is_first_half_clock(disp, val):
                                first_half_goals.append(disp or f"{int(val // 60)}'")

                    if first_half_goals:
                        alert = f"✅ 1H WON ({', '.join(first_half_goals)})"
                    elif home_score + away_score == 0:
                        alert = "❌ 1H LOST (0-0 — 2H Goal Watch)"
                    else:
                        alert = "❌ 1H LOST (0-0 at HT)"

                    others.append(
                        {
                            "League": league_name,
                            "Match": f"{home.get('team', {}).get('displayName', 'Home')} vs {away.get('team', {}).get('displayName', 'Away')}",
                            "Clock": status.get("displayClock", "2H"),
                            "Score": f"{home_score}-{away_score}",
                            "Status": status.get("type", {}).get("shortDetail", "2nd Half"),
                            "Alert": alert,
                        }
                    )
        return others
