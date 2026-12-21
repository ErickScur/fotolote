# Roteiro de execução do L07B no Antigravity

[Lote](L07B.md) · [F39](../../features/F39.md) · [Contrato F38](../../qa/referencias.md)

Este arquivo reúne as instruções para uma sessão local no Antigravity. Sua existência não autoriza implementar. O pedido explícito da pessoa responsável para executar L07B/F39 autoriza o lote, sem novas confirmações por etapa. Não executar outra ferramenta simultaneamente na mesma árvore.

## Entrada

1. Leia `AGENTS.md`, `docs/VISION.md`, `docs/INDEX.md`, `docs/DECISIONS.md` e `docs/agentic/sessao.md`.
2. Leia `docs/agentic/lotes/L07B.md`, `docs/features/F39.md` e `docs/qa/referencias.md`. Confira os contratos e limites efetivamente implementados na F38; não deduza implementação pela documentação.
3. Confira Git, arquivos novos e diário. Execute `uv run --frozen python -m harness preflight` e `uv run --frozen python -m harness brief`. No macOS com RTK, prefixe os comandos com `rtk`.
4. L07A/F38 foi encerrado tecnicamente; reconfirme o estado atual antes de iniciar F39. Se houver lote compatível aberto, retome sem apagar histórico.

## Fluxo e escopo

Siga `skills/feature-loop/SKILL.md` e abra as skills de cada etapa: planejamento, construção, verificação, revisão e documentação. Se a descoberta automática falhar, leia diretamente os arquivos canônicos. Somente o coordenador escreve no diário.

Execute integralmente a ficha F39, incluindo:

- CLI `photoqa batch` com `plan`, `run`, `resume` e `report`.
- Integração com manifesto, permissões, partições, revogação e armazenamento gerido da F38.
- Resultados atômicos por par, retomada sem duplicação, invalidação seletiva, falhas independentes e limites de memória.
- Adaptação das referências sem modificar imagens; preservação dos contratos de `test`, `compare` e `benchmark`.
- Skill PhotoQA canônica e cópias idênticas para as ferramentas, com atualização do catálogo e documentação previstos na ficha.
- Medições sintéticas de 30/300 pares com 1/2/4 trabalhadores, incluindo memória e demais métricas exigidas. Não inferir desempenho real desses números.
- Testes de integridade, interrupção, recuperação, privacidade, ausência de mutação das fontes e ausência de rede.

Faça TDD com vermelho observado antes de implementar. Não reduza testes, cobertura ou critérios. Sem dependências novas sem autorização específica. Preserve alterações alheias e use somente as pastas de rascunho permitidas pelo projeto.

## Agentes e modelos

Use o modelo selecionado na conversa do Antigravity; as recomendações de modelo específicas do Codex não se aplicam a esta ferramenta. Não configure cobrança por API ou serviços externos. Declare indisponibilidades reais.

Obtenha revisão independente em agente novo, somente leitura, seguindo `docs/agentic/regras-executor.md` e o ritmo de revisão do protocolo. Não aceite a própria revisão. Use no máximo dois subagentes simultâneos, sem subdelegação. Se não houver revisor independente disponível, registre o impedimento; não simule uma revisão nem declare fechamento técnico completo.

Execute a paridade entre Antigravity, Codex e Claude Code somente quando cada ferramenta estiver realmente disponível e autorizada a executar localmente. Registre versão, descoberta da skill, comandos e retomada cruzada. Ferramenta ausente vira pendência explícita, nunca evidência simulada.

## Privacidade e limites

Use somente imagens sintéticas. Não abra fotografias privadas, manifestos reais ou dados pessoais no contexto dos agentes. Não envie imagens, derivados ou manifestos para serviços externos. Testes com ferramentas de agentes recebem apenas sintéticos e resumos permitidos. Não use agentes remotos nem inicie coleta real.

Não implemente F40/F41 ou outros lotes. Não faça commit, push, tag, Release ou publicação; essas ações exigem autorização própria.

## Fechamento

Execute o gate completo na versão estabilizada e trate achados conforme o protocolo. Atualize ficha, índice, diário, contrato e retrospectiva com evidências reais, limites e instruções de retomada. Não confunda conclusão técnica com aceite humano ou validação Windows.

Entregue relatório conciso com arquivos alterados, vermelho observado, testes, cobertura, medições, achados corrigidos, pendências e estado do Git.
