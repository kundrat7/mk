"""
Streamlit dashboard for the DeFi Liquidation Monitor.

Run with:
    streamlit run dashboard/app.py

The dashboard polls the scanner on a configurable interval and displays:
  1. Top at-risk positions sorted by potential profit
  2. Historical liquidation events and profitability
  3. Gas cost estimates vs profit margins
  4. Protocol-by-protocol breakdown
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

# Ensure project root is on the path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import CHAINS, DEFAULT_MONITOR_CONFIG, MonitorConfig
from data.store import (
    get_latest_opportunities,
    get_liquidation_history,
    get_protocol_breakdown,
    get_recent_scans,
    init_db,
    save_scan,
)
from monitor.scanner import scan_all

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="DeFi Liquidation Monitor",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Sidebar controls
# ---------------------------------------------------------------------------

st.sidebar.title("Configuration")

selected_chains = st.sidebar.multiselect(
    "Chains to monitor",
    options=list(CHAINS.keys()),
    default=list(CHAINS.keys()),
    format_func=lambda k: CHAINS[k].name,
)

hf_threshold = st.sidebar.slider(
    "Health factor threshold",
    min_value=1.00,
    max_value=1.50,
    value=1.05,
    step=0.01,
    help="Accounts with health factor below this value are considered at-risk.",
)

top_n = st.sidebar.number_input(
    "Top N positions to display",
    min_value=5,
    max_value=100,
    value=20,
)

min_profit = st.sidebar.number_input(
    "Minimum profit (USD)",
    min_value=0.0,
    max_value=10000.0,
    value=1.0,
    step=0.5,
)

poll_interval = st.sidebar.number_input(
    "Poll interval (seconds)",
    min_value=10,
    max_value=600,
    value=60,
)

scan_button = st.sidebar.button("Scan Now", type="primary", use_container_width=True)

config = MonitorConfig(
    health_factor_threshold=hf_threshold,
    top_n=int(top_n),
    poll_interval=int(poll_interval),
    min_profit_usd=min_profit,
)

# ---------------------------------------------------------------------------
# Initialize database
# ---------------------------------------------------------------------------

init_db()

# ---------------------------------------------------------------------------
# Main header
# ---------------------------------------------------------------------------

st.title("DeFi Liquidation Monitor")
st.caption("Real-time monitoring of at-risk lending positions on Ethereum L2s")

# ---------------------------------------------------------------------------
# Run scan (manual or auto)
# ---------------------------------------------------------------------------

if scan_button:
    with st.spinner("Scanning chains..."):
        result = scan_all(chains=selected_chains, config=config, include_history=True)
        save_scan(result)
    st.success(
        f"Scan complete — {len(result.opportunities)} opportunities found "
        f"in {result.scan_duration_seconds:.1f}s"
    )

# ---------------------------------------------------------------------------
# 1. Top at-risk positions by potential profit
# ---------------------------------------------------------------------------

st.header("Top At-Risk Positions")

opportunities = get_latest_opportunities(limit=int(top_n))

if opportunities:
    df_opp = pd.DataFrame(opportunities)

    # Format for display
    display_cols = {
        "chain": "Chain",
        "protocol": "Protocol",
        "user_address": "Account",
        "health_factor": "Health Factor",
        "total_collateral_usd": "Collateral ($)",
        "total_debt_usd": "Debt ($)",
        "liquidatable_debt_usd": "Liquidatable ($)",
        "gross_profit_usd": "Gross Profit ($)",
        "gas_cost_usd": "Gas Cost ($)",
        "net_profit_usd": "Net Profit ($)",
        "profit_margin_pct": "Margin (%)",
    }
    df_display = df_opp[[c for c in display_cols if c in df_opp.columns]].rename(
        columns=display_cols
    )

    # Truncate addresses for readability
    if "Account" in df_display.columns:
        df_display["Account"] = df_display["Account"].apply(
            lambda a: f"{a[:6]}...{a[-4:]}" if isinstance(a, str) and len(a) > 10 else a
        )

    # Color-code by health factor
    st.dataframe(
        df_display.style.format({
            "Health Factor": "{:.4f}",
            "Collateral ($)": "${:,.2f}",
            "Debt ($)": "${:,.2f}",
            "Liquidatable ($)": "${:,.2f}",
            "Gross Profit ($)": "${:,.2f}",
            "Gas Cost ($)": "${:,.4f}",
            "Net Profit ($)": "${:,.2f}",
            "Margin (%)": "{:.2f}%",
        }).background_gradient(
            subset=["Health Factor"],
            cmap="RdYlGn",
            vmin=0.8,
            vmax=1.1,
        ),
        use_container_width=True,
        height=min(35 * len(df_display) + 38, 740),
    )

    # Summary metrics
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Opportunities", len(df_opp))
    col2.metric("Avg Health Factor", f"{df_opp['health_factor'].mean():.4f}")
    col3.metric(
        "Total Net Profit",
        f"${df_opp['net_profit_usd'].sum():,.2f}",
    )
    col4.metric(
        "Best Margin",
        f"{df_opp['profit_margin_pct'].max():.2f}%",
    )
else:
    st.info(
        "No at-risk positions found yet. Click **Scan Now** to start monitoring, "
        "or wait for the first automatic scan."
    )


# ---------------------------------------------------------------------------
# 2. Gas Cost vs Profit Margin
# ---------------------------------------------------------------------------

st.header("Gas Cost vs Profit Analysis")

if opportunities:
    df_gas = pd.DataFrame(opportunities)

    col_left, col_right = st.columns(2)

    with col_left:
        st.subheader("Profit vs Gas Cost")
        chart_data = df_gas[["gas_cost_usd", "gross_profit_usd", "net_profit_usd"]].rename(
            columns={
                "gas_cost_usd": "Gas Cost",
                "gross_profit_usd": "Gross Profit",
                "net_profit_usd": "Net Profit",
            }
        )
        st.bar_chart(chart_data, height=350)

    with col_right:
        st.subheader("Profit Margin Distribution")
        st.bar_chart(
            df_gas["profit_margin_pct"].rename("Margin (%)"),
            height=350,
        )
else:
    st.info("Run a scan to see gas cost analysis.")


# ---------------------------------------------------------------------------
# 3. Historical Liquidation Events
# ---------------------------------------------------------------------------

st.header("Historical Liquidation Events")

liq_history = get_liquidation_history(limit=100)

if liq_history:
    df_hist = pd.DataFrame(liq_history)

    display_hist_cols = {
        "chain": "Chain",
        "protocol": "Protocol",
        "block_number": "Block",
        "tx_hash": "Tx Hash",
        "user_address": "Liquidated Account",
        "usd_value": "Value ($)",
    }

    df_hist_display = df_hist[
        [c for c in display_hist_cols if c in df_hist.columns]
    ].rename(columns=display_hist_cols)

    if "Tx Hash" in df_hist_display.columns:
        df_hist_display["Tx Hash"] = df_hist_display["Tx Hash"].apply(
            lambda h: f"{h[:10]}...{h[-6:]}" if isinstance(h, str) and len(h) > 16 else h
        )
    if "Liquidated Account" in df_hist_display.columns:
        df_hist_display["Liquidated Account"] = df_hist_display["Liquidated Account"].apply(
            lambda a: f"{a[:6]}...{a[-4:]}" if isinstance(a, str) and len(a) > 10 else a
        )

    st.dataframe(df_hist_display, use_container_width=True, height=400)

    # Event count by protocol
    st.subheader("Liquidation Events by Protocol")
    events_by_proto = df_hist.groupby(["chain", "protocol"]).size().reset_index(name="count")
    st.bar_chart(
        events_by_proto.set_index(
            events_by_proto["chain"] + " / " + events_by_proto["protocol"]
        )["count"],
        height=300,
    )
else:
    st.info("No historical liquidation events recorded yet.")


# ---------------------------------------------------------------------------
# 4. Protocol-by-Protocol Breakdown
# ---------------------------------------------------------------------------

st.header("Protocol Breakdown")

breakdown = get_protocol_breakdown()

if breakdown:
    df_break = pd.DataFrame(breakdown)

    for _, row in df_break.iterrows():
        chain_name = CHAINS.get(row["chain"], row["chain"])
        if hasattr(chain_name, "name"):
            chain_name = chain_name.name

        with st.expander(f"{chain_name} / {row['protocol']}", expanded=True):
            bcol1, bcol2, bcol3, bcol4 = st.columns(4)
            bcol1.metric("At-Risk Positions", row["total_opportunities"])
            bcol2.metric("Total Net Profit", f"${row['total_net_profit']:,.2f}")
            bcol3.metric("Avg Health Factor", f"{row['avg_health_factor']:.4f}")
            bcol4.metric("Min Health Factor", f"{row['min_health_factor']:.4f}")
else:
    st.info("Run a scan to see protocol breakdown.")


# ---------------------------------------------------------------------------
# Scan history
# ---------------------------------------------------------------------------

st.header("Scan History")

scans = get_recent_scans(limit=20)
if scans:
    df_scans = pd.DataFrame(scans)[
        ["timestamp", "duration_seconds", "num_opportunities"]
    ].rename(columns={
        "timestamp": "Time",
        "duration_seconds": "Duration (s)",
        "num_opportunities": "Opportunities",
    })
    st.dataframe(df_scans, use_container_width=True)
else:
    st.info("No scans recorded yet.")


# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------

st.divider()
st.caption(
    "This tool is for monitoring and research purposes only. "
    "Liquidation execution carries financial risk. Always verify on-chain data before acting."
)
