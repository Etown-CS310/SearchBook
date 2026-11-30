-- =====================================================================
-- SearchBook database schema
--
-- The live database is Cloud Firestore, which has no SQL schema. This
-- file documents its three collections as equivalent SQL tables, so the
-- structure can be read (or recreated in SQLite) in one place:
--
--   sqlite3 searchbook.db < data_src/db_setup/setup.sql
--
-- Collections in use: users, usernames, leaderboard.
-- Field names match Firestore exactly (camelCase). Each Firestore
-- document ID is shown as the table's PRIMARY KEY.
--
-- Write access is enforced by firestore.rules, not by this file.
-- =====================================================================

PRAGMA foreign_keys = ON;


-- ---------------------------------------------------------------------
-- users/{uid}: private profile, readable only by its owner.
--
-- * Doc ID = Firebase Auth uid.
-- * Created once at sign-up (js/signup.js) in the same transaction as
--   the usernames doc. Counters start at 0 and createdAt is the server
--   timestamp.
-- * pingsSent and totalDistanceKm are running totals updated by Flask
--   (Admin SDK) on each lookup. Clients can't update them.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    uid             TEXT    PRIMARY KEY,                     -- doc ID (Firebase Auth uid)
    username        TEXT    NOT NULL,                        -- as typed, 3-20 chars [A-Za-z0-9_]
    usernameLower   TEXT    NOT NULL UNIQUE,                 -- = usernames doc ID
    email           TEXT    NOT NULL,                        -- must match the auth token's email
    pingsSent       INTEGER NOT NULL DEFAULT 0 CHECK (pingsSent >= 0),
    totalDistanceKm REAL    NOT NULL DEFAULT 0 CHECK (totalDistanceKm >= 0),
    createdAt       TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP  -- Firestore timestamp
);

-- ---------------------------------------------------------------------
-- usernames/{usernameLower}: { uid }. Public read.
--
-- * Doc ID = lowercase username. A doc ID can exist only once, which is
--   what makes usernames unique (case-insensitively).
-- * Sign-up reads this to check availability. Never updated or deleted,
--   so a name can't be stolen or freed.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS usernames (
    usernameLower TEXT PRIMARY KEY,                          -- doc ID
    uid           TEXT NOT NULL UNIQUE REFERENCES users (uid)
);

-- ---------------------------------------------------------------------
-- leaderboard/{uid}: public copy of a user's stats. Public read.
--
-- * Exists because users/{uid} is private (it holds the email).
-- * Written only by Flask (Admin SDK) alongside the users totals, so the
--   numbers can't be faked from a browser.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS leaderboard (
    uid             TEXT    PRIMARY KEY REFERENCES users (uid),  -- doc ID
    username        TEXT    NOT NULL,
    pingsSent       INTEGER NOT NULL DEFAULT 0 CHECK (pingsSent >= 0),
    totalDistanceKm REAL    NOT NULL DEFAULT 0 CHECK (totalDistanceKm >= 0)
);

-- Leaderboard sort orders (ORDER BY ... DESC LIMIT n).
CREATE INDEX IF NOT EXISTS idx_leaderboard_pings ON leaderboard (pingsSent DESC);
CREATE INDEX IF NOT EXISTS idx_leaderboard_dist  ON leaderboard (totalDistanceKm DESC);
