# Como o Lastro funciona

Guia de leitura do código, escrito para ler com os arquivos abertos. Segue o caminho de um dado: da fonte
oficial até a resposta que o modelo recebe. Estado do código em 2026-12-07 (commit `687cedd`).

## 1. A ideia em um parágrafo

O Lastro é um **servidor MCP**: um programa que um cliente de IA (Claude Code, por exemplo) inicia e com o qual
conversa pelo stdin/stdout. O servidor oferece **tools** (funções que o modelo chama) e **resources** (textos que
o modelo pode ler). Os dados vêm de duas fontes oficiais: o **BCB**, consultado ao vivo a cada chamada, e a
**CVM**, baixada antes para um banco DuckDB local pelo comando `lastro-ingest`. Toda resposta segue o mesmo
envelope: os dados em `data` e, ao lado, de onde eles vieram (`provenance`) e o que pode estar errado com eles
(`warnings`).

```
                 ┌─────────────── lastro-ingest (uma vez, ~1 min) ────────────────┐
 dados.cvm.gov.br│ cvm_download.py ──► ZIPs em ~/.local/share/lastro/cvm          │
                 │ cvm_load.py     ──► limpa e carrega ──► lastro.duckdb          │
                 └────────────────────────────────────────────────────────────────┘
                                                              │ (somente leitura)
 cliente MCP ◄─stdio─► server.py ─► *_tools.py ─► domain/*.py ─► storage/cvm.py
 (Claude Code)                          │
                                        └─► connectors/bcb.py ──► api.bcb.gov.br (ao vivo)
```

## 2. Mapa dos arquivos

| Camada | Arquivo | O que faz | Comece por |
|---|---|---|---|
| Entrada | `pyproject.toml` | Dependências e os dois comandos: `lastro-mcp` (servidor) e `lastro-ingest` (carga) | `[project.scripts]` |
| Servidor | `mcp_server/server.py` | Cria o `MCPServer`, registra as tools e define as instruções gerais para o modelo | `create_server` |
| Tools | `mcp_server/macro_tools.py` | `get_macro_series`, `adjust_for_inflation` (BCB) | o decorator `@server.tool` |
| Tools | `mcp_server/company_tools.py` | `search_companies`, `list_filings`, `list_disclosures`, `get_company_profile`, `get_financial_statement` | `get_company_profile` |
| Tools | `mcp_server/indicator_tools.py` | `compare_companies` e o resource de metodologia | `compare_companies` |
| Contratos | `mcp_server/contracts.py` | Modelos Pydantic de tudo o que sai: `ToolResponse`, `SourceRef`, `ToolWarning`... | `ToolResponse` |
| Apoio | `mcp_server/company_access.py` | O que toda tool da CVM repete: abrir o banco, achar a empresa, avisar de dado velho | `resolve_company` |
| Apoio | `mcp_server/tracing.py` | Uma linha de log JSON por chamada, no stderr | `trace_tool_call` |
| Domínio | `domain/statements.py` | Regras contábeis: montar um período (4º trimestre, 12 meses) a partir dos entregues | `_route` |
| Domínio | `domain/indicators.py` | Margens, ROE, dívida líquida/EBITDA, crescimento; texto da metodologia | `METHODOLOGY`, `analyze` |
| Domínio | `domain/inflation.py` | Fator de correção mês a mês | `factor` |
| Domínio | `domain/macro.py` | Catálogo das séries do BCB (apelido → código SGS) | `CATALOG` |
| Fonte ao vivo | `connectors/bcb.py` | HTTP para o SGS do BCB, com retentativa e divisão em blocos de 10 anos | `fetch_series` |
| Carga | `ingestion/cvm_download.py` | Baixa só o que mudou | `_update` |
| Carga | `ingestion/cvm_load.py` | Toda a limpeza da CVM, em SQL | `_load` |
| Consulta | `storage/cvm.py` | Consultas SQL que devolvem dataclasses | `find_by_identifier` |
| Testes | `tests/unit/conftest.py` | Monta um banco pequeno com o loader real a partir das fixtures | `database` |

## 3. Duas formas de buscar dados, e por quê

| | BCB (ao vivo) | CVM (carga prévia) |
|---|---|---|
| Como | Cada chamada da tool faz um GET em `api.bcb.gov.br` | `lastro-ingest` baixa ZIPs; as tools leem o DuckDB |
| Por quê | Séries pequenas e uma API boa; o dado está sempre fresco | Centenas de MB em CSV; sem API de consulta; precisa de limpeza pesada |
| Custo | Latência e dependência da rede a cada chamada | O dado pode envelhecer; por isso existe o aviso `stale_data` (14 dias) |

Essa é a decisão D2 do `docs/mcp-server-plan.md` (abordagem híbrida).

## 4. A carga da CVM, passo a passo

Execute `uv run lastro-ingest` e acompanhe por `ingestion/cli.py`.

**4.1 Download (`cvm_download.py`).** `list_files` monta a lista de URLs: cadastro, DFP, ITR, FCA, IPE e FRE, um
ZIP por ano. `_update` manda o cabeçalho `If-Modified-Since` com a data do arquivo local: se nada mudou, a CVM
responde `304` e nada é baixado. Um download novo é gravado em `.part` e só depois renomeado. Assim, se o
programa cair no meio, nunca fica um ZIP pela metade com o nome final. A data de modificação da CVM é copiada
para o arquivo local e depois aparece na provenance como `source_updated_at`.

**4.2 Construção do banco (`cvm_load.py`, `build_database`).** O banco é **reconstruído do zero** em
`lastro.building` e só no fim substitui o `lastro.duckdb`. Uma carga que falha nunca deixa um banco meio
atualizado, e um servidor aberto continua lendo o banco antigo até a troca. Cada tool abre o banco somente
leitura a cada chamada (`storage/cvm.py`, `connect`), então pega o banco novo sem reiniciar.

**4.3 Leitura dos CSVs.** Todos passam por `_READ_CSV`: separador `;`, **sem aspas** (`quote=''`, porque há
aspas literais dentro dos campos) e tudo como texto (`all_varchar`). Os arquivos vêm em Latin-1; `_to_utf8`
converte antes. Um detalhe que já causou bug: com `all_varchar`, **campo vazio vira `NULL`**, e em SQL
`NULL = 'PF'` não dá falso, dá `NULL`. Por isso há `IS NOT DISTINCT FROM` na carga do FRE.

**4.4 Regras de limpeza.** Toda regra está num comentário junto do SQL que a aplica:

| Regra | Onde | Por quê |
|---|---|---|
| `ESCALA_MOEDA = MIL` é multiplicado por 1000, menos o lucro por ação (`3.99`) | `_GROUP_STATEMENTS` | A CVM rotula o LPA como MIL, mas ele já está em reais (spike C3) |
| Valores conflitantes para a mesma conta ficam de fora e vão para `statement_conflict` | `_INSERT_LINES`/`_INSERT_CONFLICTS` | Nada diz qual está certo (C9) |
| Demonstrativos totalmente zerados são descartados | `_REMOVE_BLANK_STATEMENTS` | Pareceriam "ativo = 0" e tomariam o lugar dos valores reais |
| Entregas que divergem cerca de mil vezes de outra são marcadas | `_FIND_SCALE_CONFLICTS` | Uma delas usou a escala errada, e não dá para saber qual |
| Ticker só entra se tiver formato válido | `_INSERT_TICKERS` | O campo do FCA é texto livre (C12) |
| Do cadastro não se leem as colunas de contato | `_CREATE_COMPANIES` | LGPD (C16) |
| Do FRE só se leem as colunas necessárias; pessoa física só aparece com nome se for controladora ou tiver 5% ou mais | `_FRE_INSERTS` | LGPD, minimização (`docs/sources.md`) |
| A remuneração do exercício que contém a `Data_Referencia` é marcada como previsão | `_FRE_INSERTS["remuneration"]` | Resolução CVM 80, Anexo C, item 8.2 |

**4.5 Identidade da empresa.** `company_id` é `cnpj:` + os 8 primeiros dígitos do CNPJ (a raiz, que identifica a
empresa e não o estabelecimento). Uma empresa pode ter tido vários códigos CVM (`company_code`), e as consultas
sempre filtram por `cd_cvm IN (todos os códigos da empresa)`.

## 5. Consulta (`storage/cvm.py`)

Só SQL e dataclasses: nenhuma regra de negócio. Cada função recebe a conexão e devolve objetos imutáveis
(`@dataclass(frozen=True, slots=True)`). Isso separa "como o dado está guardado" de "o que ele significa", e
permite testar o domínio sem banco.

Procure por `$codes` e `$key`: são parâmetros nomeados do DuckDB. O texto do usuário nunca é colado dentro do
SQL, o que evita injeção de SQL.

## 6. Domínio (`domain/`): onde mora a lógica que precisa ser certa

**6.1 Montar períodos (`statements.py`).** A CVM entrega períodos acumulados: o ITR de setembro traz o 3º
trimestre e os 9 meses; o DFP traz o ano. O 4º trimestre não é entregue. `_route` trata cada período entregue
como uma aresta entre duas datas, que andando para a frente soma e andando para trás subtrai. Uma busca em
largura (BFS) acha o caminho mais curto de `start` até `end`. O 4º trimestre sai como ano − 9 meses. Abra
`_route` e confira com o achado C8 do spike (`docs/spikes/cvm.md`).

O `Vintage` trata das revisões: se uma entrega posterior revisou só parte dos pedaços, misturar valores
revisados e originais daria um número que nunca existiu. Nesse caso a função volta para os valores originais e
avisa (`restated`).

**6.2 Indicadores (`indicators.py`).** As fórmulas e as escolhas (aluguéis na dívida, EBITDA sem operações
descontinuadas, bancos só com ROE e crescimento) estão em `METHODOLOGY`, que é o mesmo texto servido no resource
`lastro://methodology/indicators`. Documentação e código não divergem porque são a mesma string.

**6.3 Inflação (`inflation.py`).** O fator de correção multiplica os meses **depois** do mês do valor até o mês
base. Um valor de março está a preços de março, então a inflação de março não entra.

Isso vale para um **saldo** numa data. Um **total** de um período (a receita de um ano) entrou aos preços de cada
mês, então `period_factor` o divide pelo nível médio de preços do período. Na receita da Ambev (ABEV3) de 2021 a
2025, usar o fator de dezembro dava +0,1% de crescimento real; pela média, dá -3,3%.

## 7. A camada MCP: o que é do framework e o que é nosso

| Do framework (SDK `mcp`, Pydantic) | Nosso |
|---|---|
| Protocolo JSON-RPC no stdio, handshake, listagem de tools | Quais tools existem e o que fazem |
| `@server.tool` transforma uma função Python em tool: a docstring vira a descrição e os tipos viram o JSON Schema dos argumentos e da saída | O texto das descrições, os limites (`ge`, `le`) e os tipos `Literal` que restringem as opções |
| `Field(description=...)` aparece no schema que o modelo lê. **Comentários `#` não aparecem** | Onde pôr cada explicação: o que o modelo precisa saber vai em `description` |
| Validação dos argumentos antes de a função rodar | Validações de negócio (`start > end`) que levantam `ToolError` |
| `ToolError` vira resposta com `isError: true` e a mensagem | Mensagens que dizem ao modelo o que fazer em seguida (D11) |
| Qualquer outra exceção vira um erro genérico | Evitar isso: foi assim que a falha do FRE de 2012 apareceu |
| Serialização para JSON | `JsonDecimal`: `Decimal` exato por dentro, número JSON só na saída |

**O envelope (`contracts.py`, `ToolResponse`).** `data`, `provenance` (lista de `SourceRef`: arquivo ou URL,
quando foi baixado, versão da entrega), `warnings` com códigos fixos (`truncated`, `partial_data`,
`derived_value`, `restated`, `stale_data`), `as_of` e `trace_id`. O `trace_id` liga a resposta à linha de log
em `tracing.py`.

**Instruções do servidor (`server.py`, `INSTRUCTIONS`).** O cliente recebe essas instruções no início da
sessão: só afirmar números vindos de tools e comparar empresas nas mesmas datas.

## 8. Uma chamada do começo ao fim

`get_company_profile(company="RADL3", sections=["remuneration"])`:

1. O SDK valida os argumentos: `sections` só aceita os 5 valores de `ProfileSection`.
2. `trace_tool_call` abre o registro de log e cronometra.
3. `open_database` abre o DuckDB somente leitura; se o banco não existe, um `ToolError` manda rodar
   `lastro-ingest`.
4. `resolve_company` tenta identificador exato (ticker, CNPJ, código CVM) e depois nome; com vários candidatos,
   pede ao modelo que escolha.
5. `cvm.reference_form` escolhe o formulário mais recente **que tem detalhes** (`has_details`), porque os CSVs
   de detalhe só trazem a última versão.
6. Só a seção pedida é consultada (`form_remuneration`); as outras vêm como `None`.
7. `_file_sources` monta a provenance a partir de `source_file`, acrescida da URL e da versão do formulário.
8. `staleness` acrescenta `stale_data` se a carga tiver mais de 14 dias.
9. O SDK serializa a resposta, e o log registra a duração e o documento usado.

## 9. Testes

- `uv run pytest`: os testes offline. `conftest.py` monta um banco pequeno **com o loader real**, a partir de
  linhas reais da CVM em `tests/fixtures/cvm/`. Assim, o teste exercita o SQL de verdade, não uma imitação.
- `uv run pytest -m live`: chama o BCB de verdade (`tests/live/`).
- As fixtures do FRE têm CPFs e nomes trocados por marcadores; dois testes provam que esses marcadores não chegam
  nem ao banco nem à resposta.
- `docs/evals/`: avaliações cegas, em que um modelo usa só as tools e o resultado é comparado com um gabarito
  calculado sem o Lastro.

## 10. Onde está cada decisão

| Decisão | Onde |
|---|---|
| Arquitetura, fases, decisões D1 a D12 | `docs/mcp-server-plan.md` |
| Tabelas e contratos das tools | `docs/schemas.md` (e o código: `cvm_load.py`, `contracts.py`) |
| Fontes, licenças, B3 fora, política de dados pessoais do FRE | `docs/sources.md` |
| Peculiaridades dos dados (C1 a C16) | `docs/spikes/cvm.md`, `docs/spikes/bcb-sgs.md` |
| Fórmulas dos indicadores | `METHODOLOGY` em `domain/indicators.py` |

## 11. Perguntas para conferir o entendimento

1. Por que `build_database` grava em `lastro.building` e só depois renomeia? O que aconteceria com um servidor
   aberto se a carga escrevesse direto em `lastro.duckdb`?
2. Em `_route`, por que a busca é em largura (o caminho mais curto) e não qualquer caminho? Pense num caso em
   que dois caminhos levam ao mesmo período.
3. Por que `JsonDecimal` só vira `float` na serialização, e não antes?
4. Se você escrever a explicação de um campo como comentário `#` em `contracts.py`, o modelo a vê? E se usar
   `Field(description=...)`?
5. A regra de previsão da remuneração usa `Data_Referencia`, não `DT_RECEB`. Que dado real mostrou que
   `DT_RECEB` estava errado?
