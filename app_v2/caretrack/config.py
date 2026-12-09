"""Load MySQL connection settings from defaults, an ini file and environment variables.

Precedence (later wins): built-in defaults -> ini file -> TEAM9_DB_* environment variables
-> the --database command-line option.
The ini file is TEAM9_DB_CONFIG if set, otherwise app_v2/db.ini. The password is never
included in describe() or repr().
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = APP_DIR / "db.ini"

ENV_VARS = {
    "host": "TEAM9_DB_HOST",
    "port": "TEAM9_DB_PORT",
    "user": "TEAM9_DB_USER",
    "password": "TEAM9_DB_PASSWORD",
    "database": "TEAM9_DB_NAME",
}


class ConfigError(Exception):
    """Settings are missing or invalid. The title and hints are safe to show to the user."""

    def __init__(self, title: str, hints: tuple = ()):
        super().__init__(" ".join([title, *hints]))
        self.title = title
        self.hints = list(hints)


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    database: str
    sources: tuple = ()
    config_path: str = ""
    config_loaded: bool = False

    def describe(self) -> str:
        pw = "set" if self.password else "not set"
        return f"{self.user}@{self.host}:{self.port} / {self.database} (password: {pw})"

    def public(self) -> dict:
        """Settings safe to send to the browser: the password itself is never included."""
        return {"host": self.host, "port": self.port, "user": self.user, "database": self.database,
                "password_set": bool(self.password), "sources": list(self.sources)}


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def config_path() -> Path:
    override = os.environ.get("TEAM9_DB_CONFIG", "").strip()
    return Path(override).expanduser() if override else DEFAULT_CONFIG_PATH


def _read_ini(path: Path) -> dict:
    parser = configparser.ConfigParser(interpolation=None, allow_no_value=True)
    try:

        with open(path, encoding="utf-8-sig") as handle:
            parser.read_file(handle)
    except (configparser.Error, UnicodeDecodeError, OSError) as exc:
        raise ConfigError(f"Could not read the config file {path}: {exc.__class__.__name__}. "
                          "Check its format against app_v2/db.example.ini.") from exc
    values = {}
    for section, keys in (("client", ("host", "port", "user", "password")),
                          ("team9_app", ("host", "port", "user", "password", "database"))):
        if parser.has_section(section):
            for key in keys:
                if parser.has_option(section, key):
                    values[key] = _strip_quotes(parser.get(section, key) or "")
    return values


def load_settings(database_override: str | None = None) -> DbSettings:
    """Build settings, re-reading the ini file and environment each call."""
    values = {"host": "127.0.0.1", "port": "3306", "user": "root", "password": "", "database": ""}
    sources = ["built-in defaults"]
    path = config_path()
    config_loaded = False
    if os.environ.get("TEAM9_DB_CONFIG", "").strip() and not path.is_file():
        raise ConfigError(f"TEAM9_DB_CONFIG points to {path}, which is not an existing file. "
                          "Fix the path or unset TEAM9_DB_CONFIG.")
    if path.is_file():
        values.update(_read_ini(path))
        config_loaded = True
        sources.append(f"config file {path}")
    env_used = []
    for key, name in ENV_VARS.items():
        if name in os.environ:
            values[key] = os.environ[name]
            env_used.append(name)
    if env_used:
        sources.append("environment: " + ", ".join(env_used))
    if database_override:
        values["database"] = database_override
        sources.append("command-line --database")

    try:
        port = int(str(values["port"]).strip())
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ConfigError(f"Invalid MySQL port {values['port']!r}. Set a number such as 3306 in "
                          f"{path} (key 'port' under [client]) or in TEAM9_DB_PORT.") from None
    database = str(values["database"]).strip()
    if not database:
        raise ConfigError(
            "No database name is configured.",
            ("Copy app_v2/db.example.ini to app_v2/db.ini and set 'database' under [team9_app] "
             "(or set the TEAM9_DB_NAME environment variable, or start with --database NAME).",
             "If you do not have the project database yet, follow app_v2/README.md to restore the "
             "snapshot into a new database."))
    return DbSettings(host=str(values["host"]).strip() or "127.0.0.1", port=port,
                      user=str(values["user"]).strip(), password=str(values["password"]),
                      database=database, sources=tuple(sources), config_path=str(path),
                      config_loaded=config_loaded)
