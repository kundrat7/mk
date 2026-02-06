#!/usr/bin/env python3
"""
CLI entry point for the DeFi Liquidation Monitor scanner.

Usage:
    python run_scanner.py                  # scan all chains once
    python run_scanner.py --loop           # continuous scanning
    python run_scanner.py --chains arbitrum base   # specific chains
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from config.settings import CHAINS, DEFAULT_MONITOR_CONFIG, MonitorConfig
from data.store import init_db, save_scan
from monitor.scanner import scan_all


def main() -> None:
    parser = argparse.ArgumentParser(description="DeFi Liquidation Monitor – CLI Scanner")
    parser.add_argument(
        "--chains",
        nargs="+",
        choices=list(CHAINS.keys()),
        default=list(CHAINS.keys()),
        help="Chains to scan (default: all)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_MONITOR_CONFIG.health_factor_threshold,
        help="Health factor threshold (default: 1.05)",
    )
    parser.add_argument(
        "--min-profit",
        type=float,
        default=DEFAULT_MONITOR_CONFIG.min_profit_usd,
        help="Minimum profit in USD to report (default: 1.0)",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=DEFAULT_MONITOR_CONFIG.top_n,
        help="Number of top opportunities to show (default: 20)",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Run continuously with polling interval",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_MONITOR_CONFIG.poll_interval,
        help="Polling interval in seconds when --loop (default: 30)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(name)-30s %(levelname)-7s %(message)s",
    )

    config = MonitorConfig(
        health_factor_threshold=args.threshold,
        top_n=args.top_n,
        min_profit_usd=args.min_profit,
        poll_interval=args.interval,
    )

    init_db()

    while True:
        result = scan_all(chains=args.chains, config=config, include_history=True)
        scan_id = save_scan(result)

        print(f"\n{'='*80}")
        print(f"Scan #{scan_id} — {result.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print(f"Duration: {result.scan_duration_seconds:.1f}s")
        print(f"Opportunities found: {len(result.opportunities)}")
        print(f"{'='*80}")

        if result.opportunities:
            print(f"\n{'Chain':<12} {'Protocol':<14} {'Account':<14} "
                  f"{'HF':>8} {'Debt ($)':>12} {'Net Profit':>12} {'Margin':>8}")
            print("-" * 80)
            for opp in result.opportunities[: config.top_n]:
                short_addr = f"{opp.user[:6]}...{opp.user[-4:]}"
                print(
                    f"{opp.chain:<12} {opp.protocol:<14} {short_addr:<14} "
                    f"{opp.health_factor:>8.4f} {opp.total_debt_usd:>12,.2f} "
                    f"{opp.net_profit_usd:>12,.2f} {opp.profit_margin_pct:>7.2f}%"
                )
        else:
            print("\nNo profitable liquidation opportunities found.")

        print(f"\nProtocol stats: {result.protocol_stats}")

        if not args.loop:
            break

        print(f"\nSleeping {config.poll_interval}s before next scan...")
        time.sleep(config.poll_interval)


if __name__ == "__main__":
    main()
