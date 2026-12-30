-- =========================================================
-- Telegram Trade Signal Dashboard -- SQLite schema
-- =========================================================
-- Two group types, configured in groups_config:
--   SIGNAL   -> shown as a column in the trading panel (signal_trades)
--   ANALYSIS -> shown as a feed at the bottom (analysis_entries),
--               may ALSO contain an embedded trade call (highlighted
--               inline, never promoted to signal_trades)
--   BOTH     -> runs SIGNAL parser, then ANALYSIS parser if that says noise
--   ALERT    -> notify-only: NO LLM involved. Every message (text, photo,
--               video, ...) becomes a row in alert_messages and triggers
--               the alarm in the UI. Text/caption only -- media is never
--               downloaded.
-- =========================================================

CREATE TABLE groups_config (
    group_id    INTEGER PRIMARY KEY,   -- Telegram chat id
    group_name  TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('SIGNAL', 'ANALYSIS', 'BOTH', 'ALERT')),
    enabled     INTEGER NOT NULL DEFAULT 1,   -- 0/1
    added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    -- Which notification sound this group plays in the UI. An id from the
    -- sound bank in frontend/index.html (classic, siren, air_horn, ...) or
    -- 'none' for silent. Deliberately NOT a CHECK constraint, so adding a
    -- sound later never needs a table rebuild; backend_api.py validates it.
    sound       TEXT NOT NULL DEFAULT 'classic'
);

-- Every incoming message (new or edited), regardless of group type.
-- This is the raw audit log everything else is derived from.
CREATE TABLE messages (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_msg_id   INTEGER NOT NULL,
    group_id          INTEGER NOT NULL REFERENCES groups_config(group_id),
    group_name        TEXT NOT NULL,
    group_role        TEXT NOT NULL CHECK (group_role IN ('SIGNAL', 'ANALYSIS')),
    received_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    raw_text          TEXT NOT NULL,
    is_edit           INTEGER NOT NULL DEFAULT 0,
    edit_of_msg_id    INTEGER REFERENCES messages(id),
    llm_output_json   TEXT,             -- raw LLM classification output, for audit/debugging
    classification    TEXT,             -- 'TRADE' | 'NOISE' | 'ANALYSIS' | 'ANALYSIS_WITH_TRADE'
    processed_at      TIMESTAMP
);

CREATE INDEX idx_messages_group ON messages(group_id, received_at);
CREATE INDEX idx_messages_telegram_id ON messages(telegram_msg_id, group_id);

-- Pure noise never makes it into `messages` at all -- it's logged here
-- instead, keeping the main table free of the (typically large) volume
-- of chit-chat/off-topic messages. Lightweight by design: noise never
-- needs edit-tracking or classification updates the way real trade/
-- analysis messages do.
CREATE TABLE noise_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_msg_id   INTEGER NOT NULL,
    group_id          INTEGER NOT NULL,
    group_name        TEXT NOT NULL,
    group_role        TEXT NOT NULL,
    received_at       TIMESTAMP NOT NULL,
    raw_text          TEXT NOT NULL,
    llm_output_json   TEXT
);

CREATE INDEX idx_noise_log_group ON noise_log(group_id, received_at);

-- One row per trade call from a SIGNAL group. Displayed as a card in
-- that group's column. Missing fields stay NULL; both the live panel
-- and the Excel export render NULL as a plain empty cell -- no "MISS"
-- placeholder text anywhere in the data itself.
CREATE TABLE signal_trades (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    source_msg_id           INTEGER NOT NULL REFERENCES messages(id),
    group_name              TEXT NOT NULL,
    instrument              TEXT,       -- NULL = missing
    strike                  REAL,       -- NULL = missing. The "Option" column in Excel, e.g. 23450
    option_type             TEXT,       -- 'CE' / 'PE' / NULL = missing
    entry                   REAL,       -- NULL = missing
    trigger_note            TEXT,       -- free text: "wait for trigger and sustain above 150", etc. NULL if none mentioned
    sl                      REAL,       -- NULL = missing
    target                  TEXT,       -- NULL = missing. Comma-separated if multiple partial-booking levels were given (e.g. "155,160,175")
    posted_at               TIMESTAMP NOT NULL,
    modified_after_post     INTEGER NOT NULL DEFAULT 0,   -- 0/1
    modification_count      INTEGER NOT NULL DEFAULT 0,
    last_modification_note  TEXT,
    modified_fields         TEXT,       -- comma-separated field names ever changed by an edit, e.g. "entry,sl"

    -- Filled in by you in the exported Excel (Lot, Exit, Comments), or
    -- computed there by formula (Net, PnL), then written back here when
    -- you re-upload that file. NULL until that upload happens.
    lot                     INTEGER,
    exit_price               REAL,
    net                     REAL,
    pnl                     REAL,
    comments                TEXT
);

CREATE INDEX idx_signal_trades_group ON signal_trades(group_name, posted_at);

-- One row per ANALYSIS-group message (pure commentary, or commentary
-- that also happens to contain an actionable trade call).
CREATE TABLE analysis_entries (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    source_msg_id          INTEGER NOT NULL REFERENCES messages(id),
    group_name             TEXT NOT NULL,
    posted_at              TIMESTAMP NOT NULL,
    raw_analysis_text      TEXT NOT NULL,

    -- Same-day-only comparison against this group's previous analysis entry.
    previous_entry_id      INTEGER REFERENCES analysis_entries(id),
    is_first_of_day        INTEGER NOT NULL DEFAULT 0,   -- 0/1
    change_summary         TEXT,       -- LLM's "what changed and why" (or "no change, still targeting X")
    changed                INTEGER,    -- 0 = no change, 1 = changed, NULL = n/a (first of day)

    -- Set when this analysis message ALSO contains an embedded, actionable
    -- trade call. Highlighted inline in the analysis feed -- never
    -- duplicated into signal_trades.
    contains_trade_call    INTEGER NOT NULL DEFAULT 0,   -- 0/1
    trade_instrument       TEXT,
    trade_strike            REAL,
    trade_option_type      TEXT,
    trade_entry             REAL,
    trade_sl               REAL,
    trade_target            TEXT,       -- comma-separated if multiple targets given

    modified_after_post    INTEGER NOT NULL DEFAULT 0,
    modification_count     INTEGER NOT NULL DEFAULT 0,
    last_modification_note TEXT
);

CREATE INDEX idx_analysis_entries_group_day ON analysis_entries(group_name, posted_at);

-- Full audit trail of edits, for both signal_trades and analysis_entries.
-- target_table + target_id point at whichever row this edit affected.
CREATE TABLE message_modifications (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id        INTEGER NOT NULL REFERENCES messages(id),
    target_table       TEXT NOT NULL CHECK (target_table IN ('signal_trades', 'analysis_entries')),
    target_id          INTEGER NOT NULL,
    edited_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    raw_edited_text    TEXT NOT NULL,
    old_value_summary  TEXT,
    new_value_summary  TEXT
);

CREATE INDEX idx_modifications_target ON message_modifications(target_table, target_id);

-- Notify-only groups (role = 'ALERT'). No LLM, no classification: every
-- incoming message is recorded here and pushed to the UI as an alert.
-- media_type says what KIND of message it was (so an image with no
-- caption still shows up as "photo", not as a blank row); the media
-- itself is deliberately not downloaded. grouped_id is Telegram's album
-- id -- several images sent together arrive as separate messages sharing
-- one grouped_id, which the UI collapses into a single alert (x N).
CREATE TABLE alert_messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_msg_id  INTEGER NOT NULL,
    group_id         INTEGER NOT NULL,
    group_name       TEXT NOT NULL,
    received_at      TIMESTAMP NOT NULL,
    text_content     TEXT,                 -- message text or media caption; '' if none
    media_type       TEXT NOT NULL DEFAULT 'text',   -- text|photo|video|gif|voice|video_note|audio|sticker|document|poll|contact|location|other
    grouped_id       INTEGER               -- Telegram album id, NULL if not part of an album
);

CREATE UNIQUE INDEX idx_alert_messages_unique ON alert_messages(group_id, telegram_msg_id);
CREATE INDEX idx_alert_messages_group ON alert_messages(group_id, received_at);
