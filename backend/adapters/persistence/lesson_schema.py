"""Install the optional pgvector leg on a native lexical-only database."""


def optional_schema_missing(error):
    # Missing optional tables, columns, types or operators can occur during a rolling upgrade.
    # Connection loss and transaction contention must propagate to the durable worker retry path.
    return getattr(error.__cause__, "sqlstate", "") in {"42P01", "42703", "42704", "42883"}


def ensure_vectors(cursor):
    cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
    cursor.execute("ALTER TABLE persistence_lessonembeddingjob ADD COLUMN IF NOT EXISTS embedding vector(384)")
