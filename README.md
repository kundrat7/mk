# DeFi Liquidation Monitor

Real-time monitoring of at-risk lending positions on Ethereum Layer 2 networks (Arbitrum, Optimism, Base) across Aave V3 and Compound V3.

## Features

- **Multi-chain scanning** — Arbitrum, Optimism, and Base in parallel
- **Protocol support** — Aave V3 (health factor) and Compound V3 (synthetic health factor)
- **Profit estimation** — Calculates liquidation bonus minus gas costs
- **Streamlit dashboard** with:
  - Top 20 at-risk positions ranked by net profit
  - Historical liquidation event log
  - Gas cost vs profit margin analysis
  - Protocol-by-protocol breakdown
- **Persistent storage** — SQLite database survives restarts
- **CLI scanner** — Run one-shot or continuous scans from the terminal

## Project Structure

```
├── config/
│   └── settings.py          # Chain configs, contract addresses, parameters
├── protocols/
│   ├── abis.py              # Minimal ABI fragments for Aave V3 & Compound V3
│   ├── web3_provider.py     # Multi-chain Web3 provider manager
│   ├── aave_v3.py           # Aave V3 health factor reads + event scanning
│   └── compound_v3.py       # Compound V3 synthetic HF + event scanning
├── monitor/
│   ├── profit_calculator.py # Liquidation profit & gas cost estimation
│   └── scanner.py           # Multi-chain scan orchestrator
├── data/
│   └── store.py             # SQLite persistence layer
├── dashboard/
│   └── app.py               # Streamlit frontend
├── run_scanner.py           # CLI entry point
└── requirements.txt
```

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run a one-shot scan from the CLI
python run_scanner.py

# Run continuous scanning
python run_scanner.py --loop --interval 60

# Launch the dashboard
streamlit run dashboard/app.py
```

## Configuration

### RPC Endpoints

By default the monitor uses public RPC endpoints. For production use, set environment variables to use dedicated providers:

```bash
export ARBITRUM_RPC_URL="https://arb-mainnet.g.alchemy.com/v2/YOUR_KEY"
export OPTIMISM_RPC_URL="https://opt-mainnet.g.alchemy.com/v2/YOUR_KEY"
export BASE_RPC_URL="https://base-mainnet.g.alchemy.com/v2/YOUR_KEY"
```

### Scan Parameters

From the CLI:
```bash
python run_scanner.py \
  --chains arbitrum base \
  --threshold 1.10 \
  --min-profit 5.0 \
  --top-n 50
```

Or adjust the sidebar controls in the Streamlit dashboard.

## How It Works

1. **Borrower discovery** — Scans recent `Transfer` events on debt tokens (Aave) or base-token withdrawals (Compound) to build a set of active borrowers.
2. **Health factor reads** — Calls `getUserAccountData` (Aave) or computes a synthetic HF from collateral balances and liquidation factors (Compound).
3. **Profit estimation** — For each at-risk account, calculates the liquidatable debt amount, the liquidation bonus, and subtracts estimated L2 gas costs.
4. **Dashboard** — Renders the top opportunities, historical events, and protocol breakdown via Streamlit.

## Disclaimer

This tool is for **monitoring and research purposes only**. Liquidation execution carries financial risk. Always verify on-chain data independently before acting.
