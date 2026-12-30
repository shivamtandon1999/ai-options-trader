# Roadmap

Where this project could go, and in particular how AI can make it genuinely useful to other people who follow trading groups, not just to its author.

Everything below the "Shipped" section is **an idea or a design, not a promise**. There are no dates. Items are written so that someone could pick one up, argue with it, or improve it. If something here interests you, open an issue and let's talk before you build it.

## Principles for every AI feature

1. **Local first.** Models run on the user's own machine (Ollama today). Any hosted-model option must be opt-in, off by default, and clearly labelled. Group content is never uploaded by default.
2. **Humans decide.** AI extracts, summarises and flags. It never places orders and never tells anyone to trade.
3. **Show the working.** Every AI output sits next to the raw input it came from, with uncertainty visible. When the model doesn't know, the field stays empty rather than being guessed.
4. **Measure before shipping.** A prompt or model change has to beat the previous one on a labelled test set. No accuracy claim without a number behind it.
5. **Respect the people in the groups.** Datasets contributed by the community must be anonymized, and flags about a group's behaviour are for a human to review, never an automatic verdict.

## Shipped

All of this is in the repository today. The backend and data logic are covered by the offline test suite; the interface itself is currently checked by hand.

- [x] Live capture from Telegram groups (read-only), routed by group type: Signal, Analysis, Both, Alert
- [x] Local-LLM extraction of instrument, strike, CE/PE, entry, trigger, stop-loss, multiple targets
- [x] Same-day "what changed" summaries for analysis groups
- [x] Edit tracking with field-level highlighting and a diff log
- [x] Notify-only Alert groups for image-heavy chats (caption plus message type; albums folded)
- [x] Ten built-in notification sounds, chosen per group (four of them loud)
- [x] In-app Telegram login and a multi-select group picker with per-group alert type and sound
- [x] Daily JSONL logs of every message and raw model output
- [x] "Clear all data" that keeps groups, with optional backup
- [x] Offline test suite with CI on Python 3.11 and 3.12

## Phase 1: finish the foundation

These are already designed in [docs/DESIGN_LOG.md](docs/DESIGN_LOG.md) or are small, well-understood gaps.

- [ ] **Excel report with live formulas, and upload-back.** Export signals to a spreadsheet (lot, exit, net, running PnL as real formulas), fill it in, upload it, and have the results matched back to the database by trade ID. This is what turns captured signals into a track record.
- [ ] **Historical backtest.** Replay a group's past messages through the parser into a separate database, so a group can be assessed before you follow it in real time.
- [ ] **Browser-level frontend tests in the repo** (jsdom or Playwright). Today the interface itself is only checked by hand; the Python suite covers the API behind it. *Good first issue*
- [ ] **Configurable timezone and market.** "Today" is hard-wired to IST at the moment. *Good first issue.*
- [ ] **Operating-system and phone notifications**, for when the window isn't in front of you.
- [ ] **A packaged Windows build** so non-developers can install it without a Python setup.

## Phase 2: AI that helps you read signals faster

| Idea | What it would do | Approach | Difficulty |
|---|---|---|---|
| **Grounding check** | Flag any extracted number that doesn't appear in the original message, which catches a whole class of model slips cheaply. | Plain string and number matching; no model needed. A first version could run on the existing JSONL logs. | Easy. *Good first issue* |
| **Chart and screenshot reading** | Today an image from an Alert group is just a "Photo" card. Read the text and price levels in it ("support 24400, resistance 24650") and show them on the card. | A local vision-language model through Ollama (for example Qwen2.5-VL or Llama 3.2 Vision, to be benchmarked) returning strict JSON; low-confidence results say so and point back to the original in Telegram. | Hard |
| **Voice-note transcription** | Turn voice notes into text and feed them to the existing parser. | Local speech-to-text (faster-whisper or whisper.cpp), language detected and shown. | Medium |
| **Hinglish and Hindi robustness** | Handle mixed-language and transliterated messages as well as clean English. | Build a small labelled evaluation set first, then compare prompts and models against it. | Medium |
| **Cross-group consensus** | Surface "three of your groups called the same strike in the last ten minutes" and, as importantly, "these two disagree". | Mostly data logic on the existing tables; the model is only needed for fuzzy matching of instrument names. | Medium |
| **Structured analysis bias** | Turn each analysis message into bias (bullish, bearish, range), key levels, and a timeline per group, instead of only a text summary. | Extend the analysis prompt's JSON schema; plot the timeline in the UI. | Medium |

## Phase 3: AI for accountability (the community angle)

Following paid or private signal groups is hard to do well, and the people with the least information are usually the newest members. These features aim to make a group's behaviour **visible and checkable**, using only data the user has already received.

- [ ] **Group scorecards.** Hit rate, average risk-to-reward and drawdown per group, from the user's own recorded outcomes (needs the Phase 1 Excel upload, or outcome tracking below). Optional export of anonymised, aggregate statistics.
- [ ] **Edit-integrity report.** How often a call is edited after it was posted, and which fields moved (was the stop-loss widened? was a target changed?). The raw material is already captured today in the modification history. Capturing *deleted* messages as well would complete the picture.
- [ ] **Red-flag review queue.** Surface language and patterns worth a second look: promises of guaranteed or "sure-shot" returns, stop-loss and target levels that make no sense for the stated direction, claims of past wins with no matching calls. Rule-based checks first, a model second. Each flag says *why*, and nothing is ever auto-labelled "scam"; a person decides.
- [ ] **Optional outcome tracking.** Detect stop-loss and target hits automatically from a market-data source the user chooses to plug in. Kept optional because quality market data is usually licensed; manual entry stays the default.

## Phase 4: assistants over your own data

- [ ] **Ask your data.** Questions in plain English ("which group had the best hit rate on expiry days last month?") answered by a local model that writes **read-only SQL** against the user's own database. The SQL and the result table are always shown. Guardrails: read-only connection, allow-listed tables, row limits.
- [ ] **Daily and weekly digest.** An end-of-day summary across all groups: what was called, what changed, what was edited, which levels were reached. Local, exported as markdown or Excel.
- [ ] **Explain this call.** A pop-over that restates a call in plain words and points out what is missing (for example, no stop-loss), with the risk arithmetic spelled out. Educational, not advice.
- [ ] **Parser self-review.** A nightly pass over the day's log that queues likely mis-parses for a one-click human check, steadily building a labelled dataset from real use.

## Phase 5: an open ecosystem

- [ ] **A community benchmark.** An anonymized, contributed set of message styles with a scoring script, so local models and prompt versions can be compared fairly (for example Qwen3 against Llama 3.1 against newer small models) and the results published.
- [ ] **A model-agnostic backend.** One small interface in front of the model: Ollama by default, a llama.cpp server as an alternative, hosted APIs only as an explicit opt-in.
- [ ] **Other markets and instruments.** Equities, futures, crypto and forex as "prompt packs" with their own conventions, plus a translatable interface.
- [ ] **Other sources.** Adapters for other places signals arrive, strictly through officially supported routes and respecting each service's terms.
- [ ] **Plugin hooks.** Let others add their own post-processors and notifiers without touching the core.

## Non-goals

Stating these plainly so nobody builds them by accident:

- **Automatic order placement or any broker integration.** The project is deliberately a reading and record-keeping tool.
- **Selling, publishing or re-broadcasting signals.**
- **Reading groups the user isn't a member of**, or anything resembling scraping.
- **Sending group content to a cloud service by default.**
- **Telling anyone what to trade.** Flags and summaries inform; they don't advise.

## How you can help

| If you are good at... | You could... |
|---|---|
| Python | Take a *good first issue* above, or add tests for an edge case you find |
| Prompt and LLM work | Build the evaluation set; compare models; improve a prompt with a measured result |
| Frontend | Browser-level tests, accessibility, keyboard navigation, a light theme |
| Trading and markets | Describe how other markets word their calls, so the parser can be taught them (with synthetic examples) |
| Writing | Improve the docs, or translate the setup guide |
| Testing on other systems | Try macOS or Linux and report what breaks |

Read [CONTRIBUTING.md](CONTRIBUTING.md) first; the one rule that matters most is to **never share real group content or identifiers**, only synthetic examples.
