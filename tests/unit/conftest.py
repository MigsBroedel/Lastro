"""A small CVM database, built by the real loader from real rows."""

import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import duckdb
import pytest

from lastro.ingestion.cvm_download import Dataset, SourceFile
from lastro.ingestion.cvm_load import build_database
from lastro.storage.cvm import connect

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cvm"

# archive -> {file inside it: fixture}
ARCHIVES: dict[tuple[Dataset, int], dict[str, str]] = {
    ("DFP", 2023): {
        "dfp_cia_aberta_2023.csv": "dfp_index_2023.csv",
        "dfp_cia_aberta_DRE_con_2023.csv": "dfp_DRE_con_2023_conflict.csv",
    },
    ("DFP", 2024): {
        "dfp_cia_aberta_2024.csv": "dfp_index_2024.csv",
        "dfp_cia_aberta_DRE_con_2024.csv": "dfp_DRE_con_2024.csv",
        "dfp_cia_aberta_BPA_con_2024.csv": "dfp_BPA_con_2024.csv",
        "dfp_cia_aberta_BPA_ind_2024.csv": "dfp_BPA_ind_2024.csv",
    },
    ("ITR", 2024): {
        "itr_cia_aberta_2024.csv": "itr_index_2024.csv",
        "itr_cia_aberta_DRE_con_2024.csv": "itr_DRE_con_2024.csv",
        "itr_cia_aberta_DFC_MI_con_2024.csv": "itr_DFC_MI_con_2024.csv",
    },
    ("FCA", 2024): {"fca_cia_aberta_valor_mobiliario_2024.csv": "fca_valor_mobiliario_2024.csv"},
}
# Folders named after an archive (dfp_2025) hold its files under their original names.
for folder in sorted(FIXTURES.glob("*_[0-9][0-9][0-9][0-9]")):
    kind, year = folder.name.split("_")
    ARCHIVES[cast(Dataset, kind.upper()), int(year)] = {
        path.name: f"{folder.name}/{path.name}" for path in folder.glob("*.csv")
    }


@pytest.fixture(scope="session")
def database(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("cvm")
    files = [SourceFile("CAD", None, "https://example.test/cad.csv", FIXTURES / "cad_cia_aberta.csv")]
    for (dataset, year), members in ARCHIVES.items():
        archive = directory / f"{dataset}_{year}.zip"
        with zipfile.ZipFile(archive, "w") as contents:
            for name, fixture in members.items():
                contents.write(FIXTURES / fixture, name)
        files.append(SourceFile(dataset, year, f"https://example.test/{archive.name}", archive))
    path = directory / "lastro.duckdb"
    build_database(path, files)
    return path


@pytest.fixture
def connection(database: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    with connect(database) as opened:
        yield opened
