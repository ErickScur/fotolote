# Operação entre sessões

## Entrada e retomada

No diretório raiz, com Git e uv disponíveis, prepare o ambiente com `uv sync --frozen`. A primeira instalação pode exigir internet. No Windows PowerShell e macOS execute os mesmos comandos. No Mac com RTK, prefixe comandos com `rtk`. Se o ambiente já estiver sincronizado, também é possível substituir `uv run --frozen python` por `.venv/bin/python` ou no Windows por `.venv\Scripts\python.exe`.

```sh
git status --short
uv run --frozen python -m harness preflight
uv run --frozen python -m harness brief
```

Leia AGENTS.md, visão, decisões, linha do índice, ficha e skill da etapa. Se houver diário, consulte a última evidência e reconcilie arquivos novos, diff e testes antes de retomar. Não descarte edições paralelas. O Git recém-inicializado ainda não tem base de comparação até o primeiro commit autorizado. Use também `git ls-files --others --exclude-standard`.

## Quem faz o quê

| Tarefa | Codex | Modelo e esforço no Codex | Claude Code |
|---|---|---|---|
| Decidir escopo, coordenar e integrar | Agente principal | GPT-6.1 Sol médio quando configurado | Sessão principal, no modelo escolhido pela pessoa |
| Pesquisa e inventário | docs_researcher ou explorer | GPT-6 Luna alto | Explore; ecc:docs-lookup para bibliotecas |
| Execução pequena e delimitada | economy_worker | GPT-6 Luna alto | general-purpose com modelo sonnet |
| Arquitetura e implementação complexa | sol_worker | GPT-6.1 Sol médio | Sessão principal; architect ou planner para desenhar |
| Revisão independente | reviewer | GPT-6.1 Sol alto | code-reviewer ou ecc:python-reviewer, em agente novo |

No Claude Code, a coluna de modelos do Codex não se aplica. Quando a pessoa pedir orquestração com subagentes, a sessão principal coordena e integra, e os executores e revisores são agentes `general-purpose` ou revisores com o modelo pedido (por exemplo `sonnet`), inclusive para implementação complexa. Se um agente citado não existir na instalação, usar um agente genérico com o mesmo escopo e declarar a troca.

Esta é uma política de roteamento para o agente da sessão. O CLI local não inicia modelos, não muda a cobrança e não instala configurações globais. Conferir disponibilidade real. Declarar indisponibilidade, não substituir silenciosamente por modelo caro. Até dois subagentes simultâneos, salvo o que o lote liberar em [Paralelismo](#paralelismo), e sem subdelegação. Preferir um executor e depois um revisor. Preservar arquivos de terceiros. Enviar escopo, arquivos permitidos, restrições, critérios, testes e formato de resposta. Escalar tarefa econômica após uma tentativa de reparo sem sucesso. Somente o coordenador atualiza o diário.

## Comandos e evidências

Use `uv run --frozen python -m harness` seguido dos argumentos abaixo. A operação é local e deve ser serializada pelo coordenador. Os comandos de registro abaixo ilustram a sintaxe. Não registrar etapas sem executá-las.

| Argumentos | Efeito |
|---|---|
| `status` | Catálogo, dependências, estados e diário |
| `preflight` | Conferir índice, fichas, ciclos, links Markdown locais e correspondência das 13 skills nas duas cópias |
| `brief` | Consultar lote e próximo passo. O índice sempre decide o estado do produto |
| `start F01 F02` | Criar diário após aprovação do lote e validação de ordem, sem implementar |
| `extend F03 F04` | Acrescentar fichas aprovadas ao fim do lote aberto ou concluído, preservando o histórico |
| `record F01 plan "plano na ficha"` | Registrar escopo, critérios e plano aprovado |
| `record F01 red "teste e motivo da falha"` | Registrar teste vermelho observado |
| `record F01 build "mudança e teste verde"` | Registrar implementação mínima e refatoração |
| `record F01 verify "evidência específica"` | Rodar verificação completa e só avançar se sair com sucesso |
| `record F01 review "revisor e achados"` | Registrar revisão independente concluída |
| `record F01 docs "ficha e pendências"` | Exigir estado Em validação ou Aceita e avançar no lote |
| `record F01 repair "defeito"` | Reabrir TDD a partir de verify, review ou docs |
| `record F01 block "causa e condição"` e `record F01 resume "resolução"` | Pausar e continuar na mesma etapa |
| `record F01 skip "impedimento e o que ficou pronto"` | Abandonar a ficha atual sem concluí-la e seguir para a próxima do lote |
| `verify` | Executar validação documental, Ruff, formato, pytest, cobertura com ramos ≥80% e os cenários de tela quando o Node existe, sem avançar diário |

O diário `local/harness/run.json` sobrevive a novas sessões no mesmo computador. Um lote aberto impede outro. Ao iniciar novo lote, o concluído é arquivado na mesma pasta. Não sincronizar esse diretório com Git. Cada anotação deve ter até 500 caracteres, sem nomes pessoais ou caminhos privados. O comando verifica a sequência, executa o gate de verify e consulta o índice no fechamento. O conteúdo das evidências, revisão e autorizações é responsabilidade dos agentes. Não há serviço permanente quando a sessão termina.

## Regras de passagem

Hipótese → Proposta → Aprovada → Em execução → Em validação → Aceita. O diário controla trabalho técnico. O índice controla o produto. O aceite humano nunca trava a fila: uma dependência `Em validação` já libera a ficha seguinte, dentro ou fora do lote. A pessoa responsável avalia tudo ao final e pode reabrir qualquer ficha. Em lote autônomo não usar `block` por falta de aceite, de fotos reais ou de máquina Windows: anotar a pendência e seguir. Se uma ficha não puder ser concluída depois de um ciclo de reparo, registrar na ficha o que ficou pronto e o impedimento, manter `Em execução` no índice, usar `skip` e continuar. Pular também as fichas do lote que dependem dela. Reservar `block` para risco aos originais ou gate quebrado sem conserto. Não completar artificialmente um lote. Se todas as obrigações técnicas estiverem satisfeitas, marcar Em validação e listar testes humanos ou em outra máquina. Aceita requer confirmação da pessoa responsável.

Toda passagem deixa na ficha data, autorização, mudanças, checks, limites e próximo passo. Decisões gerais vão em DECISIONS. Registros de execução privados ficam fora do Git. Antes de concluir, informe o que foi efetivamente testado, o que ficou pendente e a situação do Git. Commit, push, publicação e serviços externos dependem de autorização própria.

## Ritmo de revisão

Decisão da pessoa responsável em 20/12/2026, depois de a F06 consumir cinco revisões e quatro verificações de tela.

- **Uma revisão independente por ficha**, em agente novo e somente leitura, adversarial e com reprodução dos achados. Se a ficha tiver tela, uma verificação no navegador com fotos sintéticas roda em paralelo com a revisão.
- **Um ciclo de reparo por ficha.** Corrigir com teste de regressão apenas achado crítico ou alto, e médio que envolva perda ou sobrescrita de arquivo, privacidade ou aprovação errada. Os demais viram pendência na ficha, sem novo ciclo.
- **Depois do reparo não há nova revisão.** A sessão coordenadora confere o diff do reparo e roda o gate. Só pedir segunda revisão se o reparo tiver mexido em escrita de arquivos, migração de banco ou concorrência, e limitada a esse diff.
- **Orçamento de referência: 60 minutos por ficha.** Ao passar de 90 minutos, fechar com o que estiver verde e pendências anotadas, ou pular.
- O gate completo (`record Fxx verify`) continua obrigatório e o limiar de cobertura não muda.

## Paralelismo

O limite de dois subagentes vale por padrão. Um lote pode liberar mais, por decisão escrita da pessoa responsável na ficha do lote. Com mais de um executor na mesma árvore:

- Enviar a todos as [regras dos executores](regras-executor.md).
- Dividir por arquivo. Onde não der, por região, com blocos marcados `NOME-BEGIN/END`.
- Servidor antes da tela: o executor de servidor escreve primeiro o contrato das rotas em um arquivo, e a tela trabalha sobre ele.
- Mudança que atravessa a tela inteira (retirar um fluxo, renomear etapas) roda sozinha, depois das outras.
- Avisar por mensagem o executor em andamento quando o escopo mudar, em vez de esperar ele terminar.
- O diário é sequencial. Registrar cada ficha na ordem do lote, com evidência verdadeira, mesmo que o trabalho tenha sido paralelo.
- Antes de cada commit, o coordenador confere o estado do Git inteiro, inclusive arquivos novos e sobras.

## Teste real entre lotes

Lição dos lotes [L04 e L05](retro/L04-L05.md): fechar um lote autônomo e só então mostrar à pessoa responsável custou retrabalho de fichas inteiras. Ao fim de cada lote, e antes de investir em fluxo novo de tela, pedir dez minutos dela com fotos reais. Toda regra automática de imagem leva na ficha um número medido contra as referências reais, lidas sem cópia.

## Publicação

Detalhes em [publicar versão](../publicar-versao.md). Regras: a versão sai por etiqueta `vX.Y.Z` em commit do `main` com a verificação completa verde no Windows e no macOS; etiqueta publicada nunca é movida nem apagada, correção sai com número novo; commit, envio e etiqueta dependem de autorização da pessoa responsável; conferir antes de cada envio que não há foto, banco, registro nem dado pessoal novo.

## Uma sessão por lote

Ao fechar um lote, escrever a retrospectiva em `docs/agentic/retro/`, atualizar este protocolo e as skills se algo mudou, e abrir sessão nova para o lote seguinte. O estado mora nas fichas, no índice e no diário, não na conversa.

Retrospectivas disponíveis: [L04–L05](retro/L04-L05.md), [L06](retro/L06.md), [L07A](retro/L07A.md), [L07B](retro/L07B.md), [L08](retro/L08.md), [L09](retro/L09.md), [L10](retro/L10.md) e [L11](retro/L11.md). Em migrações amplas, preferir executor com contexto novo; iniciar o gate somente após estabilizar código e testes. Conferir o diff de substituições em testes para não alterar expectativas alheias.

## Catálogo de skills

A fonte é `skills/<nome>/SKILL.md`. As cópias em `.agents/skills/<nome>/SKILL.md` (Codex e Antigravity) e `.claude/skills/<nome>/SKILL.md` (Claude Code) permitem descoberta sem depender de links simbólicos no Windows. Editar a fonte primeiro e replicar somente a skill alterada. O preflight detecta divergências. Se o menu não listar uma skill, abra diretamente o arquivo canônico pelo nome e siga suas instruções.

Os exemplos com `$nome` usam a sintaxe do Codex. No Claude Code, chame `/nome`.

- `$feature`, `$feature-loop`, `$feature-status` coordenam uma ficha, um lote e a consulta.
- `$feature-plan`, `$feature-build`, `$feature-verify`, `$feature-review` conduzem etapas individuais.
- `$photo-test`, `$photo-compare`, `$photo-benchmark` usam as [ferramentas de QA](../qa/ferramentas.md). `$photoqa` executa e retoma lotes `photoqa batch` (F39) sobre referências privadas da F38 sem abrir imagens ou manifestos na conversa. `$photo-research` pesquisa fontes públicas sem enviar fotos.
- `$doc-sync` reconcilia fichas, índice e evidências.

## Alternar entre Codex, Claude Code e Antigravity

As ferramentas compartilham a árvore de trabalho, o diário e o registro local neutro de lotes (`local/photoqa/batches.json`, quando habilitado com `--register-local`). Usar uma por vez na mesma pasta. Ao assumir, seguir a retomada acima e conferir `git status`. Uma ferramenta pode revisar o que outra implementou ou retomar lotes `photoqa batch` pelo identificador neutro.

## Testes e segurança

Criar sintéticos temporários em pytest. Ao criar código de produto, incluir o novo pacote em `tool.coverage.run.source`. Não publicar mídia, dados pessoais, logs ou segredos. Executar a [avaliação fotográfica](../qa/protocolo.md) independentemente dos testes automatizados. Não inferir desempenho de lote a partir de leitura de JPEG.
