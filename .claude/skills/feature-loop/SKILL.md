---
name: feature-loop
description: Orquestrar ou retomar um lote de features aprovado, com TDD, checkpoints, revisão e validação local.
---

# feature-loop

Exemplo: $feature-loop F01 F02. Leia AGENTS.md, docs/agentic/sessao.md e a ficha do lote quando existir. Execute preflight e brief. O CLI registra o progresso e o agente coordena as ações. Não usar o diário como autorização.

1. Compare pedido, escopo, índice, diário e árvore Git. Se faltar aprovação, apresente plano e pare antes de desenvolver. A autorização explícita do lote cobre apenas seus IDs. Sem lote aberto, use start seguido dos IDs na ordem aprovada. Se houver um lote ativo compatível, retome em current e next, sem perder progresso ou duplicar alterações.
2. Trabalhe em uma ficha por vez. Para plan, siga skills/feature-plan/SKILL.md. Para red e build, skills/feature-build/SKILL.md. Para verify, skills/feature-verify/SKILL.md. Para review, skills/feature-review/SKILL.md. Para docs, skills/doc-sync/SKILL.md. Abra os arquivos reais de cada etapa. Registre após a evidência com record ID ETAPA "resumo" conforme protocolo. Não pule uma etapa porque a sessão reiniciou.
3. Diante de defeito, registrar repair quando disponível e repetir desde o teste vermelho. Se faltarem acesso, decisão obrigatória ou evidência técnica essencial, registrar block, concluir verificações independentes e informar a pendência. Retomar apenas com evidência de resolução. Não aceitar a própria revisão.
4. Após docs com integração técnica comprovada e índice atualizado, avançar automaticamente ao próximo ID autorizado. Manter pendências de aceite humano explícitas. Em done entregar relatório com mudanças, checks, limites e próximos passos. Não criar commits ou publicar sem autorização separada.
