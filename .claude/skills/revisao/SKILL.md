---
name: revisao
description: Revisar com agente independente uma ficha, um commit ou a árvore atual, e consertar o que for grave.
argument-hint: F44
---

# Revisão independente

Dentro de um lote, `skills/lote/SKILL.md` já faz isto. Use sozinha para revisar algo avulso.

1. Defina o alvo: ficha, commit ou diff atual, inclusive arquivos novos.
2. Despache um agente `revisor` com o alvo, os critérios (`harness ficha Fnn`) e o que já foi testado. Não envie a sua conclusão. Se a tela mudou, despache junto o agente `tela`.
3. Reproduza cada achado crítico ou alto antes de aceitar.
4. Se a pessoa pediu conserto, repare uma vez, com teste que falha antes: só crítico, alto e médio com perda de arquivo, privacidade ou gravação errada.
5. Rode `uv run --frozen python -m harness gate`. Os demais achados vão para `docs/pendencias.md`.

Relate por gravidade: achado, situação e prova. Diga o que não foi testado.
