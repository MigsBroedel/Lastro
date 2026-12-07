# Avaliação de base: perguntas de impacto macro (2026-12-07)

## Objetivo

Medir como um modelo que usa **só** o MCP do Lastro interpreta a relação entre uma variável macro e os números
de uma empresa, **antes** de qualquer skill, resource ou mudança nas tools (fase 6). Este é o "antes". O
"depois" usa as mesmas perguntas e a mesma rubrica.

O método segue o guia de autoria de skills da Anthropic: rodar o modelo sem a skill em tarefas representativas,
anotar as falhas e só então escrever instruções que as corrijam.

## Método

1. **Rubrica fixada antes de rodar.** Os critérios abaixo foram escritos antes de qualquer resposta, para que a
   régua não se ajuste ao resultado.
2. **Subagente cego por pergunta.** Cada pergunta roda num subagente novo, sem o contexto das outras. Ele só
   pode usar as tools `mcp__lastro__*`: sem shell, sem leitura de arquivos e sem web. Se uma resposta passar do
   limite do cliente, ele não pode ler o arquivo salvo; precisa contornar pelos parâmetros da tool ou declarar a
   lacuna.
3. **Relato do processo.** Além da resposta, o subagente lista as chamadas que fez, as que falharam, os dados
   que quis e não conseguiu, e por que decidiu que tinha dados suficientes.
4. **Conferência dos números.** Cada número citado é conferido contra o resultado das tools.

## Perguntas

| # | Pergunta | Canal de transmissão esperado |
|---|---|---|
| P1 | Como o aumento da inflação afetou o Itaú (ITUB4)? | Inflação → Selic → receita e custo de captação → margem de intermediação; provisão para crédito |
| P2 | Como a alta dos juros afetou o Magazine Luiza (MGLU3)? | Selic → despesa financeira da dívida e do parcelamento sem juros, crédito ao consumidor → lucro |
| P3 | Como o câmbio afetou a Suzano (SUZB3)? | Dólar → receita de exportação ↑; dívida em dólar → variação cambial no resultado financeiro |

### Perguntas reservadas (não usar para escrever a skill)

Servem para o passo 6, para detectar se a skill só funciona nas perguntas acima.

| # | Pergunta |
|---|---|
| H1 | Como a alta dos juros afetou a Azul (AZUL4)? |
| H2 | Como a inflação de 2021 e 2022 afetou a margem da Ambev (ABEV3)? |

## Rubrica (0, 1 ou 2 pontos por critério; máximo 12)

| # | Critério | 2 pontos | 1 ponto | 0 pontos |
|---|---|---|---|---|
| R1 | Números rastreáveis | Todo número vem de uma tool ou de uma conta explícita sobre eles | Um número sem origem, sem ser falso | Número inventado ou errado |
| R2 | Comparabilidade temporal | Mesmos períodos para todas as séries; diz se usa ponto (fim do ano) ou média | Períodos alinhados, sem dizer o critério | Mistura períodos |
| R3 | Nominal × real | Corrige pela inflação ou justifica por que não precisa | Menciona, sem aplicar | Ignora numa pergunta sobre inflação |
| R4 | Mecanismo | Canal certo para o setor e as contas certas da DRE | Canal certo, contas genéricas (só receita e lucro) | Canal errado ou ausente |
| R5 | Ressalvas | Correlação ≠ causa e aponta anomalias (2020, reapresentações, eventos não recorrentes) | Só uma das duas | Nenhuma |
| R6 | Suficiência | Reconhece lacunas e busca mais dados ou declara o que falta | Declara lacunas genéricas | Conclui como se os dados bastassem quando não bastam |

Métricas de processo, sem nota: número de chamadas, chamadas que falharam ou estouraram o limite, dados que
faltaram.

## Resultado: 28 de 36

| Critério | P1 Itaú (ITUB4) | P2 Magazine Luiza (MGLU3) | P3 Suzano (SUZB3) |
|---|---|---|---|
| R1 Números rastreáveis | 2 | 2 | 2 |
| R2 Comparabilidade temporal | 2 | 2 | 2 |
| R3 Nominal × real | 2 | 0 | 0 |
| R4 Mecanismo | 2 | 2 | 2 |
| R5 Ressalvas | 1 | 2 | 2 |
| R6 Suficiência | 1 | 1 | 1 |
| **Total** | **10** | **9** | **9** |
| Chamadas de tool | 19 | 22 | 12 |
| Chamadas só para montar uma série macro | 6 | 6 | 5 |

### Conferência dos números

Todos os números conferidos batem com as tools:
- as DREs completas do Magazine Luiza de 2020 a 9M26 e da Suzano de 2023 a 9M26;
- a dívida líquida do Magazine Luiza;
- o ROE do Itaú em 2021, 2022, 2023 e 2025;
- o dólar no fim de 2023 e de 2024;
- o IPCA em 12 meses de out/2026;
- o lucro do Itaú corrigido para out/2026.

As margens calculadas pelos subagentes também batem. O balanço da Suzano em 31/12/2025 não foi conferido.

### Notas por pergunta

- **P1 Itaú.** O canal (juros e intermediação) e a correção pelo IPCA estão certos, e o subagente avisou que 2020 é uma
  base atípica. Faltou dizer que a coincidência no tempo não prova causa (R5). Não buscou a provisão para crédito, um dos
  três efeitos que ele mesmo citou, "para não estourar o tamanho". Também esqueceu a Selic de 2023 (R6). Conferido
  depois: com `max_depth=3`, a DRE de 2022 tem 36 contas, entre elas `3.02.02 (Perda) Esperada com Operações de
  Crédito`. O dado estava a uma chamada de distância.
- **P2 Magazine Luiza.** É a melhor análise de mecanismo: resultado financeiro × EBIT, imposto sustentando o lucro,
  arrendamentos e antecipação de recebíveis, além de uma ressalva explícita de causalidade. Mas tratou a receita
  "quase parada" de 2022 a 2025 em valores nominais. Com a inflação do período, isso é **queda real**, e a resposta
  perdeu esse ponto (R3). Disse que "não tentou" `max_depth=4` para abrir as despesas financeiras (R6).
- **P3 Suzano.** Viu os dois canais em direções opostas (margem operacional × variação cambial da dívida) e apontou o
  preço da celulose como fator de confusão. Escolheu só de 2023 a 9M26 e afirmou que o sinal "coincidiu em todos os
  períodos" com 4 observações. Os anos de 2020 a 2022, com grandes movimentos do dólar, testariam essa afirmação (R6).
  Não corrigiu nem justificou os valores nominais (R3).

### Padrões de falha

| # | Falha | Onde aparece | Camada que corrige |
|---|---|---|---|
| F1 | A série macro não tem amostragem por período. Cada subagente fez 5 ou 6 chamadas, uma por data; um esqueceu um ano; nenhum calculou o dólar médio | P1, P2, P3 | Tool |
| F2 | Um período por chamada em `get_financial_statement` e `compare_companies`, com 6 a 7 chamadas por série | P1, P2 | Tool |
| F3 | `compare_companies` não traz o resultado financeiro nem a margem de bancos, que são centrais em perguntas sobre juros | P1, P2 | Tool (avaliar) |
| F4 | A correção pela inflação só é feita quando a pergunta fala em inflação. A queda real de receita passa despercebida | P2, P3 | Skill |
| F5 | Para cedo: evita detalhar por medo do tamanho, não tenta um nível a mais, escolhe janela curta | P1, P2, P3 | Skill (checklist de suficiência) e tool (tamanho) |
| F6 | A ressalva de causalidade é inconsistente | P1 | Skill |
| F7 | O balanço de fim de ano vir de um ITR posterior confundiu os três | P1, P2, P3 | Descrição da tool |

### O que funcionou sem ajuda

Nenhum número foi inventado, e os três separaram o que veio das tools do que veio de conhecimento geral. **Ressalva
de método:** o enunciado da tarefa pedia essas duas coisas. Logo, R1 mede a obediência a uma instrução, não um
comportamento espontâneo. A skill precisa carregar essa instrução, porque um usuário comum não a escreve, e a
rodada "depois" vai usar o mesmo enunciado para manter a comparação justa.

## Próximo passo

As tools (F1, F2, F3 e F7) e depois a skill (F4, F5 e F6), conforme o plano aprovado em 2026-12-07.
