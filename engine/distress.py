"""Bankrupt firm receivership, distressed asset auction, and lot reclamation (Semantics 31+).

When a firm goes bankrupt on Semantics 31+, any occupied commercial site or seeded
workplace enters a bounded receivership auction window instead of remaining a
permanent dead storefront on the skyline. Solvent firms in the same region and
currency can bid via escrowed, ledger-conserved transfers. At the end of the
auction window:
- Winning bids settle unpaid senior bank loans, then unpaid wage claims, with
  any surplus routed to ``SYS_GOV``; parcel and place ownership transfers cleanly
  to the acquiring firm without duplicating ``urban_construction_projects``.
- Unsold sites are reclaimed: the parcel is released back to vacant land and the
  closed place is retired from the live skyline.
"""
from __future__ import annotations

import json
from typing import Any

from .ledger import SYS_GOV, SYS_LOSS, Ledger, Leg
from .rationing import allocate_largest_remainder
from .semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
from .store import Store


DEFAULT_AUCTION_WINDOW_TICKS = 5
DEFAULT_RESERVE_BPS_OF_COST = 2500
DEFAULT_MIN_BID_INCREMENT_BPS = 500
DEFAULT_SEEDED_ASSET_VALUE_CENTS = 40_000


class DistressedAssetReceivership:
    """Deterministic receivership, escrowed bidding, and lot reclamation."""

    def __init__(self, economy: Any) -> None:
        self.e = economy
        self.store: Store = economy.store
        self.ledger: Ledger = economy.ledger
        self.engine_semantics_version = int(economy.engine_semantics_version)
        cfg = economy.config.get("distress")
        cfg = cfg if isinstance(cfg, dict) else {}
        self.enabled = (
            self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
            and bool(cfg.get("enabled", True))
        )
        self.auction_window_ticks = max(
            1, int(cfg.get("auction_window_ticks", DEFAULT_AUCTION_WINDOW_TICKS))
        )
        self.reserve_bps_of_cost = max(
            100, min(10000, int(cfg.get("reserve_bps_of_cost", DEFAULT_RESERVE_BPS_OF_COST)))
        )
        self.min_bid_increment_bps = max(
            100, min(5000, int(cfg.get("min_bid_increment_bps", DEFAULT_MIN_BID_INCREMENT_BPS)))
        )

    def _has_tables(self) -> bool:
        return bool(
            self.store.scalar(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='distressed_asset_auctions'"
            )
        )

    def _require_tables(self) -> None:
        if self.enabled and not self._has_tables():
            raise RuntimeError(
                "Semantics 31 distress receivership requires v042 distressed_asset_auctions tables"
            )

    def _account_currency(self, account_id: int) -> str | None:
        raw = self.store.scalar(
            "SELECT currency_code FROM accounts WHERE id=?",
            (int(account_id),),
            default=None,
        )
        return str(raw).upper() if raw is not None else None

    def open_receivership(
        self,
        tick: int,
        firm_id: int,
        *,
        reason: str,
        asset_context: dict[str, Any] | None = None,
        unpaid_loan_claims: list[dict[str, Any]] | None = None,
        unpaid_wage_claims: list[dict[str, Any]] | None = None,
    ) -> int | None:
        """Open a distressed storefront auction for a newly bankrupt firm."""
        if not self.enabled:
            return None
        self._require_tables()
        existing = self.store.query_one(
            "SELECT id FROM distressed_asset_auctions WHERE firm_id=?",
            (int(firm_id),),
        )
        if existing is not None:
            return int(existing["id"])
        firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (int(firm_id),))
        if not firm:
            return None
        ctx = asset_context or {}
        if ctx.get("parcel_id") is None and ctx.get("place_id") is None:
            return None
        region_id = ctx.get("region_id") or firm["region_id"]
        if region_id is None:
            region_id = self.store.scalar("SELECT id FROM regions ORDER BY id LIMIT 1")
        if region_id is None:
            return None
        region_row = self.store.query_one("SELECT * FROM regions WHERE id=?", (int(region_id),))
        currency = str(
            ctx.get("currency_code")
            or firm["currency_code"]
            or (region_row["currency_code"] if region_row else "USD")
            or "USD"
        ).upper()
        base_cost = int(ctx.get("cost_cents") or DEFAULT_SEEDED_ASSET_VALUE_CENTS)
        reserve_price = max(1_000, (base_cost * self.reserve_bps_of_cost) // 10_000)
        zone_key = str(ctx.get("zone_key") or "commercial")
        sector = str(firm["sector"] or "")
        building_type = str(
            ctx.get("building_type")
            or ("retail" if sector in {"retail", "food", "grocery"} else "office")
        )
        x = float(ctx.get("x") if ctx.get("x") is not None else (region_row["x"] if region_row else 0.5))
        y = float(ctx.get("y") if ctx.get("y") is not None else (region_row["y"] if region_row else 0.5))
        ends_tick = int(tick) + self.auction_window_ticks

        auction_id = self.store.insert(
            "distressed_asset_auctions",
            firm_id=int(firm_id),
            project_id=ctx.get("project_id"),
            parcel_id=ctx.get("parcel_id"),
            place_id=ctx.get("place_id"),
            region_id=int(region_id),
            zone_key=zone_key,
            building_type=building_type,
            x=x,
            y=y,
            currency_code=currency,
            escrow_account_id=None,
            reserve_price_cents=reserve_price,
            opened_tick=int(tick),
            auction_ends_tick=ends_tick,
            status="auctioning",
            highest_bid_id=None,
            highest_bidder_firm_id=None,
            highest_bid_cents=0,
            resolved_tick=None,
            settlement_txn_id=None,
        )

        for claim in unpaid_loan_claims or ():
            shortfall = int(claim.get("shortfall_cents") or 0)
            payout_acct = claim.get("payout_account_id")
            if shortfall <= 0 or payout_acct is None:
                continue
            if self._account_currency(int(payout_acct)) != currency:
                continue
            self.store.execute(
                "INSERT OR IGNORE INTO distressed_auction_claims("
                "auction_id,seniority,creditor_type,creditor_id,source_id,payout_account_id,shortfall_cents"
                ") VALUES(?,1,'bank',?,?,?,?)",
                (
                    auction_id,
                    int(claim["bank_id"]),
                    int(claim["loan_id"]),
                    int(payout_acct),
                    shortfall,
                ),
            )
        for claim in unpaid_wage_claims or ():
            shortfall = int(claim.get("shortfall_cents") or 0)
            payout_acct = claim.get("payout_account_id")
            if shortfall <= 0 or payout_acct is None:
                continue
            if self._account_currency(int(payout_acct)) != currency:
                continue
            self.store.execute(
                "INSERT OR IGNORE INTO distressed_auction_claims("
                "auction_id,seniority,creditor_type,creditor_id,source_id,payout_account_id,shortfall_cents"
                ") VALUES(?,2,'agent',?,?,?,?)",
                (
                    auction_id,
                    int(claim["agent_id"]),
                    int(claim["claim_id"]),
                    int(payout_acct),
                    shortfall,
                ),
            )

        if ctx.get("place_id") is not None:
            for extra_place in self.store.query(
                "SELECT id, created_tick FROM places "
                "WHERE owner_type='firm' AND owner_id=? AND active=1 AND id<>? ORDER BY id",
                (int(firm_id), int(ctx["place_id"])),
            ):
                extra_pid = int(extra_place["id"])
                closed = max(int(tick), int(extra_place["created_tick"] or 0))
                self.store.update("places", extra_pid, active=0, closed_tick=closed)
                self.store.execute(
                    "UPDATE occupancy_leases SET status='cancelled', ended_tick=? "
                    "WHERE place_id=? AND status='active'",
                    (int(tick), extra_pid),
                )
        if ctx.get("parcel_id") is not None:
            self.store.execute(
                "UPDATE urban_parcels SET owner_firm_id=NULL WHERE owner_firm_id=? AND id<>?",
                (int(firm_id), int(ctx["parcel_id"])),
            )
        else:
            self.store.execute(
                "UPDATE urban_parcels SET owner_firm_id=NULL WHERE owner_firm_id=?",
                (int(firm_id),),
            )

        self.store.log_event(
            tick,
            "bankrupt_auction_opened",
            {
                "auction_id": auction_id,
                "firm_id": int(firm_id),
                "firm_name": str(firm["name"]),
                "region_id": int(region_id),
                "parcel_id": ctx.get("parcel_id"),
                "place_id": ctx.get("place_id"),
                "reserve_price_cents": reserve_price,
                "auction_ends_tick": ends_tick,
                "currency_code": currency,
                "reason": reason,
            },
            phase="NIGHT_CLOSE",
            subject_type="firm",
            subject_id=int(firm_id),
            importance=2.5,
        )
        return auction_id

    def min_next_bid_cents(self, auction: Any) -> int:
        reserve = int(auction["reserve_price_cents"])
        highest = int(auction["highest_bid_cents"] or 0)
        if highest <= 0:
            return reserve
        increment = max(100, (highest * self.min_bid_increment_bps) // 10_000)
        return max(reserve, highest + increment)

    def _ensure_escrow_account(self, tick: int, auction: Any) -> int:
        if auction["escrow_account_id"] is not None:
            return int(auction["escrow_account_id"])
        auction_id = int(auction["id"])
        currency = str(auction["currency_code"] or "USD").upper()
        escrow_acct = self.ledger.create_account(
            "distress_auction",
            auction_id,
            "escrow",
            bank_id=None,
            label=f"distress_auction:{auction_id}:escrow",
            opening_cents=0,
            tick=tick,
            currency_code=currency,
        )
        self.store.update("distressed_asset_auctions", auction_id, escrow_account_id=escrow_acct)
        return escrow_acct

    def _refund_escrow_to_bidder_or_estate(
        self,
        tick: int,
        *,
        escrow_acct: int,
        bidder_firm_id: int | None,
        amount_cents: int,
        currency: str,
        memo: str,
    ) -> int:
        """Refund escrowed bid cash to solvent bidder, bankrupt bidder's unmet creditors, or SYS_GOV."""
        if bidder_firm_id is not None:
            firm_row = self.store.query_one(
                "SELECT account_id, status FROM firms WHERE id=?",
                (int(bidder_firm_id),),
            )
            if (
                firm_row is not None
                and str(firm_row["status"]) in ("private", "listed")
                and firm_row["account_id"] is not None
                and self._account_currency(int(firm_row["account_id"])) == currency
            ):
                return self.ledger.transfer(
                    tick,
                    escrow_acct,
                    int(firm_row["account_id"]),
                    amount_cents,
                    kind="distress_bid_refund",
                    memo=memo,
                )
            # If the bidder went bankrupt while holding an active escrow bid, route its
            # refund toward its own unmet receivership creditor claims before SYS_GOV.
            bidder_auc = self.store.query_one(
                "SELECT id FROM distressed_asset_auctions WHERE firm_id=? AND currency_code=? "
                "ORDER BY id DESC LIMIT 1",
                (int(bidder_firm_id), currency),
            )
            if bidder_auc is not None:
                rem = int(amount_cents)
                last_txn: int | None = None
                for seniority, tx_kind in (
                    (1, "distress_auction_recovery"),
                    (2, "distress_auction_wage_recovery"),
                ):
                    if rem <= 0:
                        break
                    raw_claims = self.store.query(
                        "SELECT * FROM distressed_auction_claims "
                        "WHERE auction_id=? AND seniority=? AND recovered_cents < shortfall_cents ORDER BY id",
                        (int(bidder_auc["id"]), seniority),
                    )
                    claims = [
                        c
                        for c in raw_claims
                        if self._account_currency(int(c["payout_account_id"])) == currency
                    ]
                    if not claims:
                        continue
                    unmet = {
                        int(c["id"]): int(c["shortfall_cents"]) - int(c["recovered_cents"])
                        for c in claims
                    }
                    pool = min(rem, sum(unmet.values()))
                    allocs = allocate_largest_remainder(pool, unmet)
                    for claim in claims:
                        cid = int(claim["id"])
                        pay = int(allocs.get(cid, 0))
                        if pay <= 0:
                            continue
                        last_txn = self.ledger.transfer(
                            tick,
                            escrow_acct,
                            int(claim["payout_account_id"]),
                            pay,
                            kind=tx_kind,
                            memo=f"{memo} estate claim {cid}",
                        )
                        self.store.update(
                            "distressed_auction_claims",
                            cid,
                            recovered_cents=int(claim["recovered_cents"]) + pay,
                        )
                        rem -= pay
                if rem <= 0 and last_txn is not None:
                    return last_txn
                gov_acct = self.ledger.ensure_system_account(SYS_GOV, currency_code=currency)
                return self.ledger.transfer(
                    tick,
                    escrow_acct,
                    gov_acct,
                    rem,
                    kind="distress_bid_refund",
                    memo=memo,
                )
        gov_acct = self.ledger.ensure_system_account(SYS_GOV, currency_code=currency)
        return self.ledger.transfer(
            tick,
            escrow_acct,
            gov_acct,
            amount_cents,
            kind="distress_bid_refund",
            memo=memo,
        )

    def bid_asset(
        self, tick: int, actor_id: int, action: dict[str, Any], *, phase: str = "EXECUTION"
    ) -> dict[str, Any]:
        """Place an escrowed bid on a bankrupt firm's distressed asset."""
        if not self.enabled:
            return {"ok": False, "reason": "distress auctions require Semantics 31"}
        self._require_tables()
        if phase != "EXECUTION":
            return {"ok": False, "reason": "bids require EXECUTION phase"}
        request_key = str(action.get("request_key") or "").strip()
        if not request_key:
            return {"ok": False, "reason": "request_key is required"}
        raw_aid = action.get("auction_id")
        raw_fid = action.get("firm_id")
        raw_bid = action.get("bid_cents")
        if (
            raw_aid is None
            or raw_fid is None
            or raw_bid is None
            or isinstance(raw_aid, bool)
            or isinstance(raw_fid, bool)
            or isinstance(raw_bid, bool)
        ):
            return {"ok": False, "reason": "auction_id, firm_id, and bid_cents must be integers"}
        try:
            auction_id = int(raw_aid)
            firm_id = int(raw_fid)
            bid_cents = int(raw_bid)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "auction_id, firm_id, and bid_cents must be integers"}

        prior = self.store.query_one(
            "SELECT * FROM distressed_auction_bids WHERE bidder_agent_id=? AND request_key=?",
            (int(actor_id), request_key),
        )
        if prior is not None:
            if (
                int(prior["auction_id"]) != auction_id
                or int(prior["bidder_firm_id"]) != firm_id
                or int(prior["bid_cents"]) != bid_cents
            ):
                return {"ok": False, "reason": "request_key reused with conflicting bid payload"}
            return {
                "ok": True,
                "bid_id": int(prior["id"]),
                "auction_id": int(prior["auction_id"]),
                "bid_cents": int(prior["bid_cents"]),
                "status": str(prior["status"]),
                "idempotent_retry": True,
            }

        actor = self.store.query_one("SELECT * FROM agents WHERE id=?", (int(actor_id),))
        if not actor or not actor["alive"]:
            return {"ok": False, "reason": "living actor required"}
        if bid_cents <= 0:
            return {"ok": False, "reason": "bid_cents must be positive"}

        auction = self.store.query_one(
            "SELECT * FROM distressed_asset_auctions WHERE id=?",
            (auction_id,),
        )
        if auction is None or str(auction["status"]) != "auctioning":
            return {"ok": False, "reason": "auction is not open"}
        if int(tick) < int(auction["opened_tick"]) or int(tick) >= int(auction["auction_ends_tick"]):
            return {"ok": False, "reason": "auction window is not active"}
        if firm_id == int(auction["firm_id"]):
            return {"ok": False, "reason": "bankrupt firm cannot bid on its own auction"}

        firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (firm_id,))
        if not firm or str(firm["status"]) not in ("private", "listed"):
            return {"ok": False, "reason": "active solvent firm required"}
        if firm["account_id"] is None:
            return {"ok": False, "reason": "bidding firm lacks an operating account"}
        if not self.e.legal.controls(int(actor_id), "firm", firm_id):
            return {"ok": False, "reason": "actor does not control bidding firm"}
        if int(firm["region_id"] or 0) != int(auction["region_id"]):
            return {"ok": False, "reason": "bidding firm must operate in the auction region"}
        firm_currency = str(firm["currency_code"] or "USD").upper()
        auction_currency = str(auction["currency_code"] or "USD").upper()
        if firm_currency != auction_currency:
            return {"ok": False, "reason": "currency mismatch with distressed auction"}

        min_bid = self.min_next_bid_cents(auction)
        if bid_cents < min_bid:
            return {"ok": False, "reason": f"bid below minimum {min_bid}"}

        firm_acct = int(firm["account_id"])
        prior_lead_check = (
            self.store.query_one(
                "SELECT * FROM distressed_auction_bids WHERE id=?",
                (int(auction["highest_bid_id"]),),
            )
            if auction["highest_bid_id"] is not None
            else None
        )
        own_refundable = (
            int(prior_lead_check["bid_cents"])
            if prior_lead_check is not None
            and str(prior_lead_check["status"]) == "leading"
            and int(prior_lead_check["bidder_firm_id"]) == firm_id
            else 0
        )
        if self.ledger.balance(firm_acct) + own_refundable < bid_cents:
            return {"ok": False, "reason": "insufficient firm cash for bid"}

        with self.store.savepoint("distress_bid"):
            escrow_acct = self._ensure_escrow_account(tick, auction)
            prior_lead = prior_lead_check
            if prior_lead is not None and str(prior_lead["status"]) == "leading":
                refund_txn = self._refund_escrow_to_bidder_or_estate(
                    tick,
                    escrow_acct=escrow_acct,
                    bidder_firm_id=int(prior_lead["bidder_firm_id"]),
                    amount_cents=int(prior_lead["bid_cents"]),
                    currency=auction_currency,
                    memo=f"outbid refund auction {auction_id}",
                )
                self.store.update(
                    "distressed_auction_bids",
                    int(prior_lead["id"]),
                    status="outbid",
                    refund_txn_id=refund_txn,
                )

            escrow_txn = self.ledger.transfer(
                tick,
                firm_acct,
                escrow_acct,
                bid_cents,
                kind="distress_bid_escrow",
                memo=f"bid auction {auction_id}",
            )
            bid_id = self.store.insert(
                "distressed_auction_bids",
                auction_id=auction_id,
                bidder_agent_id=int(actor_id),
                bidder_firm_id=firm_id,
                bid_cents=bid_cents,
                escrow_txn_id=escrow_txn,
                refund_txn_id=None,
                status="leading",
                placed_tick=int(tick),
                request_key=request_key,
            )
            self.store.update(
                "distressed_asset_auctions",
                auction_id,
                highest_bid_id=bid_id,
                highest_bidder_firm_id=firm_id,
                highest_bid_cents=bid_cents,
            )
            self.store.log_event(
                tick,
                "bankrupt_auction_bid",
                {
                    "auction_id": auction_id,
                    "bid_id": bid_id,
                    "firm_id": int(auction["firm_id"]),
                    "bidder_firm_id": firm_id,
                    "bidder_agent_id": int(actor_id),
                    "bid_cents": bid_cents,
                    "currency_code": auction_currency,
                },
                phase=phase,
                subject_type="firm",
                subject_id=firm_id,
                importance=2.0,
            )
        return {
            "ok": True,
            "bid_id": bid_id,
            "auction_id": auction_id,
            "bid_cents": bid_cents,
            "status": "leading",
        }

    def finalize(self, tick: int) -> None:
        """Settle due distressed auctions (sold -> creditor waterfall; unsold -> reclaim)."""
        if not self.enabled:
            return
        self._require_tables()
        due = self.store.query(
            "SELECT * FROM distressed_asset_auctions "
            "WHERE status='auctioning' AND auction_ends_tick <= ? ORDER BY id",
            (int(tick),),
        )
        for auction in due:
            with self.store.savepoint(f"distress_finalize_{int(auction['id'])}"):
                self._settle_auction(tick, auction)

    def _settle_auction(self, tick: int, auction: Any) -> None:
        auction_id = int(auction["id"])
        winner_firm_id = auction["highest_bidder_firm_id"]
        highest_bid_id = auction["highest_bid_id"]
        highest_bid_cents = int(auction["highest_bid_cents"] or 0)
        currency = str(auction["currency_code"] or "USD").upper()
        escrow_acct = auction["escrow_account_id"]

        winner_firm = (
            self.store.query_one("SELECT * FROM firms WHERE id=?", (int(winner_firm_id),))
            if winner_firm_id is not None
            else None
        )
        if winner_firm is None or str(winner_firm["status"]) == "bankrupt" or highest_bid_cents <= 0:
            if escrow_acct is not None:
                bal = self.ledger.balance(int(escrow_acct))
                if bal > 0:
                    refund_txn = self._refund_escrow_to_bidder_or_estate(
                        tick,
                        escrow_acct=int(escrow_acct),
                        bidder_firm_id=int(winner_firm_id) if winner_firm_id is not None else None,
                        amount_cents=bal,
                        currency=currency,
                        memo=f"cancelled auction {auction_id}",
                    )
                    if highest_bid_id is not None:
                        self.store.update(
                            "distressed_auction_bids",
                            int(highest_bid_id),
                            status="refunded",
                            refund_txn_id=refund_txn,
                        )
            self._reclaim_auction(tick, auction)
            return

        remaining = self.ledger.balance(int(escrow_acct)) if escrow_acct is not None else 0
        last_txn: int | None = None
        distributed_to_banks = 0
        distributed_to_wages = 0
        surplus_to_gov = 0

        for seniority, tx_kind in (
            (1, "distress_auction_recovery"),
            (2, "distress_auction_wage_recovery"),
        ):
            if remaining <= 0:
                break
            raw_claims = self.store.query(
                "SELECT * FROM distressed_auction_claims "
                "WHERE auction_id=? AND seniority=? AND recovered_cents < shortfall_cents ORDER BY id",
                (auction_id, seniority),
            )
            claims = [
                c
                for c in raw_claims
                if self._account_currency(int(c["payout_account_id"])) == currency
            ]
            if not claims:
                continue
            unmet = {
                int(c["id"]): int(c["shortfall_cents"]) - int(c["recovered_cents"])
                for c in claims
            }
            total_unmet = sum(unmet.values())
            pool = min(remaining, total_unmet)
            allocs = allocate_largest_remainder(pool, unmet)
            for claim in claims:
                cid = int(claim["id"])
                amt = int(allocs.get(cid, 0))
                if amt <= 0:
                    continue
                last_txn = self.ledger.transfer(
                    tick,
                    int(escrow_acct),
                    int(claim["payout_account_id"]),
                    amt,
                    kind=tx_kind,
                    memo=f"auction {auction_id} claim {cid}",
                )
                self.store.update(
                    "distressed_auction_claims",
                    cid,
                    recovered_cents=int(claim["recovered_cents"]) + amt,
                )
                remaining -= amt
                if seniority == 1:
                    distributed_to_banks += amt
                    loan_id = int(claim["source_id"])
                    bank_id = int(claim["creditor_id"])
                    bank_eng = getattr(self.e, "bank", None)
                    if bank_eng is not None and bank_eng.funding_policy is not None:
                        bank_row = self.store.query_one(
                            "SELECT equity_account_id, currency_code FROM banks WHERE id=?",
                            (bank_id,),
                        )
                        if bank_row is not None and bank_row["equity_account_id"] is not None:
                            loss_acct = self.ledger.system_account(
                                SYS_LOSS, currency_code=currency
                            )
                            loss_bal = max(0, self.ledger.balance(loss_acct))
                            rev = min(amt, loss_bal)
                            if rev > 0:
                                self.ledger.post(
                                    tick,
                                    "distress_auction_loan_recovery",
                                    [
                                        Leg(loss_acct, -rev, "reverse loan loss chargeoff"),
                                        Leg(
                                            int(bank_row["equity_account_id"]),
                                            rev,
                                            "distressed auction loan recovery",
                                        ),
                                    ],
                                    memo=f"auction {auction_id} loan {loan_id} recovery",
                                )
                    else:
                        loan_row = self.store.query_one(
                            "SELECT outstanding_cents FROM loans WHERE id=?",
                            (loan_id,),
                        )
                        if loan_row is not None:
                            new_out = max(0, int(loan_row["outstanding_cents"]) - amt)
                            self.store.update("loans", loan_id, outstanding_cents=new_out)
                else:
                    distributed_to_wages += amt

        if remaining > 0 and escrow_acct is not None:
            gov_acct = self.ledger.ensure_system_account(SYS_GOV, currency_code=currency)
            last_txn = self.ledger.transfer(
                tick,
                int(escrow_acct),
                gov_acct,
                remaining,
                kind="distress_auction_surplus",
                memo=f"auction {auction_id} surplus",
            )
            surplus_to_gov = remaining
            remaining = 0

        if auction["parcel_id"] is not None:
            self.store.update(
                "urban_parcels",
                int(auction["parcel_id"]),
                owner_firm_id=int(winner_firm_id),
            )
        if auction["project_id"] is not None:
            # Respect the unique `construction_active_firm` index (one active project per firm):
            # transfer the project when the buyer has no active project; otherwise close the
            # bankrupt project record while transferring the parcel and active place cleanly.
            buyer_has_project = bool(
                self.store.query_one(
                    "SELECT 1 FROM urban_construction_projects "
                    "WHERE firm_id=? AND status IN ('building','completed') AND id<>? LIMIT 1",
                    (int(winner_firm_id), int(auction["project_id"])),
                )
            )
            if buyer_has_project:
                self.store.update(
                    "urban_construction_projects",
                    int(auction["project_id"]),
                    status="closed",
                )
            else:
                self.store.update(
                    "urban_construction_projects",
                    int(auction["project_id"]),
                    firm_id=int(winner_firm_id),
                    status="completed",
                )
        if auction["place_id"] is not None:
            place_row = self.store.query_one(
                "SELECT metadata_json FROM places WHERE id=?",
                (int(auction["place_id"]),),
            )
            meta: dict[str, Any] = {}
            if place_row and place_row["metadata_json"]:
                try:
                    parsed = json.loads(str(place_row["metadata_json"]))
                    if isinstance(parsed, dict):
                        meta = parsed
                except (TypeError, ValueError):
                    meta = {"_raw_metadata_preserved": str(place_row["metadata_json"])[:240]}
            meta["acquired_from_auction_id"] = auction_id
            meta["acquired_tick"] = int(tick)
            if auction["parcel_id"] is not None:
                meta["parcel_id"] = int(auction["parcel_id"])
            if auction["building_type"]:
                meta.setdefault("building_type", str(auction["building_type"]))
            self.store.update(
                "places",
                int(auction["place_id"]),
                owner_type="firm",
                owner_id=int(winner_firm_id),
                name=f"{winner_firm['name']} Site",
                active=1,
                closed_tick=None,
                metadata_json=json.dumps(meta, sort_keys=True),
            )
        if highest_bid_id is not None:
            self.store.update("distressed_auction_bids", int(highest_bid_id), status="won")
        self.store.update(
            "distressed_asset_auctions",
            auction_id,
            status="sold",
            resolved_tick=int(tick),
            settlement_txn_id=last_txn,
        )
        self.store.log_event(
            tick,
            "bankrupt_asset_sold",
            {
                "auction_id": auction_id,
                "firm_id": int(auction["firm_id"]),
                "buyer_firm_id": int(winner_firm_id),
                "buyer_firm_name": str(winner_firm["name"]),
                "sale_price_cents": highest_bid_cents,
                "bank_recovery_cents": distributed_to_banks,
                "wage_recovery_cents": distributed_to_wages,
                "gov_surplus_cents": surplus_to_gov,
                "currency_code": currency,
            },
            phase="FINALIZE",
            subject_type="firm",
            subject_id=int(winner_firm_id),
            importance=3.0,
        )

    def _reclaim_auction(self, tick: int, auction: Any) -> None:
        auction_id = int(auction["id"])
        if auction["parcel_id"] is not None:
            self.store.update("urban_parcels", int(auction["parcel_id"]), owner_firm_id=None)
        if auction["project_id"] is not None:
            self.store.update("urban_construction_projects", int(auction["project_id"]), status="closed")
        if auction["place_id"] is not None:
            place_row = self.store.query_one(
                "SELECT created_tick FROM places WHERE id=?",
                (int(auction["place_id"]),),
            )
            closed_tick = max(
                int(tick),
                int(place_row["created_tick"] or 0) if place_row is not None else 0,
            )
            self.store.update("places", int(auction["place_id"]), active=0, closed_tick=closed_tick)
            self.store.execute(
                "UPDATE occupancy_leases SET status='cancelled',ended_tick=? "
                "WHERE place_id=? AND status='active'",
                (int(tick), int(auction["place_id"])),
            )
        self.store.update(
            "distressed_asset_auctions",
            auction_id,
            status="reclaimed",
            resolved_tick=int(tick),
        )
        self.store.log_event(
            tick,
            "bankrupt_asset_reclaimed",
            {
                "auction_id": auction_id,
                "firm_id": int(auction["firm_id"]),
                "region_id": int(auction["region_id"]),
                "parcel_id": auction["parcel_id"],
                "place_id": auction["place_id"],
            },
            phase="FINALIZE",
            subject_type="firm",
            subject_id=int(auction["firm_id"]),
            importance=2.0,
        )

    def open_auctions(self, *, region_id: int | None = None, limit: int = 8) -> list[dict[str, Any]]:
        """List currently auctioning distressed assets for prompts and turn observations."""
        if not self.enabled:
            return []
        self._require_tables()
        params: list[Any] = []
        where = "a.status='auctioning'"
        if region_id is not None:
            where += " AND a.region_id=?"
            params.append(int(region_id))
        params.append(max(1, min(50, int(limit))))
        rows = self.store.query(
            f"SELECT a.*, f.name AS firm_name, f.sector AS firm_sector "
            f"FROM distressed_asset_auctions a JOIN firms f ON f.id=a.firm_id "
            f"WHERE {where} ORDER BY a.auction_ends_tick, a.id LIMIT ?",
            params,
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            out.append({
                "auction_id": int(row["id"]),
                "firm_id": int(row["firm_id"]),
                "firm_name": str(row["firm_name"]),
                "sector": str(row["firm_sector"] or ""),
                "region_id": int(row["region_id"]),
                "building_type": str(row["building_type"]),
                "zone_key": str(row["zone_key"]),
                "currency_code": str(row["currency_code"]),
                "reserve_price_cents": int(row["reserve_price_cents"]),
                "highest_bid_cents": int(row["highest_bid_cents"] or 0),
                "highest_bidder_firm_id": (
                    int(row["highest_bidder_firm_id"])
                    if row["highest_bidder_firm_id"] is not None
                    else None
                ),
                "min_next_bid_cents": self.min_next_bid_cents(row),
                "auction_ends_tick": int(row["auction_ends_tick"]),
            })
        return out

    def check_invariants(self) -> None:
        """Verify resolved distressed auction escrows hold zero remaining balance."""
        if not self.enabled:
            return
        self._require_tables()
        rows = self.store.query(
            "SELECT id, status, escrow_account_id, highest_bid_cents "
            "FROM distressed_asset_auctions WHERE escrow_account_id IS NOT NULL ORDER BY id"
        )
        for row in rows:
            bal = self.ledger.balance(int(row["escrow_account_id"]))
            status = str(row["status"])
            if status in ("sold", "reclaimed") and bal != 0:
                raise RuntimeError(
                    f"distressed auction {row['id']} ({status}) has non-zero escrow balance {bal}"
                )
            if status == "auctioning" and bal != int(row["highest_bid_cents"] or 0):
                raise RuntimeError(
                    f"distressed auction {row['id']} escrow {bal} != leading bid {row['highest_bid_cents']}"
                )
