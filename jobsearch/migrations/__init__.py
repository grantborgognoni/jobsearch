"""Versioned SQL migrations, applied in order by `jobsearch.db.migrate`.

Each file is named `NNNN_description.sql`. The number becomes the database's
`PRAGMA user_version` once the file has run. Never edit a migration that has
shipped; add a new one.
"""
