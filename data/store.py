"""
Simple in-memory data store that persists scan results to a local SQLite
database so the dashboard can display historical data across restarts.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from monitor.profit_calculator import ProfitEstimate
from monitor.scanner import ScanResult

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parent / "liquidation_monitor.db"


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    """Create tables if they don't exist."""
    conn = _get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS scan_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            duration_seconds REAL NOT NULL,
            num_opportunities INTEGER NOT NULL,
            protocol_stats TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id INTEGER NOT NULL,
            chain TEXT NOT NULL,
            protocol TEXT NOT NULL,
            user_address TEXT NOT NULL,
            health_factor REAL NOT NULL,
            total_collateral_usd REAL NOT NULL,
            total_debt_usd REAL NOT NULL,
            liquidatable_debt_usd REAL NOT NULL,
            gross_profit_usd REAL NOT NULL,
            gas_cost_usd REAL NOT NULL,
            net_profit_usd REAL NOT NULL,
            profit_margin_pct REAL NOT NULL,
            FOREIGN KEY (scan_id) REFERENCES scan_results(id)
        );

        CREATE TABLE IF NOT EXISTS liquidation_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chain TEXT NOT NULL,
            protocol TEXT NOT NULL,
            block_number INTEGER NOT NULL,
            tx_hash TEXT NOT NULL,
            user_address TEXT NOT NULL,
            usd_value REAL,
            timestamp TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_opp_net_profit
            ON opportunities(net_profit_usd DESC);
        CREATE INDEX IF NOT EXISTS idx_events_block
            ON liquidation_events(chain, block_number DESC);
    """)
    conn.close()
    logger.info("Database initialized at %s", DB_PATH)


def save_scan(result: ScanResult) -> int:
    """Persist a scan result and return the scan ID."""
    conn = _get_conn()
    cursor = conn.execute(
        """INSERT INTO scan_results (timestamp, duration_seconds, num_opportunities, protocol_stats)
           VALUES (?, ?, ?, ?)""",
        (
            result.timestamp.isoformat(),
            result.scan_duration_seconds,
            len(result.opportunities),
            json.dumps(result.protocol_stats),
        ),
    )
    scan_id = cursor.lastrowid

    for opp in result.opportunities:
        conn.execute(
            """INSERT INTO opportunities
               (scan_id, chain, protocol, user_address, health_factor,
                total_collateral_usd, total_debt_usd, liquidatable_debt_usd,
                gross_profit_usd, gas_cost_usd, net_profit_usd, profit_margin_pct)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                scan_id, opp.chain, opp.protocol, opp.user,
                opp.health_factor, opp.total_collateral_usd, opp.total_debt_usd,
                opp.liquidatable_debt_usd, opp.gross_profit_usd, opp.gas_cost_usd,
                opp.net_profit_usd, opp.profit_margin_pct,
            ),
        )

    # Save Aave liquidation events
    now = datetime.now(timezone.utc).isoformat()
    for evt in result.aave_liquidations:
        conn.execute(
            """INSERT OR IGNORE INTO liquidation_events
               (chain, protocol, block_number, tx_hash, user_address, usd_value, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (evt.chain, "aave_v3", evt.block_number, evt.tx_hash, evt.user, None, now),
        )

    # Save Compound liquidation events
    for evt in result.compound_liquidations:
        conn.execute(
            """INSERT OR IGNORE INTO liquidation_events
               (chain, protocol, block_number, tx_hash, user_address, usd_value, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                evt.chain, "compound_v3", evt.block_number, evt.tx_hash,
                evt.borrower, evt.usd_value / 1e8 if evt.usd_value else None, now,
            ),
        )

    conn.commit()
    conn.close()
    logger.info("Saved scan %d with %d opportunities", scan_id, len(result.opportunities))
    return scan_id


def get_latest_opportunities(limit: int = 20) -> list[dict]:
    """Fetch the most recent set of opportunities."""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT o.* FROM opportunities o
           JOIN scan_results s ON o.scan_id = s.id
           ORDER BY s.timestamp DESC, o.net_profit_usd DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_recent_scans(limit: int = 50) -> list[dict]:
    """Fetch recent scan summaries."""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM scan_results ORDER BY timestamp DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_liquidation_history(limit: int = 100) -> list[dict]:
    """Fetch recent liquidation events across all chains/protocols."""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM liquidation_events ORDER BY block_number DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_protocol_breakdown() -> list[dict]:
    """Aggregate opportunity counts and profit by chain/protocol."""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT chain, protocol,
                  COUNT(*) as total_opportunities,
                  SUM(net_profit_usd) as total_net_profit,
                  AVG(health_factor) as avg_health_factor,
                  MIN(health_factor) as min_health_factor
           FROM opportunities o
           JOIN scan_results s ON o.scan_id = s.id
           WHERE s.id = (SELECT MAX(id) FROM scan_results)
           GROUP BY chain, protocol
           ORDER BY total_net_profit DESC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
