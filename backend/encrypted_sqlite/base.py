"""SQLCipher connections using Django's SQLite SQL dialect and field conversions."""

import datetime
import decimal
from collections.abc import Iterable, Mapping
from itertools import tee
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db.backends.sqlite3 import base as sqlite
from django.db.backends.sqlite3._functions import register
from django.utils.asyncio import async_unsafe

from backend.dbvault import unlock

try:
    from sqlcipher3 import dbapi2 as driver
except ImportError:
    raise ImproperlyConfigured("Encrypted storage requires the sqlcipher3 package.") from None


# The SQLCipher driver keeps its own adapter registry, separate from sqlite3.
driver.register_adapter(decimal.Decimal, str)
driver.register_adapter(datetime.date, sqlite.adapt_date)
driver.register_adapter(datetime.datetime, sqlite.adapt_datetime)
for name in ("bool", "date", "time", "datetime", "timestamp"):
    driver.register_converter(name, sqlite.Database.converters[name.upper()])


class EncryptedCursor(driver.Cursor):
    """Django's placeholder translation with the native SQLCipher cursor type."""

    def execute(self, query: str, params: Any = None) -> Any:
        """Run one statement after translating Django's placeholders."""
        if params is None:
            return super().execute(query)
        names = list(params) if isinstance(params, Mapping) else None
        sql = sqlite.SQLiteCursorWrapper.convert_query(self, query, param_names=names)
        return super().execute(sql, params)

    def executemany(self, query: str, param_list: Iterable[Any]) -> Any:
        """Run a statement for each parameter set after translating placeholders."""
        peek, param_list = tee(iter(param_list))
        first = next(peek, None)
        names = list(first) if isinstance(first, Mapping) else None
        sql = sqlite.SQLiteCursorWrapper.convert_query(self, query, param_names=names)
        return super().executemany(sql, param_list)


class DatabaseWrapper(sqlite.DatabaseWrapper):
    """Open SQLCipher connections that are unlocked with the project key."""

    # Django's DatabaseErrorWrapper maps exceptions using this exact DB-API module.
    Database = driver

    @async_unsafe
    def get_new_connection(self, conn_params: dict[str, Any]) -> Any:
        """Open, unlock and initialise one encrypted connection."""
        from backend.keyring_local import database_key

        key = database_key()
        params = dict(conn_params)
        params["database"] = str(params["database"])
        params["detect_types"] = driver.PARSE_DECLTYPES | driver.PARSE_COLNAMES
        connection = driver.connect(**params)
        try:
            # Key the raw connection before its first read, outside any Django SQL logger.
            unlock(connection, key)
            register(connection)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA legacy_alter_table = OFF")
            for statement in self.init_commands:
                if statement.strip():
                    connection.execute(statement)
            return connection
        except BaseException:
            connection.close()
            raise

    def create_cursor(self, name: str | None = None) -> EncryptedCursor:
        """Return a cursor that translates Django's placeholders."""
        return self.connection.cursor(factory=EncryptedCursor)
