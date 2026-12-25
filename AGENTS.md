# Fotolote

Programa local que edita ensaios de fotos em lote para uma fotógrafa. Python e JavaScript puro, Windows e macOS. Repositório público. Documentos, telas e commits em português simples.

## Para todos

- Fotos, derivados, bancos e `local/` são privados: nunca em Git, log, relatório ou rede. Testes só com fotos sintéticas. Sem EXIF completo, nome de pessoa ou caminho privado em texto algum.
- Originais somente leitura. Nunca sobrescrever arquivo alheio. As regras que não podem quebrar estão em `docs/produto.md` (I1 a I20).
- Python só por `uv run --frozen python`. Sem dependência nova sem autorização.
- Teste primeiro, visto falhar pelo motivo esperado. A forma mais simples que resolve; opção que ninguém pediu fica de fora.
- Não abrir inteiro arquivo com mais de 800 linhas. Use `uv run --frozen python -m harness mapa ARQUIVO --busca TERMO` e leia a faixa. Quem faz o quê está em `docs/arquitetura.md`.
- Não declarar aceite visual, Windows, NEF real nem 2 mil fotos sem a prova correspondente.

Se você é um subagente, pare aqui: siga o pedido recebido e `docs/agentic/regras-executor.md`.

## Só a sessão principal

- Comece por `uv run --frozen python -m harness brief`. Ele diz o lote aberto ou o próximo.
- **Lote:** quando a pessoa pedir um lote (`/lote L13`, ou "faz o L13"), siga `skills/lote/SKILL.md`. Sem plano, a mesma skill planeja e já executa, sem parar entre um e outro.
- **O pedido do lote autoriza**, só para as fichas dele: as decisões escritas no arquivo do lote (também quando o plano nasce nesse pedido), desenvolver, usar subagentes em paralelo e fazer commits locais no branch do lote. **Não autoriza** push, merge no `main`, etiqueta, publicação, fotos reais, serviço externo, dependência nova nem apagar dados. Cada um pede um sim próprio.
- Perguntas, análise e `/plano-lote` sozinho não autorizam desenvolver.
- Estado do produto: `docs/INDEX.md`. Estado do lote: seção Andamento do arquivo do lote. Memória, conversa e resumo de sessão antiga não valem como estado.
- Demais documentos só quando precisar: `docs/agentic/sessao.md` (protocolo), `docs/roadmap.md`, `docs/DECISIONS.md`, `docs/pendencias.md`, `docs/publicar-versao.md`.
- Uma sessão por lote. Preserve trabalho paralelo na árvore.
