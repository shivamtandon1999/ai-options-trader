# MASTER_CONTEXT.md — AI-Powered Intraday Options Trading System
> Paste this file at the start of every new Claude session to restore full context instantly.
> Keep this file updated as the project evolves.

---

## Project Vision

Build a **locally-running AI-powered intraday options trading platform** for Indian markets (NSE) that:
- Analyzes live market data during 9:15 AM – 10:30/11:00 AM IST
- Recommends trades (with reasoning) based on current market conditions
- Tests and self-discovers the best strategies via backtesting
- Learns from failed trades via post-market self-analysis (user-triggered, not live learning)
- Visualizes setups on charts to help user make informed decisions
- Eventually paper trades, then goes live via broker API

**End goal:** A system that gives the trader a genuine statistical edge in intraday options trading — not magic prediction, but disciplined, data-driven decision support.

---

## Instruments in Scope

| Instrument | Type |
|---|---|
| Nifty 50 | Index Options (primary) |
| BankNifty | Index Options (primary) |
| 2 Large-cap stocks | TBD — to be finalized based on liquidity data (e.g. Reliance, HDFC Bank, Infosys) |

> Stock selection to be finalized once we pull and review liquidity/options volume data in Phase 1.

---

## Trading Window

- **Active hours:** 9:15 AM – 10:30/11:00 AM IST only
- **Two modes the system must support:**
  1. **Aggressive (momentum)** — plays off the open, fast signals
  2. **Conservative (setup-based)** — waits for pattern formation (ORB, VWAP reclaim, OI buildup, trendline break, etc.)
- User selects mode at session start based on risk appetite for the day

---

## Key Design Decisions

### No paid AI API needed
- The signal engine (predictions, strategy testing) uses **traditional ML: XGBoost, scikit-learn, PyTorch**
- Post-market analysis & trade explanation uses **Ollama (local LLM)** — runs on user's GPU, zero cost
- Claude is used as a **thinking partner / coding assistant only**, not embedded in the system
- This means zero ongoing AI API costs

### Broker & Data
- **Primary broker:** Zerodha (user has account)
- **Kite Connect API:** ₹2000/month — used for live price data, order placement, historical OHLCV
- **Kite limitations acknowledged:**
  - No full option chain in single call (must loop strikes)
  - OI data is end-of-day, not real-time
  - No Greeks directly
- **Gaps filled by:**
  - NSE website scraping → full option chain + live OI (free)
  - Black-Scholes calculation → Greeks & IV (computed locally)
  - NSEpy / Upstox → extended historical OHLCV beyond Kite's 60-day 1-min limit
  - NSE website → FII/DII data (free)
  - Opstra.definedge.com → historical OI data (free/low cost)

### Infrastructure
- **Local machine** for now (no cloud until funding secured)
- **Hardware:** RTX 3070Ti (8GB VRAM), i7 12th Gen, 16GB RAM
- Machine can run 24x7
- GPU used for: local LLM inference (Ollama), PyTorch model training
- Cloud migration planned once project proves out and funding is arranged

### UI
- Focus is accuracy over aesthetics for now
- Web dashboard (runs in browser) — easier cross-device access
- Charts: **lightweight-charts** (TradingView's open-source library) — free, full control
- No full TradingView integration for now

### OS
- Currently on Windows
- Linux install is an option if needed (Claude will flag if a step is easier on Linux)

---

## System Architecture (Planned)

```
┌─────────────────────────────────────────────────────┐
│                   DATA PIPELINE                     │
│  Kite Connect + NSE Scraper + NSEpy                 │
│  → OHLCV, Option Chain, OI, FII/DII, Futures OI    │
│  → Stored locally in SQLite / PostgreSQL            │
└────────────────────┬────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────┐
│               FEATURE ENGINEERING                   │
│  Price action, Volume, OI change, IV, Greeks,       │
│  VWAP, RSI, support/resistance, market breadth      │
└────────────────────┬────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────┐
│            STRATEGY ENGINE (ML Core)                │
│  XGBoost / scikit-learn signal models               │
│  100s of strategies backtested on historical data   │
│  Outputs: signal (Buy/Sell/Wait), confidence score, │
│  suggested strike, stop loss, target                │
└──────────┬─────────────────────────┬────────────────┘
           │                         │
┌──────────▼──────────┐   ┌──────────▼──────────────┐
│   LIVE TRADING UI   │   │   BACKTESTING ENGINE     │
│  Chart + signals    │   │  Simulate strategies on  │
│  Text recommendations│   │  historical data         │
│  Mode: Aggressive / │   │  P&L, win rate, drawdown │
│  Conservative       │   │  reports                 │
└──────────┬──────────┘   └─────────────────────────┘
           │
┌──────────▼──────────────────────────────────────────┐
│         POST-MARKET FEEDBACK LOOP (Ollama)          │
│  User marks failed trades after market close        │
│  System pulls that day's data for those trades      │
│  Local LLM analyzes: why it failed, what to avoid  │
│  Output: human-readable post-mortem report          │
│  Model retrains on updated data                     │
└─────────────────────────────────────────────────────┘
```

---

## Build Phases

### Phase 1 — Data Pipeline (START HERE)
- [ ] Set up project folder structure & GitHub repo
- [ ] Install dependencies (Python 3.11, required libraries)
- [ ] Build NSE option chain scraper (Nifty + BankNifty)
- [ ] Integrate Kite Connect for live + historical OHLCV
- [ ] Pull and store historical data (1 year minimum, 3 year target)
- [ ] Set up local database (SQLite to start)
- [ ] Validate data quality and completeness
- [ ] Finalize 2 large-cap stocks based on options liquidity data

### Phase 2 — Feature Engineering
- [ ] Price action features (OHLCV derived)
- [ ] Volume analysis
- [ ] OI change signals
- [ ] IV and Greeks (Black-Scholes computed)
- [ ] Technical indicators (VWAP, RSI, EMA, ATR)
- [ ] Market breadth / macro features (FII/DII, SGX Nifty)
- [ ] Time-of-day features (critical for 9:15–11 AM window)

### Phase 3 — Strategy Engine & Backtesting
- [ ] Define strategy templates (ORB, VWAP reclaim, OI buildup, straddle, etc.)
- [ ] Build backtesting framework
- [ ] Run 100+ strategy variations on historical data
- [ ] Score strategies: win rate, avg P&L, max drawdown, Sharpe ratio
- [ ] Select top strategies for live deployment

### Phase 4 — Live Signal Engine
- [ ] Real-time data ingestion (Kite WebSocket + NSE scraper)
- [ ] Signal generation during 9:15–11 AM window
- [ ] UI: chart with overlays + text recommendation
- [ ] Mode selector: Aggressive vs Conservative

### Phase 5 — Feedback Loop & Self-Improvement
- [ ] Post-market trade review UI (user marks failed trades)
- [ ] Ollama LLM integration for post-mortem analysis
- [ ] Automated report generation
- [ ] Model retraining pipeline

### Phase 6 — Paper Trading
- [ ] Connect to Frontpage or broker paper trading
- [ ] Run system in shadow mode (signals only, no real money)
- [ ] Track performance vs actual market for 4-6 weeks
- [ ] Refine before going live

---

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.11 |
| ML / Signal engine | XGBoost, scikit-learn, PyTorch |
| Local LLM | Ollama (Llama 3.1 8B or Mistral 7B) |
| Broker API | Zerodha Kite Connect (₹2000/month) |
| Historical data | NSEpy, Kite Connect, Upstox |
| Option chain / OI | NSE website scraper |
| Historical OI | Opstra.definedge.com |
| Database | SQLite (start) → PostgreSQL (scale) |
| Charts | lightweight-charts (TradingView OSS) |
| UI | Web dashboard (Flask or FastAPI backend) |
| Version control | Git + GitHub |
| GPU acceleration | CUDA (RTX 3070Ti) |

---

## Accuracy Expectations (Important)
- No system predicts markets with high accuracy consistently — that's a fact
- **Target: 55-60% win rate with good risk management = excellent edge**
- Anyone claiming 80-90% accuracy is misleading you
- System goal: be better than random, disciplined, improving over time
- Risk management (stop loss, position sizing) is as important as signal accuracy

---

## Open Questions / To Decide Later
- Which 2 large-cap stocks? (decide after Phase 1 liquidity analysis)
- Stop loss and position sizing rules (define before paper trading)
- How many days of failed trades before retraining? (suggest: weekly retraining cycle)
- Cloud provider when funding is ready (AWS / GCP / Hetzner)

---

## How to Use This File
1. At the start of every new Claude session, paste this entire file
2. Say: *"Here is my project context. I am continuing from Phase X. Today I want to work on [specific task]."*
3. After each session, update this file with:
   - What was built/decided
   - Any new open questions
   - Current phase status (check off completed items)
4. Commit updated file to GitHub after every session

---

## Current Status
- [x] Project vision defined
- [x] Architecture decided
- [x] Tech stack finalized
- [x] Data sources identified and gaps addressed
- [ ] GitHub repo created
- [ ] Phase 1 started

**Next session should start with:** Setting up the GitHub repo, Python environment, and beginning Phase 1 data pipeline.

---

*Last updated: Session 1 — Initial planning complete*
