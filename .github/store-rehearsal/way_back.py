"""The way back inside the store, with the NEW build: takes Alembic's own steps back, one target after the other. The program's own command line has none."""

import logging
import sys

from alembic import command

from app.core.config.settings import get_settings
from app.db.migrate import _build_alembic_config, _required_sqlalchemy_url
from app.db.migration_lock import migration_lock

logging.basicConfig(level=logging.INFO, format="%(message)s")
config = _build_alembic_config(get_settings().database_url)
with migration_lock(_required_sqlalchemy_url(config), timeout_seconds=60):
    for target in sys.argv[1:]:
        command.downgrade(config, target)
        print("went back to", target, flush=True)
