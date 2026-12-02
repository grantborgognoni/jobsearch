-- Fields the user tracks beyond the built-in ones, such as a referrer, a
-- contact or a priority. One value per application and key; clearing a field
-- deletes its row. Changes are also written to the history as notes, so this
-- table holds only the current value.
CREATE TABLE application_fields (
    application_id INTEGER NOT NULL REFERENCES applications (id),
    key            TEXT NOT NULL,
    value          TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    PRIMARY KEY (application_id, key)
);
