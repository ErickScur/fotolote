---
name: plano-lote
description: Planejar um lote do roadmap (L14 em diante) até ficar executável por /lote. Não escreve código.
argument-hint: L14
---

# Planejar um lote

Entrega: `docs/agentic/lotes/Lnn.md` no modelo `docs/agentic/lotes/modelo-lote.md`, com as fichas em nível de contrato. O plano é bom quando um executor começa sem fazer pergunta.

1. Leia a linha do lote e "O que muda a ordem" em `docs/roadmap.md`, `docs/produto.md`, `docs/agentic/licoes.md` e `harness ficha` de cada ficha. Confira em `docs/pendencias.md` o que cai no mesmo assunto.
2. A ordem ainda vale? Se algo medido no lote anterior a muda, ajuste as ondas e diga isso no resumo.
3. Investigue o código em paralelo com agentes `revisor`, um por ficha: comportamento de hoje, símbolos exatos, contrato, testes que devem falhar, riscos. Peça relatório de até 400 palavras. Confira você mesmo as afirmações que sustentam uma decisão.
4. Escreva cada ficha no formato de `docs/agentic/modelo.md`, até 4 KB. Primeiro a forma mais simples que resolve; o que ninguém pediu vai para "Fora de escopo". Ficha `Hipótese` só entra se a pessoa a promover; sem isso, fica fora e o lote segue com as outras.
5. Monte as ondas: dependência real, um dono por arquivo, contrato antes da tela, até cinco frentes. Junte ou divida fichas se for o que separa os arquivos. Migração de banco: uma por lote, um autor.
6. Regra automática de imagem ou de aprendizado: escreva como será medida, com quais dados, e o que faz a ideia ser descartada.
7. "Pendentes do dono": só o que muda o que será construído. Para cada item, um padrão seguro para seguir sem resposta: o mais simples, que dê para desfazer e não toque em fotos reais, dados dela, serviço externo ou dependência nova. Se não existir, escreva "sem padrão" e qual ficha espera.
8. Rode `uv run --frozen python -m harness preflight` e `harness lote Lnn` até sair sem `PROBLEMA`.

Termine com um resumo curto: o que ela ganha, as ondas, as decisões embutidas, as perguntas. Chamado pelo `/lote`, volte a ele e comece a onda 1. Chamado sozinho (`/plano-lote`), pare aqui.
