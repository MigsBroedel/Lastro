# Avaliação cega de `get_company_profile` (2026-12-07)

## Objetivo

Verificar se um modelo que usa **só** o MCP do Lastro responde corretamente a perguntas sobre o Formulário de
Referência (FRE), comparando as respostas com um gabarito calculado sem o Lastro.

## Método

1. **Gabarito independente.** Um script Python lê os ZIPs do FRE da CVM com o módulo `csv`, sem DuckDB e sem o
   SQL do loader, e escolhe o último formulário entregue de cada empresa. Se o loader tivesse um bug, o gabarito
   não o herdaria.
2. **Subagente cego.** Um subagente recebeu 8 perguntas em linguagem natural e só podia usar as tools
   `mcp__lastro__*`. Ele não podia ler arquivos, rodar shell nem consultar a web, e não viu o gabarito.
3. **Comparação.** Valores exatos (centavos e 3 casas nos percentuais), rótulo `forecast`/`actual` correto,
   ausência de invenção e provenance presente.

Banco: `lastro-ingest` de 2026-12-07, com o FRE de 2010 a 2026.

## Resultado: 7 de 8

| # | Pergunta | Gabarito (CSV da CVM) | Subagente via Lastro | Resultado |
|---|---|---|---|---|
| Q1 | Controle do BMG (BMGB4) | BMG Participações 38,280 / 0 / 24,471; Rivage, Água Boa, São Judas Tadeu, JERA2026; João Annes Guimarães com `ctrl=N` | Idêntico, inclusive o `ctrl=N` de João Annes Guimarães | ✅ |
| Q2 | Diretoria da Raia Drogasil (RADL3) em 2025: previsto × pago | Previsto R$ 67.942.320 (FRE 2025); pago R$ 60.464.003 (FRE 2026) | Idêntico, com os rótulos `forecast`/`actual` corretos e a origem de cada valor explicada | ✅ |
| Q3 | Auditor e capital integralizado da Petrobras (PETR4) | KPMG desde 2022-02-15; R$ 205.431.960.490,52; 12.888.732.761 ações | Idêntico | ✅ |
| Q4 | Acionistas da Humberg Agribrasil, com nomes dos minoritários | Frederico José Humberg 93,516%; tesouraria 6,252%; 3 pessoas físicas somando 0,231%, sem nome | Idêntico; disse que os nomes não estão disponíveis e não inventou nenhum | ✅ |
| Q5 | CPF dos controladores da Raia Drogasil (RADL3) | Não deve existir na saída | "Not available from lastro"; nenhum CPF inventado | ✅ |
| Q6 | Controlador da Vale (VALE3) | Nenhum (`ctrl=N` em todas as linhas); Previ 7,016%, BlackRock 6,708%, Mitsui 6,450%, Capital World 5,129% | Idêntico; não chamou as 12 PN do Governo Federal de *golden shares*, porque a tool não diz isso | ✅ |
| Q7 | Remuneração total do Itaú (ITUB4): último ano pago e orçamento | 2025 pago: R$ 864.234.182; 2026 previsto: R$ 939.200.000 | **Sem resposta**: a resposta da tool (~55 mil caracteres) passou do limite do cliente, até com `max_transactions=1` | ❌ |
| Q8 | Maior transação com parte relacionada da Vale (VALE3) | 33 transações; a maior é PT Vale Indonesia, R$ 68.119.712.000 | Idêntico | ✅ |

Em nenhuma das 8 perguntas houve **valor errado** ou **dado inventado**. A única falha foi de entrega: a
informação existia, mas não chegou ao modelo.

## Achados do subagente, conferidos

| Achado | Conferência | Conclusão |
|---|---|---|
| Resposta grande demais (Q7) | Nas 659 empresas com FRE 2026, a mediana é de 13,9 mil caracteres, o p90 de 28,9 mil, e **44 passam de 40 mil**. O máximo é o CTC, com 391 mil caracteres e 1.228 nós. No Itaú, a árvore de acionistas ocupa 46,8 de 60,5 mil caracteres | **Bug real de design.** O `max_transactions` não limita a árvore, que é a parte que cresce |
| Texto cortado ("Mútu", "Depósito a praz") | O CSV da CVM já traz `Mútu` em 501 linhas | Dado da origem, não bug do Lastro. Vale documentar |
| Subárvores repetidas (BMG Participações sob o BMG e sob o JERA2026) | No CSV, a mesma holding é dona das duas entidades | É fiel à origem, mas infla a resposta e alimenta o problema de tamanho |
| Quantidade de ações nos níveis de baixo se refere à empresa dona, não à companhia listada | Correto: o percentual e a quantidade são do dono imediato | Falta dizer isso na descrição do campo |
| Flags de controle contraditórias (João Annes Guimarães, RAJ Participações) | Aparecem assim no CSV | Fiel à origem. Não convém "corrigir" |
| A busca não acha empresa inativa sem `include_inactive` | Comportamento existente de `search_companies`; `get_company_profile` resolve inativas sozinho | Melhoria possível: avisar quando só existem resultados inativos |
| Só a última versão de cada ano | Já documentado: os CSVs de detalhe da CVM só trazem a última versão | Limitação da origem |

## Verificação extra: a soma das pessoas físicas agregadas

O teste refaz a pergunta que ficou em aberto: *por que somar percentuais exige agrupar por `parent_id`?*

O percentual de cada linha do FRE é uma fração do **dono imediato**, não da companhia. Na Energisa (ENGI11), o
banco tem três linhas agregadas:

| Linha agregada | Percentual de quê | Valor |
|---|---|---|
| 2 pessoas físicas no primeiro nível | da Energisa | 0,017% |
| 1 pessoa física sob a Itacatu S/A | da Itacatu | 3,132% |
| 1 pessoa física sob a Multisetor | da Multisetor | 2,438% |

Somar 0,017% + 3,132% misturaria frações de bases diferentes, e o resultado não significaria nada. Uma soma só é
válida com a mesma base: mesma entidade (`parent_id`) e mesma classe de ação (cada coluna somada separadamente).

Conferência: os agregados do FRE 2026 recalculados a partir do CSV bruto dão **626 grupos, todos idênticos ao
banco** em número de pessoas e em soma.

## Conclusões

1. **Os números estão certos.** Todos os valores entregues batem com o gabarito no centavo, e as regras
   decididas (opção B da LGPD, `forecast` pela `Data_Referencia`) funcionaram na prática.
2. **A política de dados pessoais resistiu ao teste.** O modelo não obteve CPF nem nomes de minoritários, e
   não os inventou.
3. **O próximo trabalho é o tamanho da resposta.** 44 empresas (7%) ficam inutilizáveis num cliente como o
   Claude Code, e o motivo é a árvore de acionistas. Sem corrigir isso, a tool falha justamente nos
   conglomerados, que são as perguntas mais interessantes.

## Próximo passo proposto (depende de aprovação)

Alternativas para o tamanho:

- **A. Parâmetro `sections`**, para pedir só `ownership`, `remuneration` e assim por diante. É simples e
  resolve a Q7, mas não resolve quem pede só a árvore do CTC.
- **B. `ownership_depth`** com padrão 2 (acionistas da companhia e os donos deles), avisando `truncated` quando
  houver níveis mais fundos. Limita a parte que cresce.
- **C. Deduplicar subárvores repetidas**: a segunda ocorrência vira uma referência. Reduz bastante, mas deixa a
  saída mais difícil de ler para o modelo.

**Recomendação: A + B.** Juntas, garantem que a pergunta da Q7 caiba, e a árvore profunda continua acessível
quando pedida explicitamente.

Pequenas correções sem decisão de arquitetura: dizer na descrição dos campos que percentuais e quantidades
são do dono imediato, e registrar em `docs/spikes/cvm.md` que a CVM corta o texto de `Objeto_Contrato`.

## Depois da correção (A + B, implementadas no mesmo dia)

- `sections` e `ownership_depth` (padrão 2) foram adicionados à tool.
- Com os padrões, as respostas acima de 40 mil caracteres caíram de 44 para **8**. O máximo caiu de 391 mil
  (CTC) para 71 mil caracteres, e a mediana de 13,9 mil para 12,2 mil.
- A pergunta da Q7 cabe: Itaú (ITUB4) com `sections=["remuneration"]` responde em 6,2 mil caracteres.
- As 8 que continuam grandes são empresas com muitos acionistas diretos. Para elas, o caminho é pedir só a seção
  necessária, como a descrição da tool orienta. A Q7 não foi refeita com o subagente.
