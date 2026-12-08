"""Loads CVM files into DuckDB, cleaning them on the way. Quirks: docs/spikes/cvm.md."""

import logging
import re
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import IO

import duckdb

from lastro.ingestion.cvm_download import SourceFile

logger = logging.getLogger(__name__)

_STATEMENTS = re.compile(r"_(BPA|BPP|DRE|DRA|DFC_MD|DFC_MI|DVA)_(con|ind)_")
# Without a cap DuckDB may take 80% of the machine's RAM, and the load gets killed where less is free.
# Past the cap it spills to disk: measured peak of the whole process 1.2 GB instead of 3.2 GB.
_MEMORY_LIMIT = "1GB"
_READ_CSV = "read_csv(?, delim=';', quote='', escape='', header=true, all_varchar=true, union_by_name=true)"

_TABLES = """
CREATE TABLE source_file (
    dataset VARCHAR, year SMALLINT, url VARCHAR, updated_at TIMESTAMPTZ, ingested_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE filing (
    kind VARCHAR, cd_cvm VARCHAR, cnpj VARCHAR, company_name VARCHAR,
    reference_date DATE, version SMALLINT, received_at DATE, url VARCHAR
);
CREATE TABLE statement_line (
    cd_cvm VARCHAR, basis VARCHAR, kind VARCHAR, reference_date DATE, version SMALLINT,
    period_start DATE, period_end DATE, account_code VARCHAR, account_name VARCHAR, is_fixed BOOLEAN,
    value DECIMAL(38, 10), unit VARCHAR
);
CREATE TABLE statement_conflict (
    cd_cvm VARCHAR, basis VARCHAR, kind VARCHAR, reference_date DATE,
    period_start DATE, period_end DATE, account_code VARCHAR, candidates DECIMAL(38, 10)[]
);
CREATE TABLE blank_statement (
    cd_cvm VARCHAR, basis VARCHAR, kind VARCHAR, reference_date DATE, version SMALLINT,
    period_start DATE, period_end DATE, statement VARCHAR
);
CREATE TABLE scale_conflict (
    cd_cvm VARCHAR, kind VARCHAR, reference_date DATE, version SMALLINT,
    period_end DATE, total_assets DECIMAL(38, 10), other_total_assets DECIMAL(38, 10)
);
CREATE TABLE disclosure (
    cd_cvm VARCHAR, cnpj VARCHAR, company_name VARCHAR, reference_date DATE, category VARCHAR, type VARCHAR,
    species VARCHAR, subject VARCHAR, received_at DATE, protocol VARCHAR, version SMALLINT, url VARCHAR,
    file_year SMALLINT
);
CREATE TABLE ticker (company_id VARCHAR, ticker VARCHAR, first_year SMALLINT, last_year SMALLINT, is_current BOOLEAN);
CREATE TABLE reference_form (
    cd_cvm VARCHAR, cnpj VARCHAR, company_name VARCHAR, reference_date DATE, version SMALLINT, received_at DATE,
    document_id VARCHAR, url VARCHAR, file_year SMALLINT, has_details BOOLEAN DEFAULT false
);
CREATE TABLE fre_capital (
    document_id VARCHAR, version SMALLINT, capital_type VARCHAR, approved_at DATE, amount DECIMAL(20, 2),
    common_shares BIGINT, preferred_shares BIGINT, total_shares BIGINT
);
CREATE TABLE fre_shareholder (
    document_id VARCHAR, version SMALLINT, shareholder_id VARCHAR, parent_id VARCHAR, name VARCHAR,
    person_type VARCHAR, common_shares BIGINT, common_pct DECIMAL(9, 6), preferred_shares BIGINT,
    preferred_pct DECIMAL(9, 6), total_shares BIGINT, total_pct DECIMAL(9, 6), is_controller BOOLEAN,
    in_shareholder_agreement BOOLEAN, individuals_aggregated INTEGER
);
CREATE TABLE fre_auditor (
    document_id VARCHAR, version SMALLINT, name VARCHAR, cnpj VARCHAR, cvm_code VARCHAR, hired_at DATE,
    ended_at DATE, services VARCHAR, fees_as_reported VARCHAR
);
CREATE TABLE fre_remuneration (
    document_id VARCHAR, version SMALLINT, period_start DATE, period_end DATE, is_forecast BOOLEAN, body VARCHAR,
    members DECIMAL(10, 2), paid_members DECIMAL(10, 2), salary DECIMAL(20, 2), benefits DECIMAL(20, 2),
    committees DECIMAL(20, 2), other_fixed DECIMAL(20, 2), bonus DECIMAL(20, 2), profit_sharing DECIMAL(20, 2),
    meetings DECIMAL(20, 2), commissions DECIMAL(20, 2), other_variable DECIMAL(20, 2),
    post_employment DECIMAL(20, 2), termination DECIMAL(20, 2), share_based DECIMAL(20, 2), total DECIMAL(20, 2)
);
CREATE TABLE fre_related_party (
    document_id VARCHAR, version SMALLINT, counterparty VARCHAR, transaction_date DATE, subject VARCHAR,
    amount DECIMAL(20, 2), balance_as_reported VARCHAR, interest_rate_as_reported VARCHAR
);
"""

# One row per account and period, with every distinct value published for it.
# Per-share accounts (3.99) are labelled MIL like the rest of the file, but are already in BRL.
_GROUP_STATEMENTS = f"""
CREATE OR REPLACE TEMP TABLE grouped AS
WITH rows AS (
    SELECT *, (CD_CONTA = '3.99' OR CD_CONTA LIKE '3.99.%') AS per_share FROM {_READ_CSV}
)
SELECT
    CD_CVM AS cd_cvm,
    CASE split_part(GRUPO_DFP, ' - ', 1)
        WHEN 'DF Consolidado' THEN 'consolidated'
        WHEN 'DF Individual' THEN 'individual'
        ELSE error('unexpected GRUPO_DFP: ' || GRUPO_DFP)
    END AS basis,
    DT_REFER::DATE AS reference_date,
    VERSAO::SMALLINT AS version,
    DT_INI_EXERC::DATE AS period_start,
    DT_FIM_EXERC::DATE AS period_end,
    CD_CONTA AS account_code,
    min(DS_CONTA) AS account_name,
    bool_or(ST_CONTA_FIXA = 'S') AS is_fixed,
    CASE WHEN per_share THEN 'BRL_per_share' ELSE 'BRL' END AS unit,
    list(DISTINCT VL_CONTA::DECIMAL(29, 10) * (
        CASE
            WHEN MOEDA <> 'REAL' THEN error('unexpected MOEDA: ' || MOEDA)
            WHEN per_share OR ESCALA_MOEDA = 'UNIDADE' THEN 1
            WHEN ESCALA_MOEDA = 'MIL' THEN 1000
            ELSE error('unexpected ESCALA_MOEDA: ' || ESCALA_MOEDA)
        END
    )::DECIMAL(4, 0)) AS candidates
FROM rows
GROUP BY ALL
"""

# Conflicting values are left out: CVM does not say which one is right. Zero-valued per-share
# headings are left out too, or they would read as "earnings per share = 0".
_INSERT_LINES = """
INSERT INTO statement_line
SELECT cd_cvm, basis, ?, reference_date, version, period_start, period_end,
       account_code, account_name, is_fixed, candidates[1], unit
FROM grouped AS line
WHERE len(candidates) = 1 AND NOT (
    unit = 'BRL_per_share' AND candidates[1] = 0 AND EXISTS (
        SELECT 1 FROM grouped AS child
        WHERE child.unit = 'BRL_per_share'
          AND child.cd_cvm = line.cd_cvm AND child.basis = line.basis
          AND child.reference_date = line.reference_date
          AND child.period_start = line.period_start AND child.period_end = line.period_end
          AND starts_with(child.account_code, line.account_code || '.')
    )
)
ORDER BY cd_cvm, basis, account_code
"""

_INSERT_CONFLICTS = """
INSERT INTO statement_conflict
SELECT cd_cvm, basis, ?, reference_date, period_start, period_end, account_code, candidates
FROM grouped WHERE len(candidates) > 1
"""

# Periodic and occasional disclosures (IPE): material facts, notices, minutes. Only the index: the documents
# themselves stay at CVM and are linked.
_INSERT_DISCLOSURES = f"""
INSERT INTO disclosure
SELECT lpad(Codigo_CVM, 6, '0'), regexp_replace(CNPJ_Companhia, '[^0-9A-Z]', '', 'g'), Nome_Companhia,
       Data_Referencia::DATE, Categoria, nullif(Tipo, ''), nullif(Especie, ''), nullif(Assunto, ''),
       Data_Entrega::DATE, Protocolo_Entrega, Versao::SMALLINT, Link_Download, ?
FROM {_READ_CSV}
"""

_INSERT_FILINGS = f"""
INSERT INTO filing
SELECT ?, CD_CVM, regexp_replace(CNPJ_CIA, '[^0-9A-Z]', '', 'g'), DENOM_CIA,
       DT_REFER::DATE, VERSAO::SMALLINT, DT_RECEB::DATE, LINK_DOC
FROM {_READ_CSV}
"""

# Reference form (FRE): one ZIP per year with 36 CSVs. Each detail CSV holds only the latest version of each
# company's form; the index lists every version. Only the columns selected below are read: CPFs, birth dates,
# nationality, state, legal representatives, managers' names and free-text descriptions of related parties never
# reach the database (LGPD, data minimization). See docs/sources.md.
_FRE_FILES = {
    "index": re.compile(r"^fre_cia_aberta_\d{4}\.csv$"),
    "capital": re.compile(r"^fre_cia_aberta_capital_social_\d{4}\.csv$"),
    "shareholders": re.compile(r"^fre_cia_aberta_posicao_acionaria_\d{4}\.csv$"),
    "auditors": re.compile(r"^fre_cia_aberta_auditor_\d{4}\.csv$"),
    "remuneration": re.compile(r"^fre_cia_aberta_remuneracao_total_orgao_\d{4}\.csv$"),
    "related_parties": re.compile(r"^fre_cia_aberta_transacao_parte_relacionada_\d{4}\.csv$"),
}
_FRE_INSERTS = {
    "index": f"""
INSERT INTO reference_form (cd_cvm, cnpj, company_name, reference_date, version, received_at, document_id, url,
                            file_year)
SELECT lpad(CD_CVM, 6, '0'), regexp_replace(CNPJ_CIA, '[^0-9A-Z]', '', 'g'), DENOM_CIA, DT_REFER::DATE,
       VERSAO::SMALLINT, DT_RECEB::DATE, ID_DOC, LINK_DOC, ?
FROM {_READ_CSV}
""",
    "capital": f"""
INSERT INTO fre_capital
SELECT ID_Documento, Versao::SMALLINT, Tipo_Capital, nullif(Data_Autorizacao_Aprovacao, '')::DATE,
       nullif(Valor_Capital, '')::DECIMAL(20, 2), nullif(Quantidade_Acoes_Ordinarias, '')::BIGINT,
       nullif(Quantidade_Acoes_Preferenciais, '')::BIGINT, nullif(Quantidade_Total_Acoes, '')::BIGINT
FROM {_READ_CSV}
""",
    # Individuals are named only when CVM requires it (Resolução CVM 80, Anexo C, items 6.1 and 6.2): controllers,
    # down to the individuals who control them, and holders of 5% or more of a class. The other individuals
    # under the same owner become one row with their summed holdings.
    "shareholders": f"""
INSERT INTO fre_shareholder
WITH holder AS (
    SELECT ID_Documento AS document_id, Versao::SMALLINT AS version, ID_Acionista AS shareholder_id,
           nullif(ID_Acionista_Relacionado, '') AS parent_id, Acionista AS name,
           nullif(Tipo_Pessoa_Acionista, '') AS person_type,
           Quantidade_Acao_Ordinaria_Circulacao::BIGINT AS common_shares,
           Percentual_Acao_Ordinaria_Circulacao::DECIMAL(9, 6) AS common_pct,
           Quantidade_Acao_Preferencial_Circulacao::BIGINT AS preferred_shares,
           Percentual_Acao_Preferencial_Circulacao::DECIMAL(9, 6) AS preferred_pct,
           Quantidade_Total_Acoes_Circulacao::BIGINT AS total_shares,
           Percentual_Total_Acoes_Circulacao::DECIMAL(9, 6) AS total_pct,
           Acionista_Controlador = 'S' AS is_controller,
           Participante_Acordo_Acionistas = 'S' AS in_shareholder_agreement
    FROM {_READ_CSV}
),
-- Empty fields read as NULL: written so that every row lands on exactly one side. An individual whose
-- controller flag is missing is not taken as a controller.
classified AS (
    SELECT *, person_type IS NOT DISTINCT FROM 'PF' AND is_controller IS DISTINCT FROM true
              AND coalesce(greatest(common_pct, preferred_pct, total_pct), 0) < 5 AS undisclosed
    FROM holder
)
SELECT document_id, version, shareholder_id, parent_id, name, person_type, common_shares, common_pct,
       preferred_shares, preferred_pct, total_shares, total_pct, is_controller, in_shareholder_agreement, NULL
FROM classified WHERE NOT undisclosed
UNION ALL
SELECT document_id, version, NULL, parent_id, NULL, 'PF', sum(common_shares), sum(common_pct),
       sum(preferred_shares), sum(preferred_pct), sum(total_shares), sum(total_pct), false, NULL, count(*)
FROM classified WHERE undisclosed
GROUP BY document_id, version, parent_id
""",
    "auditors": f"""
INSERT INTO fre_auditor
SELECT ID_Documento, Versao::SMALLINT, Auditor, nullif(CNPJ_Auditor, ''), nullif(Codigo_CVM_Auditor, ''),
       nullif(Data_Inicio_Contratacao, '')::DATE, nullif(Data_Fim_Contratacao, '')::DATE,
       nullif(Servico_Contratado, ''), nullif(Remuneracao_Auditor, '')
FROM {_READ_CSV}
""",
    # The form shows the last three fiscal years as recognized in the results, and the current one as planned
    # (Resolução CVM 80, Anexo C, item 8.2). The current one is the year that contains the reference date.
    "remuneration": f"""
INSERT INTO fre_remuneration
SELECT ID_Documento, Versao::SMALLINT, Data_Inicio_Exercicio_Social::DATE, Data_Fim_Exercicio_Social::DATE,
       Data_Referencia::DATE BETWEEN Data_Inicio_Exercicio_Social::DATE AND Data_Fim_Exercicio_Social::DATE,
       Orgao_Administracao, Numero_Membros::DECIMAL(10, 2), Numero_Membros_Remunerados::DECIMAL(10, 2),
       Salario::DECIMAL(20, 2), Beneficios_Diretos_Indiretos::DECIMAL(20, 2), Participacoes_Comites::DECIMAL(20, 2),
       Outros_Valores_Fixos::DECIMAL(20, 2), Bonus::DECIMAL(20, 2), Participacao_Resultados::DECIMAL(20, 2),
       Participacao_Reunioes::DECIMAL(20, 2), Comissoes::DECIMAL(20, 2), Outros_Valores_Variaveis::DECIMAL(20, 2),
       Pos_emprego::DECIMAL(20, 2), Cessacao_Cargo::DECIMAL(20, 2), Baseada_Acoes::DECIMAL(20, 2),
       Total_Remuneracao_Orgao::DECIMAL(20, 2)
FROM {_READ_CSV}
""",
    # Balance and interest rate are free text ("1.234,56", "N/A", "CDI + 1%"), so they are kept as written.
    "related_parties": f"""
INSERT INTO fre_related_party
SELECT ID_Documento, Versao::SMALLINT, Parte_Relacionada, nullif(Data_Transacao, '')::DATE,
       nullif(Objeto_Contrato, ''), nullif(Montante_Envolvido, '')::DECIMAL(20, 2), nullif(Saldo_Existente, ''),
       nullif(Taxa_Juros, '')
FROM {_READ_CSV}
""",
}
_MARK_FRE_DETAILS = """
UPDATE reference_form SET has_details = true
WHERE (document_id, version) IN (
    SELECT document_id, version FROM fre_capital UNION SELECT document_id, version FROM fre_shareholder
    UNION SELECT document_id, version FROM fre_auditor UNION SELECT document_id, version FROM fre_remuneration
    UNION SELECT document_id, version FROM fre_related_party
)
"""

# A company can have had several CVM registrations. The current one gives its name and status.
# Contact-person columns are never read.
_CREATE_COMPANIES = f"""
CREATE TEMP TABLE registration AS
SELECT DISTINCT
    'cnpj:' || left(regexp_replace(CNPJ_CIA, '[^0-9A-Z]', '', 'g'), 8) AS company_id,
    regexp_replace(CNPJ_CIA, '[^0-9A-Z]', '', 'g') AS cnpj,
    lpad(CD_CVM, 6, '0') AS cd_cvm,
    DENOM_SOCIAL AS name, DENOM_COMERC AS trade_name, SETOR_ATIV AS sector,
    SIT = 'ATIVO' AS is_active, DT_REG::DATE AS registered_at
FROM {_READ_CSV};
"""
_CREATE_COMPANY_TABLES = """
CREATE TABLE company AS
SELECT company_id, cnpj, name, trade_name, sector, is_active FROM registration
QUALIFY row_number() OVER (PARTITION BY company_id ORDER BY is_active DESC, registered_at DESC, cd_cvm) = 1;
CREATE TABLE company_code AS SELECT DISTINCT company_id, cd_cvm FROM registration;
"""

# Foreign issuers (JBS N.V., Nu Holdings) file statements but are not in this registry.
_ADD_UNREGISTERED_COMPANIES = """
INSERT INTO company_code
SELECT DISTINCT 'cnpj:' || left(cnpj, 8), cd_cvm FROM filing
WHERE cd_cvm NOT IN (SELECT cd_cvm FROM company_code);
INSERT INTO company
SELECT 'cnpj:' || left(cnpj, 8) AS id, max(cnpj), arg_max(company_name, reference_date), NULL, NULL, NULL
FROM filing WHERE id NOT IN (SELECT company_id FROM company) GROUP BY id;
"""

# A statement whose values are all zero was left blank, often as the previous-period column of a
# later filing. Kept, it would read as "assets = 0" and replace the real values.
_REMOVE_BLANK_STATEMENTS = """
INSERT INTO blank_statement
SELECT cd_cvm, basis, kind, reference_date, version, period_start, period_end, account_code[1]
FROM statement_line GROUP BY ALL HAVING bool_and(value = 0);
DELETE FROM statement_line AS line USING blank_statement AS blank
WHERE line.cd_cvm = blank.cd_cvm AND line.basis = blank.basis AND line.kind = blank.kind
  AND line.reference_date = blank.reference_date AND line.version = blank.version
  AND line.period_start IS NOT DISTINCT FROM blank.period_start AND line.period_end = blank.period_end
  AND line.account_code[1] = blank.statement;
"""

# Two filings that disagree about 1000 times on the total assets of the same date used different scales
# (MIL, UNIDADE) for the same numbers. Which one is right cannot be told, so tools use neither.
_FIND_SCALE_CONFLICTS = """
INSERT INTO scale_conflict
WITH assets AS (
    SELECT cd_cvm, basis, kind, reference_date, version, period_end, value
    FROM statement_line WHERE account_code = '1' AND value > 0
)
SELECT DISTINCT one.cd_cvm, one.kind, one.reference_date, one.version, one.period_end, one.value, other.value
FROM assets AS one JOIN assets AS other USING (cd_cvm, basis, period_end)
WHERE other.value / one.value BETWEEN 300 AND 3000 OR one.value / other.value BETWEEN 300 AND 3000
"""

# The ticker field is free text, so only well-formed tickers are kept. Current tickers are the ones
# in the company's latest form: a delisted company keeps filing forms, with the ticker left empty.
_INSERT_TICKERS = f"""
INSERT INTO ticker
SELECT company_id, ticker, min(year), max(year), max(year) = any_value(latest_form)
FROM (
    SELECT *, max(year) OVER (PARTITION BY company_id) AS latest_form
    FROM (
        SELECT 'cnpj:' || left(regexp_replace(CNPJ_Companhia, '[^0-9A-Z]', '', 'g'), 8) AS company_id,
               upper(trim(Codigo_Negociacao)) AS ticker,
               year(Data_Referencia::DATE) AS year
        FROM {_READ_CSV}
    )
)
WHERE regexp_full_match(ticker, '[A-Z][A-Z0-9]{{3}}[0-9]{{1,2}}B?')
GROUP BY company_id, ticker
"""


def build_database(path: Path, files: Iterable[SourceFile]) -> None:
    """Build a new database from scratch, and only then put it in place of the old one."""
    building = path.with_suffix(".building")
    building.unlink(missing_ok=True)
    with (
        duckdb.connect(building, config={"memory_limit": _MEMORY_LIMIT}) as connection,
        tempfile.TemporaryDirectory(dir=path.parent) as directory,
    ):
        connection.execute(_TABLES)
        _load(connection, files, Path(directory))
    building.replace(path)


def _load(connection: duckdb.DuckDBPyConnection, files: Iterable[SourceFile], workspace: Path) -> None:
    securities: list[str] = []
    for file in files:
        connection.execute(
            "INSERT INTO source_file (dataset, year, url, updated_at) VALUES (?, ?, ?, ?)",
            [file.dataset, file.year, file.url, file.updated_at],
        )
        if file.dataset == "CAD":
            with file.path.open("rb") as source:
                registry = _to_utf8(source, workspace / file.path.name)
            connection.execute(_CREATE_COMPANIES, [registry])
            connection.execute(_CREATE_COMPANY_TABLES)
        elif file.dataset == "IPE":
            index = _extract(file.path, re.compile(r"^ipe_cia_aberta_\d{4}\.csv$"), workspace)
            connection.execute(_INSERT_DISCLOSURES, [file.year, index[0]])
            Path(index[0]).unlink()
        elif file.dataset == "FRE":
            _load_reference_forms(connection, file, workspace)
        elif file.dataset == "FCA":
            securities += _extract(file.path, re.compile("_valor_mobiliario_"), workspace)
        else:
            statements = _extract(file.path, _STATEMENTS, workspace)
            connection.execute(_GROUP_STATEMENTS, [statements])
            connection.execute(_INSERT_LINES, [file.dataset])
            connection.execute(_INSERT_CONFLICTS, [file.dataset])
            index = _extract(file.path, re.compile(r"^[a-z]+_cia_aberta_\d{4}\.csv$"), workspace)
            connection.execute(_INSERT_FILINGS, [file.dataset, index])
            for extracted in statements + index:
                Path(extracted).unlink()
        logger.info("loaded %s", file.path.name)
    connection.execute(_ADD_UNREGISTERED_COMPANIES)
    connection.execute(_REMOVE_BLANK_STATEMENTS)
    connection.execute(_FIND_SCALE_CONFLICTS)
    for table in ("blank_statement", "scale_conflict"):
        (count,) = connection.execute(f"SELECT count(*) FROM {table}").fetchone() or (0,)
        logger.info("%s: %d rows", table, count)
    connection.execute(_INSERT_TICKERS, [securities])
    connection.execute(_MARK_FRE_DETAILS)


def _load_reference_forms(connection: duckdb.DuckDBPyConnection, file: SourceFile, workspace: Path) -> None:
    for table, pattern in _FRE_FILES.items():
        extracted = _extract(file.path, pattern, workspace)
        if not extracted:  # a year can lack a table: nothing to load
            continue
        parameters = [file.year, extracted[0]] if table == "index" else [extracted[0]]
        connection.execute(_FRE_INSERTS[table], parameters)
        Path(extracted[0]).unlink()


def _extract(archive: Path, pattern: re.Pattern[str], workspace: Path) -> list[str]:
    with zipfile.ZipFile(archive) as contents:
        extracted = []
        for name in filter(pattern.search, contents.namelist()):
            with contents.open(name) as source:
                extracted.append(_to_utf8(source, workspace / Path(name).name))
        return extracted


def _to_utf8(source: IO[bytes], target: Path) -> str:
    with target.open("w", encoding="utf-8", newline="") as output:
        while block := source.read(1 << 24):
            output.write(block.decode("latin-1"))
    return str(target)
