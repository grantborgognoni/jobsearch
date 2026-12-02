-- Initial tracker schema.
--
-- Fixed lists of values (boards, statuses, fits) are
-- checked in Python, in jobsearch/model.py, so adding one doesn't need a table
-- rebuild. Constraints here guard structure: links, uniqueness and which
-- columns must be filled together.
--
-- `*_at` columns are UTC timestamps written by the CLI. `*_on` columns are local
-- calendar dates (YYYY-MM-DD), the day the user says something happened. They
-- drive business-day math and can differ from when a row was recorded.

CREATE TABLE companies (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    -- The name lowercased, without punctuation or suffixes like "Inc". Used to dedupe.
    key            TEXT NOT NULL UNIQUE,
    board          TEXT,
    board_token    TEXT,
    created_at     TEXT NOT NULL,
    UNIQUE (board, board_token)
);

-- A job at a company. One role can be seen through several postings.
CREATE TABLE roles (
    id           INTEGER PRIMARY KEY,
    company_id   INTEGER NOT NULL REFERENCES companies (id),
    title        TEXT NOT NULL,
    -- The title normalized for matching. Python decides whether two postings
    -- with the same company and title key are the same role.
    title_key    TEXT NOT NULL,
    location     TEXT,
    workplace    TEXT,
    pay_min      INTEGER,
    pay_max      INTEGER,
    pay_currency TEXT,
    pay_period   TEXT,
    created_at   TEXT NOT NULL,
    CHECK (pay_min IS NULL OR pay_max IS NULL OR pay_min <= pay_max)
);
CREATE INDEX roles_company_title ON roles (company_id, title_key);

-- Where a role was seen: a job board, a LinkedIn link, an import or by hand.
CREATE TABLE postings (
    id            INTEGER PRIMARY KEY,
    role_id       INTEGER NOT NULL REFERENCES roles (id),
    source        TEXT NOT NULL,
    -- Unique within its source. Adapters prefix it when IDs are only unique per board.
    external_id   TEXT NOT NULL,
    url           TEXT NOT NULL,
    -- The URL normalized for matching: no query string, fragment or trailing slash.
    url_key       TEXT NOT NULL,
    posted_on     TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    -- Set when the posting disappears from its source.
    closed_at     TEXT,
    UNIQUE (source, external_id)
);
CREATE INDEX postings_role ON postings (role_id);
CREATE INDEX postings_url_key ON postings (url_key);

-- One application per role. `status` is kept in step with the latest status
-- event by the trigger below. The CLI never sets it directly after creation.
CREATE TABLE applications (
    id         INTEGER PRIMARY KEY,
    role_id    INTEGER NOT NULL UNIQUE REFERENCES roles (id),
    status     TEXT NOT NULL,
    fit        TEXT,
    fit_reason TEXT,
    -- Folder for this application's files, relative to the workspace.
    folder     TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX applications_status ON applications (status);

-- The history. A status event (to_status set) moves an application between
-- stages. A note (to_status empty) records something that happened along the
-- way and never changes a status. Events are append-only: a mistake is
-- corrected by a new event.
CREATE TABLE events (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES applications (id),
    from_status    TEXT,
    to_status      TEXT,
    note           TEXT,
    occurred_on    TEXT NOT NULL
                   CHECK (occurred_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    recorded_at    TEXT NOT NULL,
    CHECK (to_status IS NOT NULL OR note IS NOT NULL),
    CHECK (from_status IS NULL OR to_status IS NOT NULL)
);
CREATE INDEX events_application ON events (application_id);

CREATE TRIGGER events_set_status AFTER INSERT ON events
WHEN NEW.to_status IS NOT NULL
BEGIN
    UPDATE applications
    SET status = NEW.to_status, updated_at = NEW.recorded_at
    WHERE id = NEW.application_id;
END;

CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only; record a new event instead');
END;

CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only; record a new event instead');
END;
