---
name: feature-loop
description: Orquestrar ou retomar um lote de features aprovado, com TDD, checkpoints, revisão e validação local.
---

# feature-loop

Exemplo: $feature-loop F01 F02. Leia AGENTS.md, docs/agentic/sessao.md e a ficha do lote quando existir. Execute preflight e brief. O CLI registra o progresso e o agente coordena as ações. Não usar o diário como autorização.

1. Compare pedido, escopo, índice, diário e árvore Git. Se faltar aprovação, apresente plano e pare antes de desenvolver. A autorização explícita do lote cobre apenas seus IDs. Sem lote aberto, use start seguido dos IDs na ordem aprovada. Para acrescentar fichas aprovadas a um lote existente, use extend. Se houver um lote ativo compatível, retome em current e next, sem perder progresso ou duplicar alterações.
2. Trabalhe em uma ficha por vez. Para plan, siga skills/feature-plan/SKILL.md. Para red e build, skills/feature-build/SKILL.md. Para verify, skills/feature-verify/SKILL.md. Para review, skills/feature-review/SKILL.md. Para docs, skills/doc-sync/SKILL.md. Abra os arquivos reais de cada etapa. Registre após a evidência com record ID ETAPA "resumo" conforme protocolo. Não pule uma etapa porque a sessão reiniciou.
3. Diante de defeito crítico ou alto, registrar repair e repetir desde o teste vermelho, uma vez por ficha, conforme o ritmo de revisão de docs/agentic/sessao.md. Falta de aceite humano, de fotos reais ou de máquina Windows não bloqueia: anotar a pendência na ficha e seguir. Se a ficha não fechar depois de um ciclo de reparo, registrar skip com o impedimento e continuar, pulando também as dependentes. Reservar block para risco aos originais ou gate quebrado sem conserto. Não aceitar a própria revisão.
4. Após docs com integração técnica comprovada e índice atualizado, avançar automaticamente ao próximo ID autorizado. Manter pendências de aceite humano explícitas. Com mais de um executor ao mesmo tempo, seguir a seção Paralelismo de docs/agentic/sessao.md e enviar a cada um docs/agentic/regras-executor.md. Em done entregar relatório com mudanças, checks, limites e próximos passos, pedir um teste curto com fotos reais e escrever a retrospectiva em docs/agentic/retro/ antes de abrir o lote seguinte. Não criar commits ou publicar sem autorização separada.
