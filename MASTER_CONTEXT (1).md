# MASTER_CONTEXT.md — AI Intraday Options Trading System
> **Purpose:** This file is the single source of truth for the project. Paste it at the
> start of any new Claude session (any account, any machine) to resume exactly here.
> **Last updated: Session 4 — full conversation consolidated; awaiting Breeze API key
> to test live-data suitability before ANY further building.**

---

## 0. WHERE WE ARE RIGHT NOW (read this first)
- All planning/decisions are LOCKED (see change log below).
- A first-pass codebase was built earlier (Session 3) on the OLD assumptions
  (Kite + NSE scraper + delta-proxy premiums). It is now PARTIALLY OBSOLETE and will be
  reworked once the data source is settled. Treat existing code as reference only.
- **NEXT ACTION (user):** open ICICI Direct account, create a Breeze API app, get API
  Key + Secret.
- **NEXT ACTION (Claude, only after key exists):** run TWO live-suitability tests, then
  build the data layer. NOTHING is built until the key is in hand and tests are run.
- The two tests that decide the live-data source:
  1. Does Breeze `get_option_chain_quotes` return a FULL chain in ONE billable call,
     and how fresh is it? (If yes → Breeze can power live.)
  2. Does Kite WebSocket stream the option strike-band cleanly? (Free, no REST cap.)

---

## 1. VISION
Local, free-to-run decision-SUPPORT system for intraday OPTIONS trading on Indian
markets. Active only in the 9:15–11:00 AM IST morning window. Goal: discover and
HONESTLY validate a statistical edge (~55–60% win-rate target, hard to reach), with a
manual post-market feedback loop. NOT a profit guarantee. Every decision is data-driven
— "a strategy good now may be bad in 10 seconds; one dormant for 6 months may be the
only one working a year later." No guessing, ever.

Honest reality kept front-of-mind: most retail intraday F&O traders lose money (per
SEBI studies). The system's job is partly to SAVE the user from bad trades, not just
find good ones. Backtest → simulate → paper (6 months) → maybe real money. Never skip a
stage.

---

## 2. INSTRUMENTS & SCOPE
- OPTIONS-ONLY across four underlyings: NIFTY, BANKNIFTY, RELIANCE, INFOSYS.
  - Reliance + Infosys chosen (different sectors). Their chains are thinner → narrower
    ATM strike band tracked.
  - RELIANCE/INFOSYS are traded as OPTIONS too — NOT equity/cash. No cash trades anywhere.
- BUY options only (no selling) — limited capital, defined risk. Therefore THETA decay
  and IV are first-class enemies the system MUST model DAILY (not just on expiry).
- User usually avoids expiry day (~2/10 times trades it), but decay/IV handling is
  required regardless.
- MCX GOLD + the YouTube-trader strategy → Phase 5+ (separate data pipeline).

## 3. TRADING WINDOW & MODES
- 9:15–11:00 AM IST only.
- Two modes: Aggressive (momentum off the open) and Conservative (wait for setup).
  Both supported; composer blends by regime.

---

## 4. COMPLETE CHANGE LOG (everything decided across all sessions)

### Data
- HISTORICAL training data → ICICI Breeze (verified: ~3 yrs free, real 1-min option
  premiums + OI, INCLUDING expired contracts — solves Kite's 60-day/expired-options gap).
- Kite = secondary/fallback for historical.
- Delta-proxy premium APPROXIMATION is REMOVED entirely. Everything trains/tests on REAL
  option data. No approximation anywhere.
- LIVE morning feed source = UNDECIDED until tested vs Breeze 5,000-call/day limit.
- NSE scraper = NOT deleted; kept as a candidate live-feed provider.
- EOD append (during paper/live trading) saves ALL data that day — spot OHLCV for all
  underlyings, every tracked option's premium + OI, India VIX, futures + futures OI,
  FII/DII — not just options. Grows the archive for retraining.
- OI true resolution = 3 minutes (NSE publishes that slowly). Polling OI faster is
  pointless regardless of vendor/cost.
- Data layer built with a SWAPPABLE "live feed provider" interface so the live source
  can change (Breeze ↔ Kite WS ↔ NSE scraper) without a rewrite.

### Three data flows (all from the data layer)
1. Historical backfill (now) → train the model. SETTLED on Breeze.
2. Live session feed (9:15–11:00) → real-time recommendations + trade monitor. SOURCE
   PLUGGABLE, decided after tests.
3. EOD full-archive append → grow archive → manual retrain. SETTLED on Breeze.

### Data availability facts (verified, so we don't relearn them)
- Kite: 1-min history only ~60 days; NO intraday history for EXPIRED options; futures
  get continuous DAY candles only; historical OI via oi=1 for active contracts.
- Kite candle lookback: minute 60d, 3–10min 100d, 15–30min 200d, 60min 400d, day 2000d.
- Kite WebSocket streaming does NOT count against REST limits (key for live feed).
- Breeze: get_historical_data_v2 supports options at 1-min (and flaky 1-sec), per
  strike+expiry, includes OI, ~3 yrs, free, works for EXPIRED contracts. Max 1000
  candles/request. Rate limit ~75–100 calls/min and 5,000/day. v2 endpoint has had
  reliability bugs → needs retry/backoff. Data NOT corporate-action adjusted (matters
  for stock options across splits/bonus/dividends).
- Breeze get_option_chain_quotes = one-call chain snapshot (suitability for live TBD).
- NSE website: no free historical intraday option chain; scraping only captures
  going-forward. No hard call cap but can be throttled/blocked.
- India VIX = an index → long history available.
- Paid vendors (TrueData, Global Datafeeds): deep 1-min options is scarce even paid —
  GDFL keeps 1-min only ~3 months, 15-min ~6 months, daily since 2010. TrueData Options
  Decoder ₹999+GST (real-time, 2-sec refresh) / ₹499+GST (1-min); API depth quote-on-
  request. These are a "once proven & funded" upgrade, not day-one.

### Live-feed decision (the fork after key arrives)
- Most likely answer: Kite WebSocket for live (free, no REST cap, you already have
  Zerodha) + Breeze for historical/EOD. NSE scraper = no-cost fallback. Paid vendor WS =
  future paid upgrade.
- If Breeze one-call chain snapshot passes the limit math, Breeze may power live too and
  the split is unnecessary. Decide empirically.
- Per-strike math that forces this: ~ATM±5 strikes ×2 ×4 underlyings +spot/VIX/futures ≈
  ~95 instruments/poll. At 30-sec polling ×3h = ~34,200 calls → blows past 5,000/day IF
  per-strike billed. One-call chain snapshot collapses this to ~2,520/day → safe.

### Model
- TWO-LAYER design:
  - Directional/underlying BRAIN: trained on YEARS of real index/VIX/futures data.
  - Option-execution LAYER: uses REAL option data for actual entry/exit/P&L (theta-aware).
- Algorithm: XGBoost / scikit-learn (CPU-fine, fast). Walk-forward validation (train on
  past, test on strictly-later data — no look-ahead). Watch TEST AUC: ~0.5 = no edge.
- RETRAINING: MANUAL trigger only. ALWAYS on the FULL cumulative dataset (never last-N-
  days) so the model NEVER forgets. Mistakes added as new labeled examples (weighted
  more). XGBoost retrains fresh on expanded data (no overwriting → no catastrophic
  forgetting).
- MODEL VERSIONING: keep last 10 versions with metadata (training window, date, metrics);
  one-command ROLLBACK.
- New stock swap: pre-collect that symbol's data daily → spin a NEW model version →
  switch. Generic per-symbol capture supports this.

### Strategies & decision logic
- Expand library from 10 → ~18 proven strategies. Existing 10: ORB, VWAP_reclaim,
  EMA_9_20, RSI_reversal, OI_buildup, PCR_extreme, OI_wall_bounce, momentum_cont,
  gap_fade, vol_breakout. ADD: SuperTrend, Bollinger squeeze, prev-day high/low breakout,
  first-hour range, CPR (central pivot range), Heikin-Ashi trend, MACD momentum, IV-rank
  filter.
- COMPOSER: detects regime → asks all strategies → weights each by its MEASURED per-
  regime win-rate from the trade journal → blends agreeing signals → no edge/disagreement
  = NO TRADE. NEVER permanently deletes a strategy; only down-weights, so dormant ones
  REVIVE when data favors them. Recurring winning blends can be promoted to named strats.
- MATHEMATICAL STOP-LOSS (never random): computed from ATR + recent swing structure +
  volatility, placed on the UNDERLYING level then translated to a premium level (premium
  SLs get whipsawed by IV/theta noise).
- LIVE TRADE MONITOR states once user is in a trade: HOLD / WATCH (near SL) / EXIT-NOW
  (even before SL if it predicts SL will hit soon) / WIDEN-SL / TRAIL-SL. User tells the
  system "I'm in"; system then continuously re-evaluates on live data.
- REPORTS: daily, weekly, monthly — list EVERY strategy known, which fired, which
  executed, correct/wrong tallies per strategy AND per regime.
- Optional CIRCUIT-BREAKER: daily loss limit passed as script input; infinite if not set.

### Execution
- User places EVERY trade MANUALLY (paper or real). System only recommends + monitors,
  NEVER sends orders / touches money / uses order APIs.
- Breeze/Kite used as DATA sources only for now (so Breeze static-IP rule, which is an
  order-placement requirement, is IRRELEVANT for now).
- Execution AUTOMATION deferred to Phase 5 (with commodities).
- Paper trading ~6 months before any real money; start small, scale gradually.

### Tooling / Charts
- CHARTS: lightweight-charts (TradingView's free open-source lib). Full TradingView
  platform/widget integration DROPPED (free embed is display-only, can't render our
  signals).
- Chart shows: candlesticks + VWAP + EMAs + signal arrows (green up = LONG_CE, red down
  = LONG_PE) + mathematical SL/target lines.
- TWO modes required: LIVE (from live feed) and REPLAY-SIMULATION ("as if live" from past
  data, no broker needed).
- Side panel: current recommendation (reason, regime, model confidence) + trade-monitor
  state once in a trade. Plus a small table of the day's trades with running P&L.
- Stack: FastAPI backend + lightweight-charts front end. Free, local, no API keys.
- Build order: dashboard is LAST (after data layer, model, monitor, strategies, reports);
  built against the REPLAY simulator first (works with no broker).
- No paid AI APIs anywhere. Local Ollama (Llama 3.1 / Mistral) for post-market analysis
  only; XGBoost/scikit-learn for the model.

### Infrastructure
- Local machine: RTX 3070Ti (8GB VRAM), i7 12th Gen, 16GB RAM, Windows (Python 3.12.8).
  Can run 24x7. Databricks ruled out. Cloud (DigitalOcean/Hetzner) only post-funding.
- Code lives in GitHub (user uploads manually; no local git installed). This file is the
  curated cross-machine/cross-account memory.

---

## 5. BUILD ORDER (nothing starts until Breeze key + live tests done)
0. (USER) Get ICICI Breeze API key + secret.
1. (TESTS) Breeze one-call chain snapshot vs limit; Kite WS stream of strike band.
   → DECIDE live-feed source.
2. Data layer: swappable live-feed interface; Breeze historical backfill (rate-limit-
   aware, selective ATM-band); EOD full-archive append; live providers (Breeze-live +
   Kite-WS + NSE-scraper) behind the interface.
3. Model versioning + rollback registry.
4. Two-layer model (directional brain + option-execution layer); walk-forward training;
   manual full-dataset retrain.
5. Backtester + replay simulator reworked to use REAL option premiums (delete delta proxy).
6. Strategy library → ~18; composer with never-permanently-killed weighting; mathematical SL.
7. Live trade monitor (HOLD/WATCH/EXIT/WIDEN/TRAIL).
8. Reports (daily/weekly/monthly).
9. Optional circuit breaker.
10. lightweight-charts + FastAPI dashboard (replay mode first, then live).

---

## 6. CONVERSATION SUMMARY (so a fresh session understands the journey)
- Started as: AI-powered intraday options system for NSE, 9:15–11 AM, learn-from-mistakes
  loop, backtest→paper→live.
- Established no paid AI APIs (local Ollama + XGBoost), Zerodha Kite as broker, local
  machine build, GitHub as memory (user uploads manually, no git CLI).
- Built a first-pass codebase (Session 3) — but on delta-proxy premium approximation.
- User rejected ALL approximation. Investigated real-data sources:
  - Discovered Kite can't give historical intraday/expired options.
  - Discovered NSE OI only refreshes every 3 min (so sub-3-min OI is meaningless).
  - Evaluated paid vendors (TrueData, GDFL, StockMojo) — deep 1-min options scarce/paid.
  - Found ICICI Breeze: ~3 yrs free real 1-min options incl. expired contracts → chosen
    for HISTORICAL + EOD archive.
- Refined scope: options-only on NIFTY/BANKNIFTY/RELIANCE/INFOSYS; buy-only; theta-aware.
- Refined model: two-layer; manual full-dataset retrain (never forget); 10-version
  rollback.
- Refined logic: ~18 strategies; regime-weighted composer that never kills a strategy;
  mathematical SL; multi-state live trade monitor; daily/weekly/monthly reports.
- Refined execution: manual trades only now; automation in Phase 5 with commodities.
- Refined charts: lightweight-charts (TradingView dropped); live + replay modes.
- Open decision: LIVE feed source — Breeze vs Kite WebSocket vs NSE scraper — to be
  tested empirically once the Breeze key exists. Likely outcome: Kite WS for live +
  Breeze for historical/EOD, NSE scraper as fallback.
- Current state: DOCUMENT-ONLY. No further code until key + tests.

---

## 7. OPEN QUESTIONS
- Live-feed source (resolve via the two tests above).
- Exact ATM strike-band width per underlying (tune after seeing real chain liquidity).
- Whether Breeze static-IP is needed for DATA pulls (likely not; confirm at setup).
- Verify Breeze 1-sec reliability (known flaky) — default to 1-min.

## 8. HOW TO RESUME
Paste this whole file into a new Claude session and say: "Here's my project context.
I now have the Breeze API key. Let's run the two live-suitability tests, then proceed
with the build order." Code (when it exists) lives in GitHub; this file is the memory.
