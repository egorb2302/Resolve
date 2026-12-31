from alembic import context

from resolve.db import engine_for, metadata

engine = engine_for()
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
