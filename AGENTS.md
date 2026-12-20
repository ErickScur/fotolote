# Operação do projeto

Leia [visão](docs/VISION.md), [índice](docs/INDEX.md) e [decisões](docs/DECISIONS.md). Abra só a ficha do escopo e suas referências. Para entregas, siga o [fluxo local](skills/feature/SKILL.md) e o [protocolo de passagem](docs/agentic/sessao.md). O índice é a fonte do estado. Não deduza implementação pela existência de documentação.

- Análise e planejamento não autorizam implementar. Apresente escopo, riscos, testes e arquivos e aguarde aprovação antes de desenvolver a feature. Não repetir uma aprovação já dada.
- Fotos e derivados são privados. Nada de upload, telemetria, originais em Git, edição na origem ou uso como treino sem autorização específica. Usar fixtures sintéticas nos testes. Nunca registrar EXIF completo em logs.
- Manter núcleo portátil e desacoplado da interface. Testes primeiro, cobertura mínima de 80%, integração com motor real e fluxo ponta a ponta. Respeitar regras ECC recebidas na sessão. Revisar falhas e alterações antes de encerrar.
- Preservar trabalho paralelo. Separar autorização para commit, push e publicação. Nunca declarar aceite visual, desempenho em 2 mil fotos ou suporte Windows sem evidência correspondente.

## Início e retomada

Execute `uv run --frozen python -m harness preflight` e `uv run --frozen python -m harness brief`. Confira o estado Git, inclusive arquivos novos. Leia [protocolo](docs/agentic/sessao.md) e reconcilie o diário antes de alterar algo. Para lote aprovado ou retomada abra [feature-loop](skills/feature-loop/SKILL.md). O coordenador é o único escritor do diário. Respeite aprovação explícita do lote sem perguntar novamente por ficha. Na ausência de descoberta automática, use diretamente `skills/<nome>/SKILL.md`. Primeiro lote planejado em [L01](docs/agentic/lotes/L01.md).

## Subagentes e publicação

Todo subagente recebe as [regras dos executores](docs/agentic/regras-executor.md). Lições acumuladas em [retrospectivas](docs/agentic/retro/L04-L05.md). Versões saem conforme [publicar versão](docs/publicar-versao.md): etiqueta publicada não se move e a publicação exige a verificação completa verde.
