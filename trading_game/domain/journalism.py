from __future__ import annotations

import random
from typing import Any

from trading_game.domain.models import NewsEffect


class JournalismManager:
    """Deterministic private intelligence, investigations and publishing state."""

    VERIFY_COOLDOWN_DAYS = 5
    INVESTIGATION_COOLDOWN_DAYS = 10
    INVESTIGATION_COST = 3_000.0
    ARTICLE_COOLDOWN_DAYS = 5

    def __init__(self, seed: int | None = None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.last_lead_day = -1
        self.leads: list[dict[str, Any]] = []
        self.next_lead_id = 1
        self.verify_ready_day = 0
        self.investigation_ready_day = 0
        self.active_investigation: dict[str, Any] | None = None
        self.investigation_reports: list[dict[str, Any]] = []
        self.reputation = 50.0
        self.readership = 1_000
        self.article_ready_day = 0
        self.publications: list[dict[str, Any]] = []
        self.commissions: list[dict[str, Any]] = []
        self.next_commission_id = 1
        self.last_commission_roll_day = -1

    @staticmethod
    def _direction(effect: NewsEffect) -> str:
        return "positive" if effect.drift_shift >= 0 else "negative"

    @staticmethod
    def _importance(effect: NewsEffect) -> str:
        magnitude = abs(effect.drift_shift)
        return "strong" if magnitude >= .003 else "moderate" if magnitude >= .001 else "limited"

    def update(
        self,
        market: Any,
        *,
        source_network: bool,
        investigation_unit: bool,
        editorial_desk: bool,
        global_news_agency: bool = False,
        opponents: list[Any] | None = None,
    ) -> None:
        market.ensure_news_schedule()
        day = int(market.day)
        for lead in self.leads:
            if day >= int(lead["event_day"]) and "outcome" not in lead:
                if not lead.get("actual_symbol"):
                    lead["outcome"] = "false alarm"
                elif (
                    lead["claimed_symbol"] == lead["actual_symbol"]
                    and lead["claimed_direction"] == lead["actual_direction"]
                ):
                    lead["outcome"] = "confirmed"
                else:
                    lead["outcome"] = "incorrect"
        for commission in self.commissions:
            if commission.get("status") == "offered" and day > int(commission["expires_day"]):
                commission["status"] = "expired"
        for article in self.publications:
            if day >= int(article.get("resolved_day", article["day"] + 1)) and not article.get("resolution_applied"):
                self._ensure_audience_result(article)
                if not article.get("readership_applied"):
                    self.readership = max(
                        100, self.readership + int(article.get("readership_change", 0))
                    )
                    article["readership_after"] = self.readership
                    article["readership_applied"] = True
                self.reputation = min(
                    100.0,
                    max(0.0, self.reputation + float(article["reputation_change"])),
                )
                article["resolution_applied"] = True
        if source_network and day != self.last_lead_day:
            self._create_tomorrow_lead(market, day)
            if global_news_agency:
                self._create_major_agency_lead(market, day)
            self.last_lead_day = day
        if investigation_unit:
            self._complete_investigation_if_due(market)
        if editorial_desk:
            self._maybe_offer_commission(market, opponents or [])
        self.leads = self.leads[-40:]
        self.investigation_reports = self.investigation_reports[-30:]
        self.publications = self.publications[-50:]
        self.commissions = self.commissions[-20:]

    def _create_tomorrow_lead(self, market: Any, day: int) -> None:
        tomorrow = day + 1
        primary = next(
            (item for item in market.scheduled_news.get(tomorrow, []) if not item.is_secondary),
            None,
        )
        false_lead = primary is None and self.rng.random() < .08
        if primary is not None and self.rng.random() >= .35:
            return
        if primary is None and not false_lead:
            return
        if primary is not None and any(
            item.get("event_id") == primary.event_id for item in self.leads
        ):
            return
        symbols = [
            f"{kind}:{ticker}"
            for kind, assets in market.assets.items()
            for ticker in assets
        ]
        if primary is None:
            actual_symbol = ""
            claimed_symbol = self.rng.choice(symbols)
            actual_direction = "none"
            claimed_direction = self.rng.choice(("positive", "negative"))
            importance = self.rng.choice(("limited", "moderate"))
            event_id = ""
        else:
            actual_symbol = f"{primary.type_asset}:{primary.ticker}"
            actual_direction = self._direction(primary)
            claimed_symbol = actual_symbol
            if self.rng.random() < .12:
                alternatives = [symbol for symbol in symbols if symbol != actual_symbol]
                if alternatives:
                    claimed_symbol = self.rng.choice(alternatives)
            claimed_direction = actual_direction
            if self.rng.random() >= .65:
                claimed_direction = "negative" if actual_direction == "positive" else "positive"
            importance = self._importance(primary)
            event_id = primary.event_id
        self.leads.append({
            "id": self.next_lead_id,
            "received_day": day,
            "event_day": tomorrow,
            "event_id": event_id,
            "claimed_symbol": claimed_symbol,
            "claimed_direction": claimed_direction,
            "importance": importance,
            "source_reliability": .65,
            "actual_symbol": actual_symbol,
            "actual_direction": actual_direction,
            "verified": False,
            "verification": None,
            "commercialized": "",
        })
        self.next_lead_id += 1

    def _create_major_agency_lead(self, market: Any, day: int) -> None:
        event_day = day + 2
        primary = next(
            (
                item for item in market.scheduled_news.get(event_day, [])
                if not item.is_secondary and self._importance(item) == "strong"
                and not any(lead.get("event_id") == item.event_id for lead in self.leads)
            ),
            None,
        )
        if primary is None or self.rng.random() >= .55:
            return
        actual_symbol = f"{primary.type_asset}:{primary.ticker}"
        actual_direction = self._direction(primary)
        claimed_direction = actual_direction
        if self.rng.random() >= .80:
            claimed_direction = "negative" if actual_direction == "positive" else "positive"
        self.leads.append({
            "id": self.next_lead_id,
            "received_day": day,
            "event_day": event_day,
            "event_id": primary.event_id,
            "claimed_symbol": actual_symbol,
            "claimed_direction": claimed_direction,
            "importance": "strong",
            "source_reliability": .80,
            "actual_symbol": actual_symbol,
            "actual_direction": actual_direction,
            "verified": False,
            "verification": None,
            "commercialized": "",
            "agency_lead": True,
        })
        self.next_lead_id += 1

    def verify(self, lead_id: int, day: int) -> dict[str, Any]:
        day = int(day)
        if day < self.verify_ready_day:
            raise ValueError(f"Verification desk is available again on day {self.verify_ready_day}")
        lead = self._lead(lead_id)
        if lead["verified"]:
            raise ValueError("This lead has already been verified")
        true_claim = bool(
            lead["actual_symbol"]
            and lead["claimed_symbol"] == lead["actual_symbol"]
            and lead["claimed_direction"] == lead["actual_direction"]
        )
        if true_claim:
            credibility = self.rng.randint(72, 92)
        else:
            credibility = self.rng.randint(18, 58)
        # Verification is informative, not omniscient.
        if self.rng.random() < .12:
            credibility = 100 - credibility
        lead["verified"] = True
        lead["verification"] = {
            "day": day,
            "credibility": credibility,
            "direction": lead["claimed_direction"],
            "impact_range": (
                "moderate to strong" if lead["importance"] == "strong"
                else "limited to moderate"
            ),
            "duration_range": "3–8 days",
            "note": (
                "Sources mostly converge" if credibility >= 70
                else "Sources remain contradictory" if credibility >= 45
                else "The lead is poorly corroborated"
            ),
        }
        self.verify_ready_day = day + self.VERIFY_COOLDOWN_DAYS
        return dict(lead)

    def start_investigation(self, day: int, target: str) -> dict[str, Any]:
        day = int(day)
        if self.active_investigation is not None:
            raise ValueError("An investigation is already in progress")
        if day < self.investigation_ready_day:
            raise ValueError(f"Investigation unit is available again on day {self.investigation_ready_day}")
        duration = self.rng.choice((3, 4))
        self.active_investigation = {
            "started_day": day,
            "complete_day": day + duration,
            "target": str(target or "All"),
        }
        self.investigation_ready_day = day + self.INVESTIGATION_COOLDOWN_DAYS
        return dict(self.active_investigation)

    def _complete_investigation_if_due(self, market: Any) -> None:
        investigation = self.active_investigation
        if not investigation or int(market.day) < int(investigation["complete_day"]):
            return
        first_day = int(market.day) + 1
        effects = [
            item for item in market.scheduled_between(first_day, first_day + 6)
            if not item.is_secondary and self._matches_target(item, investigation["target"])
        ]
        effect = max(effects, key=lambda item: abs(item.drift_shift), default=None)
        if effect is None:
            report = {
                **investigation,
                "reported_day": int(market.day),
                "found": False,
                "summary": "No significant scheduled event was found in the next seven days.",
            }
        else:
            confidence = self.rng.randint(70, 90)
            report = {
                **investigation,
                "reported_day": int(market.day),
                "found": True,
                "event_id": effect.event_id,
                "symbol": f"{effect.type_asset}:{effect.ticker}",
                "direction": self._direction(effect),
                "importance": self._importance(effect),
                "expected_day": effect.start_day,
                "confidence": confidence,
                "summary": (
                    f"{effect.type_asset}:{effect.ticker} · {self._direction(effect)} · "
                    f"{self._importance(effect)} · expected near day {effect.start_day} · "
                    f"{confidence}% confidence"
                ),
                "commercialized": "",
            }
        self.investigation_reports.append(report)
        self.active_investigation = None

    @staticmethod
    def _matches_target(effect: NewsEffect, target: str) -> bool:
        target = str(target or "All")
        return target == "All" or target == effect.type_asset or target == f"{effect.type_asset}:{effect.ticker}"

    def _maybe_offer_commission(self, market: Any, opponents: list[Any]) -> None:
        day = int(market.day)
        if day == self.last_commission_roll_day:
            return
        self.last_commission_roll_day = day
        if not opponents or any(
            item.get("status") == "offered" and item["expires_day"] >= day
            for item in self.commissions
        ):
            return
        if day % 5 != 0 or self.rng.random() >= .45:
            return
        candidates = []
        success_chance = self.article_success_chance()
        expected_move = self.estimated_article_move_pct()
        for opponent in opponents:
            total_value = max(0.0, float(opponent.portfolio.value(market)))
            for ticker, (kind, quantity) in opponent.portfolio.positions.items():
                if quantity <= 0 or ticker not in market.assets.get(kind, {}):
                    continue
                exposure = quantity * float(market.quote(kind, ticker))
                benefit = exposure * expected_move * success_chance
                candidates.append((
                    benefit, opponent, f"{kind}:{ticker}", "positive", exposure,
                    total_value,
                    "Support an existing long position",
                ))
            for ticker, (kind, quantity) in opponent.portfolio.short_positions.items():
                if quantity <= 0 or ticker not in market.assets.get(kind, {}):
                    continue
                exposure = quantity * float(market.quote(kind, ticker))
                benefit = exposure * expected_move * success_chance
                candidates.append((
                    benefit, opponent, f"{kind}:{ticker}", "negative", exposure,
                    total_value,
                    "Support an existing short position",
                ))
        if not candidates:
            return
        benefit, opponent, symbol, tone, exposure, total_value, objective = max(
            candidates, key=lambda candidate: candidate[0]
        )
        if benefit < 100.0 or exposure < total_value * .05:
            return
        share = self.rng.uniform(.30, .40)
        fee = benefit * share
        if fee > opponent.portfolio.cash * .03 or fee < 25.0 or benefit <= fee:
            return
        self.commissions.append({
            "id": self.next_commission_id,
            "day": day,
            "expires_day": day + 8,
            "opponent_id": opponent.id,
            "opponent_name": opponent.name,
            "symbol": symbol,
            "tone": tone,
            "fee": round(fee, 2),
            "objective": objective,
            "exposure": round(exposure, 2),
            "expected_benefit": round(benefit, 2),
            "benefit_share_pct": round(fee / benefit * 100.0, 2),
            "status": "offered",
        })
        self.next_commission_id += 1

    def prepare_article(
        self, day: int, symbol: str, tone: str, disclosed: bool,
        conflict: bool, commission_id: int | None = None,
    ) -> dict[str, Any]:
        day = int(day)
        if day < self.article_ready_day:
            raise ValueError(f"Editorial desk is available again on day {self.article_ready_day}")
        tone = str(tone).lower()
        if tone not in {"positive", "negative", "neutral"}:
            raise ValueError("Article tone must be positive, negative or neutral")
        evidence = self._evidence_for(symbol, tone)
        success_chance = self.article_success_chance(evidence)
        if tone == "neutral":
            success_chance = .95
        credible = self.rng.random() < success_chance
        effective_tone = tone
        if not credible and tone != "neutral":
            effective_tone = "negative" if tone == "positive" else "positive"
        detected = bool(conflict and not disclosed and self.rng.random() < .30)
        reputation_change = 3.0 if credible else -8.0
        if detected:
            reputation_change -= 12.0
        article = {
            "day": day,
            "symbol": symbol,
            "tone": tone,
            "effective_tone": effective_tone,
            "disclosed": bool(disclosed),
            "conflict": bool(conflict),
            "detected": detected,
            "credible": credible,
            "success_chance": round(success_chance, 4),
            "reputation_change": reputation_change,
            "commission_id": commission_id,
            "resolved_day": day + 1,
        }
        self._ensure_audience_result(article)
        self.publications.append(article)
        self.article_ready_day = day + self.ARTICLE_COOLDOWN_DAYS
        return article

    def article_success_chance(self, evidence: float = 0.0) -> float:
        return min(.88, .42 + self.reputation * .0035 + float(evidence))

    def estimated_article_move_pct(self) -> float:
        """Expected absolute move used by rational commission valuations."""
        return .003 + self.reputation * .00005

    def _ensure_audience_result(self, article: dict[str, Any]) -> None:
        if "audience_level" in article:
            return
        reputation = self.reputation
        roll = self.rng.random()
        flop_limit = max(.05, .18 - reputation * .001)
        viral_limit = min(.95, .98 - reputation * .0006)
        hit_limit = min(viral_limit - .01, .78 - reputation * .001)
        if roll < flop_limit:
            level = "Flop"
            multiplier = self.rng.uniform(.40, .70)
        elif roll >= viral_limit:
            level = "Viral"
            multiplier = self.rng.uniform(2.50, 3.50)
        elif roll >= hit_limit:
            level = "Hit"
            multiplier = self.rng.uniform(1.40, 2.00)
        else:
            level = "Regular"
            multiplier = self.rng.uniform(.80, 1.20)
        credibility_factor = 1.08 if article.get("credible") else .88
        reputation_reach = .75 + reputation / 200.0
        readers = round(self.readership * multiplier * credibility_factor * reputation_reach)
        growth = {
            "Flop": -.06, "Regular": .01, "Hit": .08, "Viral": .20,
        }[level]
        if not article.get("credible"):
            growth -= .05
        readership_change = round(self.readership * growth)
        revenue = (600.0 + reputation * 15.0) * multiplier
        if article.get("commission_id") is not None:
            revenue *= .50
        article.update({
            "audience_level": level,
            "audience_multiplier": round(multiplier, 4),
            "readers": max(0, int(readers)),
            "readership_change": int(readership_change),
            "readership_applied": False,
            "editorial_revenue": round(revenue, 2),
            "revenue_applied": False,
        })

    def newspaper_stats(self) -> dict[str, Any]:
        articles = self.publications
        resolved = [item for item in articles if item.get("resolution_applied")]
        readers = sum(int(item.get("readers", 0)) for item in resolved)
        revenue = sum(float(item.get("editorial_revenue", 0.0)) for item in resolved)
        return {
            "articles": len(resolved),
            "total_readers": readers,
            "average_readers": readers / len(resolved) if resolved else 0.0,
            "credible_rate": (
                100.0 * sum(bool(item.get("credible")) for item in resolved) / len(resolved)
                if resolved else 0.0
            ),
            "hits": sum(item.get("audience_level") == "Hit" for item in resolved),
            "viral_hits": sum(item.get("audience_level") == "Viral" for item in resolved),
            "revenue": revenue,
            "average_revenue": revenue / len(resolved) if resolved else 0.0,
            "reputation": self.reputation,
            "readership": self.readership,
            "commissions": sum(item.get("status") == "completed" for item in self.commissions),
            "conflicts_detected": sum(bool(item.get("detected")) for item in resolved),
        }

    def _evidence_for(self, symbol: str, tone: str) -> float:
        for lead in reversed(self.leads):
            verification = lead.get("verification")
            if (
                verification and lead["claimed_symbol"] == symbol
                and lead["claimed_direction"] == tone
            ):
                return max(0.0, (float(verification["credibility"]) - 50.0) / 200.0)
        for report in reversed(self.investigation_reports):
            if report.get("found") and report.get("symbol") == symbol and report.get("direction") == tone:
                return max(0.0, (float(report.get("confidence", 50)) - 50.0) / 180.0)
        return 0.0

    def mark_intelligence(self, item_type: str, item_id: int, mode: str) -> dict[str, Any]:
        item = self.intelligence_item(item_type, item_id)
        if item.get("commercialized"):
            raise ValueError("This information has already been used")
        item["commercialized"] = str(mode)
        return item

    def intelligence_item(self, item_type: str, item_id: int) -> dict[str, Any]:
        if item_type == "lead":
            return self._lead(item_id)
        try:
            return self.investigation_reports[int(item_id)]
        except (IndexError, ValueError) as exc:
            raise ValueError("Unknown investigation report") from exc

    def _lead(self, lead_id: int) -> dict[str, Any]:
        try:
            return next(item for item in self.leads if int(item["id"]) == int(lead_id))
        except StopIteration as exc:
            raise ValueError("Unknown source lead") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "rng_state": self.rng.getstate(),
            "last_lead_day": self.last_lead_day,
            "leads": self.leads,
            "next_lead_id": self.next_lead_id,
            "verify_ready_day": self.verify_ready_day,
            "investigation_ready_day": self.investigation_ready_day,
            "active_investigation": self.active_investigation,
            "investigation_reports": self.investigation_reports,
            "reputation": self.reputation,
            "readership": self.readership,
            "article_ready_day": self.article_ready_day,
            "publications": self.publications,
            "commissions": self.commissions,
            "next_commission_id": self.next_commission_id,
            "last_commission_roll_day": self.last_commission_roll_day,
        }

    @classmethod
    def from_dict(cls, data: Any, seed: int | None = None) -> JournalismManager:
        if not isinstance(data, dict):
            return cls(seed)
        manager = cls(data.get("seed", seed))
        manager.last_lead_day = int(data.get("last_lead_day", -1))
        manager.leads = [dict(item) for item in data.get("leads", []) if isinstance(item, dict)]
        manager.next_lead_id = max(1, int(data.get("next_lead_id", 1)))
        manager.verify_ready_day = max(0, int(data.get("verify_ready_day", 0)))
        manager.investigation_ready_day = max(0, int(data.get("investigation_ready_day", 0)))
        active = data.get("active_investigation")
        manager.active_investigation = dict(active) if isinstance(active, dict) else None
        manager.investigation_reports = [
            dict(item) for item in data.get("investigation_reports", []) if isinstance(item, dict)
        ]
        manager.reputation = min(100.0, max(0.0, float(data.get("reputation", 50.0))))
        manager.readership = max(100, int(data.get("readership", 1_000)))
        manager.article_ready_day = max(0, int(data.get("article_ready_day", 0)))
        manager.publications = [dict(item) for item in data.get("publications", []) if isinstance(item, dict)]
        for article in manager.publications:
            if article.get("resolution_applied") and "revenue_applied" not in article:
                article.update({
                    "audience_level": "Legacy", "audience_multiplier": 0.0,
                    "readers": 0, "editorial_revenue": 0.0,
                    "revenue_applied": True, "readership_change": 0,
                    "readership_after": manager.readership,
                    "readership_applied": True,
                })
        manager.commissions = [dict(item) for item in data.get("commissions", []) if isinstance(item, dict)]
        manager.next_commission_id = max(1, int(data.get("next_commission_id", 1)))
        manager.last_commission_roll_day = int(data.get("last_commission_roll_day", -1))
        if "rng_state" in data:
            manager.rng.setstate(_lists_to_tuples(data["rng_state"]))
        return manager


def _lists_to_tuples(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_lists_to_tuples(item) for item in value)
    if isinstance(value, dict):
        return {key: _lists_to_tuples(item) for key, item in value.items()}
    return value
