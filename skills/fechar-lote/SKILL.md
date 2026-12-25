---
name: fechar-lote
description: Fechar um lote com índice, fichas, pendências, lições e roteiro de teste para a pessoa. Também reconcilia documentos.
argument-hint: L13
---

# Fechar um lote

1. **Prova.** `uv run --frozen python -m harness gate` verde neste código e `harness fechar` com todas as fichas entregues. Medidas de antes e depois na mesma máquina, quando o lote prometeu ganho. Tela usada de verdade em 1280×720 e 1920×1080.
2. **Fichas.** "Histórico" com até 15 linhas: data, o que entrou, prova, limites. Se o contrato mudou no caminho, corrija o contrato. Ficha antiga que ficou errada recebe a linha "Superado em parte".
3. **Índice.** Entregues em **Em validação**; puladas em **Em execução** com o impedimento.
4. **Base.** `docs/produto.md` se o programa faz algo novo ou perdeu algo. `docs/arquitetura.md` se nasceu, sumiu ou mudou de papel um módulo ou região. `docs/DECISIONS.md` com uma linha por decisão nova e o detalhe em `docs/decisoes-historico.md`.
5. **Pendências.** Retire de `docs/pendencias.md` o resolvido, acrescente o novo.
6. **Lições.** Até cinco. Cada uma com destino, conforme `docs/agentic/licoes.md`. Mudou uma skill: edite em `skills/` e rode `harness skills`.
7. **Ordem.** Compare o que foi medido com "O que muda a ordem" no `docs/roadmap.md` e proponha a troca, se houver.
8. **Lote.** `estado: fechado` e Andamento final. Rode `harness preflight`. Commit local.

Entregue à pessoa: o que ela vai notar, um roteiro de até dez minutos com fotos reais (o que abrir, clicar e conferir), o que não foi provado e o que depende de um sim dela: push, versão, teste externo.

Não invente aceite, medida nem suporte a Windows. Nenhuma mídia, EXIF ou caminho privado nos documentos.
