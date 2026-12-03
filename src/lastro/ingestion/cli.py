"""Command that brings the local database up to date with CVM."""

import logging
from datetime import date

import httpx2

from lastro.ingestion.cvm_download import download
from lastro.ingestion.cvm_load import build_database
from lastro.storage.paths import data_dir, database_path

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    with httpx2.Client(timeout=60) as client:
        files = download(client, data_dir() / "cvm", date.today())
    build_database(database_path(), files)
    logger.info("ready: %s", database_path())
