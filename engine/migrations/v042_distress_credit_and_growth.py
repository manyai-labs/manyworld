"""Additive distress receivership, citizen credit bureau, and city growth tables (Semantics 31)."""
from __future__ import annotations

NAME = "distress_credit_and_growth"

TABLES = frozenset({
    "distressed_asset_auctions",
    "distressed_auction_claims",
    "distressed_auction_bids",
    "citizen_credit_profiles",
    "personal_bankruptcy_filings",
    "city_pressure_snapshots",
})

_DDL_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS distressed_asset_auctions (
        id                      INTEGER PRIMARY KEY,
        firm_id                 INTEGER NOT NULL UNIQUE REFERENCES firms(id),
        project_id              INTEGER REFERENCES urban_construction_projects(id),
        parcel_id               INTEGER REFERENCES urban_parcels(id),
        place_id                INTEGER REFERENCES places(id),
        region_id               INTEGER NOT NULL REFERENCES regions(id),
        zone_key                TEXT NOT NULL,
        building_type           TEXT NOT NULL,
        x                       REAL NOT NULL,
        y                       REAL NOT NULL,
        currency_code           TEXT NOT NULL,
        escrow_account_id       INTEGER UNIQUE REFERENCES accounts(id),
        reserve_price_cents     INTEGER NOT NULL CHECK(reserve_price_cents >= 0),
        opened_tick             INTEGER NOT NULL CHECK(opened_tick >= 0),
        auction_ends_tick       INTEGER NOT NULL CHECK(auction_ends_tick >= opened_tick),
        status                  TEXT NOT NULL CHECK(status IN ('auctioning','sold','reclaimed')),
        highest_bid_id          INTEGER,
        highest_bidder_firm_id  INTEGER REFERENCES firms(id),
        highest_bid_cents       INTEGER NOT NULL DEFAULT 0 CHECK(highest_bid_cents >= 0),
        resolved_tick           INTEGER CHECK(resolved_tick IS NULL OR resolved_tick >= opened_tick),
        settlement_txn_id       INTEGER REFERENCES transactions(id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_distressed_auctions_status
        ON distressed_asset_auctions(status, auction_ends_tick, region_id, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS distressed_auction_claims (
        id                  INTEGER PRIMARY KEY,
        auction_id          INTEGER NOT NULL REFERENCES distressed_asset_auctions(id),
        seniority           INTEGER NOT NULL CHECK(seniority IN (1, 2)),
        creditor_type       TEXT NOT NULL CHECK(creditor_type IN ('bank','agent')),
        creditor_id         INTEGER NOT NULL,
        source_id           INTEGER NOT NULL,
        payout_account_id   INTEGER NOT NULL REFERENCES accounts(id),
        shortfall_cents     INTEGER NOT NULL CHECK(shortfall_cents > 0),
        recovered_cents     INTEGER NOT NULL DEFAULT 0
                            CHECK(recovered_cents >= 0 AND recovered_cents <= shortfall_cents),
        UNIQUE(auction_id, creditor_type, source_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_distressed_claims_auction
        ON distressed_auction_claims(auction_id, seniority, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS distressed_auction_bids (
        id              INTEGER PRIMARY KEY,
        auction_id      INTEGER NOT NULL REFERENCES distressed_asset_auctions(id),
        bidder_agent_id INTEGER NOT NULL REFERENCES agents(id),
        bidder_firm_id  INTEGER NOT NULL REFERENCES firms(id),
        bid_cents       INTEGER NOT NULL CHECK(bid_cents > 0),
        escrow_txn_id   INTEGER NOT NULL REFERENCES transactions(id),
        refund_txn_id   INTEGER REFERENCES transactions(id),
        status          TEXT NOT NULL CHECK(status IN ('leading','outbid','won','refunded')),
        placed_tick     INTEGER NOT NULL CHECK(placed_tick >= 0),
        request_key     TEXT NOT NULL,
        UNIQUE(bidder_agent_id, request_key)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_distressed_bids_auction
        ON distressed_auction_bids(auction_id, status, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS citizen_credit_profiles (
        agent_id                       INTEGER PRIMARY KEY REFERENCES agents(id),
        credit_score                   INTEGER NOT NULL DEFAULT 650
                                       CHECK(credit_score BETWEEN 300 AND 850),
        bankruptcy_cooldown_until_tick INTEGER NOT NULL DEFAULT 0
                                       CHECK(bankruptcy_cooldown_until_tick >= 0),
        bankruptcy_count               INTEGER NOT NULL DEFAULT 0
                                       CHECK(bankruptcy_count >= 0),
        eviction_count                 INTEGER NOT NULL DEFAULT 0
                                       CHECK(eviction_count >= 0),
        rent_arrears_cents             INTEGER NOT NULL DEFAULT 0
                                       CHECK(rent_arrears_cents >= 0),
        arrears_ticks                  INTEGER NOT NULL DEFAULT 0
                                       CHECK(arrears_ticks >= 0),
        shelter_status                 TEXT NOT NULL DEFAULT 'housed'
                                       CHECK(shelter_status IN ('housed','grace','emergency_shelter')),
        last_updated_tick              INTEGER NOT NULL DEFAULT 0
                                       CHECK(last_updated_tick >= 0)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_credit_profiles_shelter
        ON citizen_credit_profiles(shelter_status, agent_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS personal_bankruptcy_filings (
        id                      INTEGER PRIMARY KEY,
        agent_id                INTEGER NOT NULL REFERENCES agents(id),
        filed_tick              INTEGER NOT NULL CHECK(filed_tick >= 0),
        currency_code           TEXT NOT NULL,
        exempt_floor_cents      INTEGER NOT NULL CHECK(exempt_floor_cents >= 0),
        liquidated_cents        INTEGER NOT NULL CHECK(liquidated_cents >= 0),
        discharged_cents        INTEGER NOT NULL CHECK(discharged_cents >= 0),
        discharged_loans_count  INTEGER NOT NULL CHECK(discharged_loans_count >= 0),
        score_before            INTEGER NOT NULL CHECK(score_before BETWEEN 300 AND 850),
        score_after             INTEGER NOT NULL CHECK(score_after BETWEEN 300 AND 850),
        cooldown_until_tick     INTEGER NOT NULL CHECK(cooldown_until_tick >= filed_tick),
        request_key             TEXT NOT NULL,
        UNIQUE(agent_id, request_key)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_personal_bankruptcy_agent
        ON personal_bankruptcy_filings(agent_id, filed_tick)
    """,
    """
    CREATE TABLE IF NOT EXISTS city_pressure_snapshots (
        tick                       INTEGER NOT NULL CHECK(tick >= 0),
        region_id                  INTEGER NOT NULL REFERENCES regions(id),
        population                 INTEGER NOT NULL CHECK(population >= 0),
        housing_occupancy_bps      INTEGER NOT NULL CHECK(housing_occupancy_bps BETWEEN 0 AND 10000),
        market_rent_multiplier_bps INTEGER NOT NULL CHECK(market_rent_multiplier_bps BETWEEN 10000 AND 25000),
        hospital_load_bps          INTEGER NOT NULL CHECK(hospital_load_bps BETWEEN 0 AND 10000),
        university_load_bps        INTEGER NOT NULL CHECK(university_load_bps BETWEEN 0 AND 10000),
        commercial_vacancy_bps     INTEGER NOT NULL CHECK(commercial_vacancy_bps BETWEEN 0 AND 10000),
        outer_ring_index           INTEGER NOT NULL CHECK(outer_ring_index >= 0),
        recommended_templates_json TEXT NOT NULL DEFAULT '[]',
        expansion_signal           TEXT NOT NULL
                                   CHECK(expansion_signal IN ('stable','construct','charter_city','build_corridor')),
        PRIMARY KEY(tick, region_id)
    )
    """,
)

SQL = "\n".join(stmt.strip() + ";" for stmt in _DDL_STATEMENTS) + "\n"

_EXPECTED_INDEXES = (
    "ix_distressed_auctions_status",
    "ix_distressed_claims_auction",
    "ix_distressed_bids_auction",
    "ix_credit_profiles_shelter",
    "ix_personal_bankruptcy_agent",
)


def verify(conn) -> None:
    existing_tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    missing = sorted(TABLES - existing_tables)
    if missing:
        raise RuntimeError("missing v042 tables: " + ",".join(missing))
    for index in _EXPECTED_INDEXES:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone():
            raise RuntimeError(f"missing index {index}")
