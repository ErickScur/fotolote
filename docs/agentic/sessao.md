# Protocolo do coordenador

[Regras dos executores](regras-executor.md) · [Regras do revisor](regras-revisor.md) · [Lições](licoes.md) · [Modelo de lote](lotes/modelo-lote.md) · [Modelo de ficha](modelo.md)

O passo a passo de um lote está em `skills/lote/SKILL.md`. Aqui ficam as regras que ele aplica.

## Onde mora cada coisa

| O quê | Onde | Quem escreve |
|---|---|---|
| Estado das fichas | [Índice](../INDEX.md) | Coordenador |
| Plano e andamento do lote | `lotes/Lnn.md` | Coordenador |
| Contrato da ficha | `../features/Fnn.md`, antes de "Histórico" | Planejamento |
| O que foi entregue e provado | "Histórico" da mesma ficha, até 15 linhas | Coordenador, no fechamento |
| Pendências | [Fila única](../pendencias.md) | Coordenador, no fechamento |
| Lições | [Lições](licoes.md), só as que viram regra | Coordenador, no fechamento |

Tudo isso vai no Git porque o trabalho alterna entre Windows e Mac. Em `local/harness/` fica só o carimbo da verificação, que vale para uma máquina.

## Comandos

`uv run --frozen python -m harness` seguido de:

| Comando | Para quê |
|---|---|
| `brief` | Git, lote aberto ou próximo, última verificação |
| `lote L13` | Ondas, donos, estado e problemas do plano |
| `ficha F44` | Contrato da ficha, donos e decisões citadas. `--tudo` inclui o histórico |
| `mapa ARQUIVO --busca TERMO` | Símbolos com linhas atuais |
| `gate --rapido` | Lint e testes que importam o que mudou. Não fecha onda |
| `gate` | Tudo, em fatias paralelas, com carimbo do código |
| `fechar F44 F46` | Recusa sem índice atualizado ou sem `gate` neste código |
| `preflight` | Índice, links, skills, tetos de tamanho e donos por onda |
| `skills` | Copia `skills/` para `.agents/` e `.claude/` |

## Estados

Hipótese → Proposta → Aprovada → Em execução → Em validação → Aceita. **Em validação** é o pronto técnico: testes, revisão e verificação feitos. **Aceita** só com a palavra da pessoa responsável. Falta de aceite, de fotos reais ou de Windows nunca trava a fila: vai para as pendências.

## Paralelismo

- Até **5 agentes** ao mesmo tempo. Todos com modelo definido: `executor`, `revisor` ou `tela`. Nunca despachar agente genérico sem modelo, que herda o do coordenador e custa várias vezes mais.
- Um dono por arquivo em cada onda. Onde não der, uma região por dono (`session.py#StackManager`), em trechos distantes.
- Contrato antes do paralelo: rota, assinatura ou formato dividido entre frentes é escrito pelo coordenador no arquivo do lote antes de despachar.
- Teste novo em arquivo próprio da ficha (`tests/test_f44_faixas.py`). Os testes gigantes só recebem ajuste do que mudou.
- Mudança que atravessa a tela inteira ou move código roda sozinha na onda.
- Uma só árvore de trabalho, sem worktree: os donos já separam o trabalho.

## Revisão e reparo

Uma revisão independente por ficha e um ciclo de reparo. Repara-se crítico e alto, e médio só com perda de arquivo, privacidade ou gravação errada. O resto vira pendência. Segunda conferência só se o reparo tocou escrita de arquivos, migração ou concorrência, limitada a esse diff. Referência de 60 minutos por ficha; aos 90, fechar com o que está verde ou pular.

Ficha que não fecha depois do reparo: anotar o impedimento, manter **Em execução** no índice, pular também as que dependem dela e seguir. Parar o lote só por risco aos originais ou verificação quebrada sem conserto.

## Verificação

`gate --rapido` durante o trabalho. `gate` completo uma vez por onda, com todos os executores parados. Verde no Windows só com a execução do GitHub, que depende de push autorizado: até lá, registrar "Windows não verificado".

## Contexto

O coordenador não lê código que um executor vai ler: trabalha com `lote`, `ficha`, relatórios e `git diff --stat`. Esperar agentes sem ficar consultando. Ao fim de cada onda, o Andamento precisa bastar para outra sessão continuar.

## Outras ferramentas

Codex e Antigravity seguem os mesmos arquivos; diferenças em [outras ferramentas](outras-ferramentas.md). Uma ferramenta por vez na mesma pasta.
