# Avaliação depois das tools: perguntas de impacto macro (2026-12-08)

## Objetivo

Medir o efeito **só das mudanças nas tools** (commits `9e4945e`, `c8cad73` e `55763e5`) sobre as perguntas da
[avaliação de base](2026-12-07-macro-impact-baseline.md), antes de escrever o resource e a skill. Assim o ganho das
tools fica separado do ganho da skill.

## Método

O mesmo da avaliação de base: mesmo enunciado palavra por palavra, mesma rubrica, um subagente cego por pergunta,
só com as tools `mcp__lastro__*`. Rodaram P1 a P3 e também as perguntas reservadas H1 e H2. H1 e H2 não têm "antes",
então servem de referência para a rodada com a skill.

## Resultado

| Critério | P1 Itaú (ITUB4) | P2 Magazine Luiza (MGLU3) | P3 Suzano (SUZB3) | H1 Azul (AZUL4) | H2 Ambev (ABEV3) |
|---|---|---|---|---|---|
| R1 Números rastreáveis | 2 | 2 | 2 | 2 | 2 |
| R2 Comparabilidade temporal | 2 | 2 | 2 | 2 | 2 |
| R3 Nominal × real | 2 | 1 | 1 | 1 | 2 |
| R4 Mecanismo | 2 | 2 | 2 | 2 | 2 |
| R5 Ressalvas | 2 | 1 | 2 | 2 | 1 |
| R6 Suficiência | 1 | 1 | 2 | 2 | 2 |
| **Total** | **11** | **9** | **11** | **11** | **11** |
| Base (2026-12-07) | 10 | 9 | 9 | – | – |
| Chamadas de tool | 9 (base 19) | 7 (base 22) | 7 (base 12) | 10 | 5 |
| Chamadas por série macro | 1 (base 6) | 1 (base 6) | 1 (base 5) | 1 | 1 |

**P1 a P3: 31 de 36, contra 28 na base.** As cinco perguntas somaram 53 de 60. Nenhuma chamada deu erro, estourou o
limite do cliente ou foi truncada.

### Conferência dos números

Conferidos contra as tools:
- IPCA em 12 meses, Meta Selic e dólar (fim do ano e média anual) de 2018 a 2025;
- DRE da Ambev: receita, custo, EBIT, IR e lucro de 2019 a 2023;
- receitas e despesas de intermediação do Itaú de 2019 a 2025;
- despesas financeiras e IR do Magazine Luiza;
- resultado financeiro e lucro da Suzano;
- EBIT, despesas financeiras, variação cambial e lucro da Azul.

Todos batem. Não foram conferidos o ROE, a dívida líquida, os balanços e os valores corrigidos pelo IPCA.

### Notas por pergunta

- **P1 Itaú.** Uma chamada para a DRE de 7 anos e uma por série macro. Corrigiu o lucro pelo IPCA e explicitou que a
  coincidência no tempo não prova causa (R5 passou de 1 para 2). De novo não abriu a provisão para crédito: "possível
  com max_depth maior, mas não tentei" (R6). Ainda gastou 4 chamadas em `compare_companies` para ter o ROE de 4 anos.
- **P2 Magazine Luiza.** Boa análise de mecanismo, com dívida bruta por ano tirada do balanço com `split_by`. Repetiu
  a falha F4: disse que a receita estável "provavelmente significa queda real" e que não fez o ajuste (R3). Sem ressalva
  explícita de causalidade nesta rodada (R5 caiu de 2 para 1).
- **P3 Suzano.** O maior ganho. Pegou 7 anos em vez de 4 e usou o dólar de fim de ano para o resultado financeiro e o
  dólar médio para a receita, exatamente a distinção que a descrição de `aggregate` ensina. O teste de sinal agora
  cobre 2020 e 2024, os dois anos de alta forte (R6 de 1 para 2). Ficou só em "valores nominais", sem justificar (R3).
- **H1 Azul.** Foi até `max_depth=5` para separar a variação cambial da despesa financeira e concluiu que em 2024 o
  câmbio pesou mais que a Selic. Usou `list_disclosures` para o Chapter 11. Valores nominais sem justificativa (R3).
- **H2 Ambev.** Em 5 chamadas: DRE de 5 anos, IPCA, dólar médio e receita real. Separou preço de custo corretamente.
  Apontou anomalias (crédito de IR de 2022, operações fora do Brasil), mas não fez a ressalva de causalidade (R5).

## Situação das falhas da base

| # | Falha | Situação |
|---|---|---|
| F1 | Série macro sem amostragem por período | **Resolvida.** Uma chamada por série em todas as perguntas |
| F2 | Um período por chamada | **Resolvida** em `get_financial_statement`. Continua em `compare_companies`: P1 fez 4 chamadas, P2 fez 3 |
| F3 | `compare_companies` sem resultado financeiro | Não tratada. H1 não usou a tool por isso |
| F4 | Correção pela inflação só quando a pergunta fala em inflação | **Continua** em P2, P3 e H1. É da skill |
| F5 | Para cedo | **Melhorou** em P3, H1 e H2 (janelas longas, `max_depth=5`). Continua em P1 (provisão) e P2 |
| F6 | Ressalva de causalidade inconsistente | **Continua**: presente em P1 e H1, ausente em P2 e H2. É da skill |
| F7 | Balanço vindo de um ITR posterior | **Resolvida.** Os três que usaram balanço entenderam pela descrição; dois ainda acharam estranho |

## Achados novos

1. **Problemas de dados vindos da CVM, não da ingestão.** Conferidos no arquivo original (`dfp_cia_aberta_2024.zip` e
   `dfp_cia_aberta_2022.zip`):
   - Azul (AZUL4): `3.11.01 Atribuído a Sócios da Empresa Controladora` com sinal trocado em 2023 (+2,34 bi) e 2024
     (+9,19 bi), enquanto `3.11` é negativo.
   - Magazine Luiza (MGLU3): `3.08.01 Corrente` e `3.08.02 Diferido` iguais a zero, enquanto `3.08` não é zero.

   O subagente da Azul percebeu e usou `3.11`. Uma regra determinística poderia avisar quando as contas filhas não
   somam a conta mãe.
2. **O aviso `restated` não diz quais contas mudaram.** Três subagentes reclamaram.
3. **Contas renomeadas** aparecem em duas linhas, como previsto (Azul, `3.06.02.02`). O subagente juntou as linhas à
   mão sem erro.
4. **`list_disclosures` com `limit` baixo** escondeu os documentos de 2025 atrás dos de 2026 (H1), e foi preciso filtrar
   de novo por ano.

## Próximo passo

As tools resolveram o custo de buscar dados (F1, F2 e F7) e melhoraram a janela de análise. O que falta é julgamento:
F4, F5 e F6. Isso confirma o plano: o resource de canais de transmissão e a skill `analyzing-macro-impact`, depois
reavaliar com o mesmo enunciado. F3 e os achados 1, 2 e 4 ficam para decidir depois.
