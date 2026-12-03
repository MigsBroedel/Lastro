"""Where Lastro keeps downloaded files and its database."""

import os
from pathlib import Path


def data_dir() -> Path:
    default = Path.home() / ".local" / "share" / "lastro"
    return Path(os.environ.get("LASTRO_DATA_DIR", default))


def database_path() -> Path:
    return data_dir() / "lastro.duckdb"
