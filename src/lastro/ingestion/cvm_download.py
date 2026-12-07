"""Downloads CVM open-data files, skipping those that have not changed."""

import logging
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from typing import Literal

import httpx2

BASE_URL = "https://dados.cvm.gov.br/dados/CIA_ABERTA"
FIRST_YEARS: dict["Dataset", int] = {"DFP": 2010, "ITR": 2011, "FCA": 2010, "IPE": 2010, "FRE": 2010}

Dataset = Literal["DFP", "ITR", "FCA", "IPE", "FRE", "CAD"]
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SourceFile:
    dataset: Dataset
    year: int | None
    url: str
    path: Path

    @property
    def updated_at(self) -> datetime:
        """When CVM last changed the file. Kept as the local file's modification time."""
        return datetime.fromtimestamp(self.path.stat().st_mtime, UTC)


def list_files(directory: Path, today: date) -> list[SourceFile]:
    files = [SourceFile("CAD", None, f"{BASE_URL}/CAD/DADOS/cad_cia_aberta.csv", directory / "cad_cia_aberta.csv")]
    for dataset, first_year in FIRST_YEARS.items():
        for year in range(first_year, today.year + 1):
            name = f"{dataset.lower()}_cia_aberta_{year}.zip"
            files.append(SourceFile(dataset, year, f"{BASE_URL}/DOC/{dataset}/DADOS/{name}", directory / name))
    return files


def download(client: httpx2.Client, directory: Path, today: date) -> list[SourceFile]:
    """Bring the local copies up to date and return the files available."""
    directory.mkdir(parents=True, exist_ok=True)
    available = []
    for file in list_files(directory, today):
        # CVM publishes a year's first file some time after the year starts.
        if _update(client, file, may_be_missing=file.year == today.year):
            available.append(file)
    return available


def _update(client: httpx2.Client, file: SourceFile, *, may_be_missing: bool) -> bool:
    headers = {}
    if file.path.exists():
        headers["If-Modified-Since"] = format_datetime(file.updated_at, usegmt=True)
    with client.stream("GET", file.url, headers=headers) as response:
        if response.status_code == 304:
            return True
        if response.status_code == 404 and may_be_missing:
            return False
        response.raise_for_status()
        partial = file.path.with_suffix(".part")
        with partial.open("wb") as output:
            for block in response.iter_bytes():
                output.write(block)
        modified = parsedate_to_datetime(response.headers["last-modified"]).timestamp()
    os.utime(partial, (modified, modified))
    partial.replace(file.path)  # only a complete download takes the final name
    logger.info("downloaded %s", file.path.name)
    return True
