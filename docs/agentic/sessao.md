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

No Claude Code, a coluna de modelos do Codex não se aplica. Se um agente citado não existir na instalação, usar um agente genérico com o mesmo escopo e declarar a troca.

Esta é uma política de roteamento para o agente da sessão. O CLI local não inicia modelos, não muda a cobrança e não instala configurações globais. Conferir disponibilidade real. Declarar indisponibilidade, não substituir silenciosamente por modelo caro. Até dois subagentes simultâneos e sem subdelegação. Preferir um executor e depois um revisor. Preservar arquivos de terceiros. Enviar escopo, arquivos permitidos, restrições, critérios, testes e formato de resposta. Escalar tarefa econômica após uma tentativa de reparo sem sucesso. Somente o coordenador atualiza o diário.

## Comandos e evidências

Use `uv run --frozen python -m harness` seguido dos argumentos abaixo. A operação é local e deve ser serializada pelo coordenador. Os comandos de registro abaixo ilustram a sintaxe. Não registrar etapas sem executá-las.

| Argumentos | Efeito |
|---|---|
| `status` | Catálogo, dependências, estados e diário |
| `preflight` | Conferir índice, fichas, ciclos, links Markdown locais e correspondência das 12 skills nas duas cópias |
| `brief` | Consultar lote e próximo passo. O índice sempre decide o estado do produto |
| `start F01 F02` | Criar diário após aprovação do lote e validação de ordem, sem implementar |
| `record F01 plan "plano na ficha"` | Registrar escopo, critérios e plano aprovado |
| `record F01 red "teste e motivo da falha"` | Registrar teste vermelho observado |
| `record F01 build "mudança e teste verde"` | Registrar implementação mínima e refatoração |
| `record F01 verify "evidência específica"` | Rodar verificação completa e só avançar se sair com sucesso |
| `record F01 review "revisor e achados"` | Registrar revisão independente concluída |
| `record F01 docs "ficha e pendências"` | Exigir estado Em validação ou Aceita e avançar no lote |
| `record F01 repair "defeito"` | Reabrir TDD a partir de verify, review ou docs |
| `record F01 block "causa e condição"` e `record F01 resume "resolução"` | Pausar e continuar na mesma etapa |
| `verify` | Executar validação documental, Ruff, formato, pytest e cobertura com ramos ≥80% sem avançar diário |

O diário `local/harness/run.json` sobrevive a novas sessões no mesmo computador. Um lote aberto impede outro. Ao iniciar novo lote, o concluído é arquivado na mesma pasta. Não sincronizar esse diretório com Git. Cada anotação deve ter até 500 caracteres, sem nomes pessoais ou caminhos privados. O comando verifica a sequência, executa o gate de verify e consulta o índice no fechamento. O conteúdo das evidências, revisão e autorizações é responsabilidade dos agentes. Não há serviço permanente quando a sessão termina.

## Regras de passagem

Hipótese → Proposta → Aprovada → Em execução → Em validação → Aceita. O diário controla trabalho técnico. O índice controla o produto. Um lote explicitamente aprovado permite seguir à dependente após cumprir os critérios técnicos da anterior, mesmo quando falta o aceite humano. Fora desse lote, o planejador exige dependências aceitas. Em bloqueio, preservar etapa e registrar causa e condição na ficha. Não completar artificialmente um lote. Se todas as obrigações técnicas estiverem satisfeitas, marcar Em validação e listar testes humanos ou em outra máquina. Aceita requer confirmação da pessoa responsável.

Toda passagem deixa na ficha data, autorização, mudanças, checks, limites e próximo passo. Decisões gerais vão em DECISIONS. Registros de execução privados ficam fora do Git. Antes de concluir, informe o que foi efetivamente testado, o que ficou pendente e a situação do Git. Commit, push, publicação e serviços externos dependem de autorização própria.

## Catálogo de skills

A fonte é `skills/<nome>/SKILL.md`. As cópias em `.agents/skills/<nome>/SKILL.md` (Codex) e `.claude/skills/<nome>/SKILL.md` (Claude Code) permitem descoberta sem depender de links simbólicos no Windows. Editar a fonte primeiro e replicar somente a skill alterada. O preflight detecta divergências. Se o menu não listar uma skill, abra diretamente o arquivo canônico pelo nome e siga suas instruções.

Os exemplos com `$nome` usam a sintaxe do Codex. No Claude Code, chame `/nome`.

- `$feature`, `$feature-loop`, `$feature-status` coordenam uma ficha, um lote e a consulta.
- `$feature-plan`, `$feature-build`, `$feature-verify`, `$feature-review` conduzem etapas individuais.
- `$photo-test`, `$photo-compare`, `$photo-benchmark` usam as [ferramentas de QA](../qa/ferramentas.md). `$photo-research` pesquisa fontes públicas sem enviar fotos.
- `$doc-sync` reconcilia fichas, índice e evidências.

## Alternar entre Codex e Claude Code

As duas ferramentas compartilham a árvore de trabalho e o diário. Usar uma por vez na mesma pasta. Ao assumir, seguir a retomada acima e conferir `git status`. Uma ferramenta pode revisar o que a outra implementou.

## Testes e segurança

Criar sintéticos temporários em pytest. Ao criar código de produto, incluir o novo pacote em `tool.coverage.run.source`. Não publicar mídia, dados pessoais, logs ou segredos. Executar a [avaliação fotográfica](../qa/protocolo.md) independentemente dos testes automatizados. Não inferir desempenho de lote a partir de leitura de JPEG.
