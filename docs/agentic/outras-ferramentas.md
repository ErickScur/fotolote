# Codex e Antigravity

As instruções entram por `AGENTS.md` e as skills por `.agents/skills`. No Codex chame `$lote L13`; se o menu não listar, abra `skills/lote/SKILL.md`.

Os agentes `executor`, `revisor` e `tela` só existem no Claude Code. Equivalentes no Codex, quando instalados:

| Papel | Codex | Modelo |
|---|---|---|
| Coordenar | Agente principal | GPT-6.1 Sol médio |
| Executor de ficha pequena | economy_worker | GPT-6 Luna alto |
| Executor de ficha complexa | sol_worker | GPT-6.1 Sol médio |
| Revisor | reviewer | GPT-6.1 Sol alto |

Envie ao agente o texto de `docs/agentic/regras-executor.md` ou `regras-revisor.md`. Sem subagentes, execute as frentes em sequência, na ordem das ondas. Se o agente citado não existir, use um genérico com o mesmo escopo e declare a troca.
