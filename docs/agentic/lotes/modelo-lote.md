# Modelo de arquivo de lote

Copie o bloco para `docs/agentic/lotes/Lnn.md`. O comando `harness lote Lnn` lê o cabeçalho, as ondas, os pendentes e o andamento, e o `preflight` recusa plano incompleto ou duas frentes donas do mesmo arquivo na mesma onda. Exemplo real: [L13](L13.md). Teto: 10 KB.

```md
---
lote: Lnn
estado: planejado
fichas: F00 F00
branch: lote-lnn
---
# Lnn · Título

## Resultado
O que muda para ela, em até três linhas.

## Decisões
Numeradas. Pedir o lote aprova todas.

## Pendentes do dono
| Pergunta | Se não houver resposta |
|---|---|

## Ondas
| Onda | Frente | Fichas | Dono de | Entrega |
|---|---|---|---|---|
| 1 | nome-curto | F00 | `caminho/{a,b}.py`, `caminho/c.py#regiao`, `pasta/` | Uma linha |

## Contratos
C1: o que duas frentes dividem, com quem escreve primeiro.

## Provas
| Ficha | Técnica (fecha) | Com pessoas (não trava) |
|---|---|---|

## Parada
Limites do lote inteiro e riscos com a prova de cada um.

## Fora de escopo

## Andamento
Uma linha por frente: entregue, prova, pendência, próximo passo.
```

Estados: `planejado`, `em execução`, `fechado`. Frente sem arquivos entre crases é somente leitura.
