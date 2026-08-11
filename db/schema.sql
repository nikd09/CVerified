-- Job Hunting DE 2026+ — tracker schema (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS company (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    sector          TEXT,
    location        TEXT,
    website         TEXT,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS application (
    id              INTEGER PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES company(id),
    job_title       TEXT NOT NULL,
    job_title_de    TEXT,                    -- original German title if posting was German
    location        TEXT,
    jd_language     TEXT CHECK (jd_language IN ('de','en','mixed')),
    source          TEXT,                    -- LinkedIn | StepStone | Indeed | Company Portal | Referral | XING | Recruiter | Arbeitsagentur
    job_url         TEXT,
    external_ref    TEXT,                    -- e.g. Arbeitsagentur refnr, for dedupe
    date_added      TEXT NOT NULL,           -- ISO 8601
    date_applied    TEXT,
    stage           TEXT NOT NULL DEFAULT 'wishlist'
                    CHECK (stage IN ('wishlist','applied','phone_screen','technical_test',
                                     'interview_1','interview_2','offer','rejected',
                                     'withdrawn','waiting')),
    cv_variant      TEXT,                    -- simulation | materials | design | general
    cv_sent         INTEGER NOT NULL DEFAULT 0,
    cover_letter_sent INTEGER NOT NULL DEFAULT 0,
    salary_raw      TEXT,
    salary_min      INTEGER,
    salary_max      INTEGER,
    salary_currency TEXT DEFAULT 'EUR',
    response_received INTEGER NOT NULL DEFAULT 0,
    notes           TEXT,
    UNIQUE (company_id, job_title, date_added)
);

CREATE INDEX IF NOT EXISTS idx_application_stage ON application(stage);
CREATE INDEX IF NOT EXISTS idx_application_date  ON application(date_added);

-- Raw job description text, stored once per application.
CREATE TABLE IF NOT EXISTS job_description (
    application_id  INTEGER PRIMARY KEY REFERENCES application(id) ON DELETE CASCADE,
    raw_text        TEXT NOT NULL,
    captured_at     TEXT NOT NULL
);

-- Parsed requirements, must-have vs nice-to-have (output of jd-intake).
CREATE TABLE IF NOT EXISTS requirement (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    text            TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('must','nice')),
    category        TEXT,                    -- tool | method | domain | soft | language | education
    matched         INTEGER,                 -- 1 met, 0 gap, NULL undetermined
    evidence_ref    TEXT                     -- metric id or master.md section backing the match
);

-- Deterministic 4-axis score, one row per scoring run.
CREATE TABLE IF NOT EXISTS score (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    run_at          TEXT NOT NULL,
    phase           TEXT NOT NULL CHECK (phase IN ('before','after')),
    title_match     REAL,
    keyword_match   REAL,
    must_have_cov   REAL,
    nice_have_cov   REAL,
    total           REAL,
    missing_keywords TEXT                    -- JSON array
);

CREATE TABLE IF NOT EXISTS document (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('cv','cover_letter','portfolio','other')),
    language        TEXT CHECK (language IN ('de','en')),
    variant         TEXT,                    -- photo | no_photo, for CVs
    path            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    audit_passed    INTEGER                  -- fact-auditor verdict
);

CREATE TABLE IF NOT EXISTS contact (
    id              INTEGER PRIMARY KEY,
    company_id      INTEGER REFERENCES company(id),
    application_id  INTEGER REFERENCES application(id) ON DELETE SET NULL,
    name            TEXT,
    role            TEXT,
    email           TEXT,
    linkedin        TEXT,
    phone           TEXT,
    notes           TEXT
);

-- Every stage change and interaction, for time-in-stage analytics.
CREATE TABLE IF NOT EXISTS event (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    occurred_at     TEXT NOT NULL,
    kind            TEXT NOT NULL,           -- stage_change | email_sent | interview | note | follow_up
    from_stage      TEXT,
    to_stage        TEXT,
    detail          TEXT
);

CREATE INDEX IF NOT EXISTS idx_event_app ON event(application_id, occurred_at);

CREATE TABLE IF NOT EXISTS interview (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    scheduled_at    TEXT,
    kind            TEXT,                    -- phone | video | onsite | technical | hr
    interviewers    TEXT,
    questions_asked TEXT,                    -- feeds interview-coach on the next round
    outcome         TEXT,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS follow_up (
    id              INTEGER PRIMARY KEY,
    application_id  INTEGER NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    due_on          TEXT NOT NULL,
    reason          TEXT,
    done            INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_followup_due ON follow_up(due_on, done);

-- Saved Arbeitsagentur / board queries for the discovery feed.
CREATE TABLE IF NOT EXISTS saved_query (
    id              INTEGER PRIMARY KEY,
    label           TEXT NOT NULL,
    source          TEXT NOT NULL,
    params          TEXT NOT NULL,           -- JSON
    active          INTEGER NOT NULL DEFAULT 1,
    last_run        TEXT
);

CREATE VIEW IF NOT EXISTS v_pipeline AS
SELECT a.stage, COUNT(*) AS n
FROM application a GROUP BY a.stage;

CREATE VIEW IF NOT EXISTS v_response_rate AS
SELECT
  SUM(CASE WHEN stage != 'wishlist' THEN 1 ELSE 0 END)                     AS applied,
  SUM(response_received)                                                    AS responses,
  ROUND(100.0 * SUM(response_received) /
        NULLIF(SUM(CASE WHEN stage != 'wishlist' THEN 1 ELSE 0 END),0), 1)  AS response_rate_pct
FROM application;
