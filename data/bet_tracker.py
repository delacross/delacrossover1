import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

DEFAULT_LOG_PATH = Path(__file__).resolve().parent / "bets_log.json"


class BetTracker:
    """Persistent JSON bet & Closing Line Value (CLV) tracker."""

    def __init__(self, path: Path = DEFAULT_LOG_PATH):
        self.path = path
        if not self.path.exists():
            self.path.write_text("[]", encoding="utf-8")

    def load_bets(self) -> List[Dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def save_bets(self, bets: List[Dict[str, Any]]) -> None:
        self.path.write_text(json.dumps(bets, indent=2), encoding="utf-8")

    def add_bet(
        self,
        match: str,
        league: str,
        mode: str,
        odds_taken: float,
        closing_odds: float,
        units: float,
        model_prob: float,
        market_signal: str,
        match_id: str = "",
        match_date: str = "",
    ) -> Dict[str, Any]:
        bets = self.load_bets()
        entry = {
            "id": f"bet-{len(bets) + 1}-{int(datetime.now(timezone.utc).timestamp())}",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "match_id": match_id,
            "match_date": match_date or datetime.now(timezone.utc).strftime("%Y%m%d"),
            "match": match,
            "league": league,
            "mode": mode,
            "odds_taken": round(odds_taken, 2),
            "closing_odds": round(closing_odds, 2),
            "units": round(units, 2),
            "model_prob": round(model_prob, 4),
            "market_signal": market_signal,
            "status": "PENDING",
            "outcome_detail": "Awaiting 1H result",
            "profit_units": 0.0,
        }
        bets.append(entry)
        self.save_bets(bets)
        return entry

    def update_status(
        self,
        bet_id: str,
        status: str,
        closing_odds: float | None = None,
        outcome_detail: str | None = None,
    ) -> None:
        bets = self.load_bets()
        for b in bets:
            if b["id"] == bet_id:
                b["status"] = status
                if outcome_detail is not None:
                    b["outcome_detail"] = outcome_detail
                if closing_odds is not None and closing_odds > 1.0:
                    b["closing_odds"] = round(closing_odds, 2)
                if status == "WON":
                    b["profit_units"] = round(b["units"] * (b["odds_taken"] - 1.0), 2)
                elif status == "LOST":
                    b["profit_units"] = round(-b["units"], 2)
                else:
                    b["profit_units"] = 0.0
                break
        self.save_bets(bets)

    def auto_settle_pending(self, espn_client: Any) -> int:
        """Auto-mark pending bets as WON or LOST using ESPN 1st-half goal data. Returns count settled."""
        bets = self.load_bets()
        settled_count = 0
        for b in bets:
            if b.get("status") != "PENDING":
                continue
            status, detail = espn_client.check_1h_outcome(
                match_id=b.get("match_id", ""),
                match_name=b.get("match", ""),
                date_yyyymmdd=b.get("match_date") or None,
            )
            if status in ("WON", "LOST"):
                b["status"] = status
                b["outcome_detail"] = detail
                if status == "WON":
                    b["profit_units"] = round(b["units"] * (b["odds_taken"] - 1.0), 2)
                else:
                    b["profit_units"] = round(-b["units"], 2)
                settled_count += 1
            elif detail and b.get("outcome_detail") != detail:
                b["outcome_detail"] = detail
        if settled_count > 0 or any(b.get("status") == "PENDING" for b in bets):
            self.save_bets(bets)
        return settled_count

    def summary(self) -> Dict[str, float]:
        bets = self.load_bets()
        settled = [b for b in bets if b["status"] in ("WON", "LOST")]
        if not settled:
            return {"total_bets": len(bets), "settled": 0, "win_rate": 0.0, "net_units": 0.0, "roi_pct": 0.0, "avg_clv_pct": 0.0}
        wins = sum(1 for b in settled if b["status"] == "WON")
        staked = sum(b["units"] for b in settled)
        net = sum(b["profit_units"] for b in settled)
        clvs = [
            ((1.0 / b["closing_odds"]) - (1.0 / b["odds_taken"])) * 100.0
            for b in settled
            if b.get("closing_odds", 0) > 1.0 and b.get("odds_taken", 0) > 1.0
        ]
        return {
            "total_bets": len(bets),
            "settled": len(settled),
            "win_rate": round((wins / len(settled)) * 100.0, 1),
            "net_units": round(net, 2),
            "roi_pct": round((net / staked) * 100.0, 2) if staked > 0 else 0.0,
            "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else 0.0,
        }
