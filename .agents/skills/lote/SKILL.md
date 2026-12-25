---
name: lote
description: Executar um lote inteiro (L13) ou uma ficha (F44) com agentes em paralelo, do plano ao fechamento. Retoma de onde parou.
argument-hint: L13
disable-model-invocation: true
---

# Executar um lote

Argumento: o número do lote, como `L13`. Com uma ficha (`F44`), é um lote de uma frente: `harness lote F44` diz o branch e se falta dependência (faltando, pare e diga qual), o andamento vai no Histórico da ficha e os passos são os mesmos. Sem argumento, use o lote que o `brief` indicar.

Você coordena. Quem escreve código são os agentes. O pedido da pessoa autoriza o que está em `AGENTS.md`, seção "Só a sessão principal". Não pare para pedir aprovação por ficha nem por onda.

## 1. Abrir

1. Rode `uv run --frozen python -m harness brief` e `uv run --frozen python -m harness lote Lnn`.
2. `FALTA PLANO`: siga `skills/plano-lote/SKILL.md`, mostre o resumo dele, faça o commit do plano no branch do lote e **continue nesta mesma sessão**, sem esperar resposta.
3. `PROBLEMA`: corrija o plano antes de despachar.
4. Leia o arquivo do lote inteiro e `docs/agentic/sessao.md`. Não leia as fichas: cada agente lê a sua.
5. "Pendentes do dono": use o padrão escrito e siga. Sem padrão seguro, deixe de fora só a ficha que depende da resposta (e as que dependem dela), anote no Andamento e faça o resto. Pergunte, tudo de uma vez, só se nada sobrar para fazer.
6. Árvore com mudança que não é do lote: pergunte. Depois crie ou retome o branch do lote, marque `estado: em execução`, as fichas da onda como **Em execução** no índice, e diga à pessoa as ondas e o que espera entregar.

**Retomada:** confie no Andamento e no Git, nessa ordem. Não refaça frente concluída. Frente despachada e sem resultado: as mudanças nos arquivos dela são do lote; mande um executor novo ler esse diff e continuar dali, sem descartar nada. Em outra máquina só existe o que foi enviado ao GitHub: se o Andamento parecer atrasado, pergunte.

## 2. Cada onda

1. **Contratos e registro.** Escreva no arquivo do lote o que as frentes dividem e, no Andamento, "onda N despachada" com os nomes das frentes. É o que permite retomar.
2. **Despachar** todas as frentes da onda numa só mensagem, com o agente `executor`. O pedido traz só: frente e fichas, arquivos e regiões que são dela, contratos, o que as outras frentes estão mexendo, pasta de rascunho e limites do lote que valem para ela. Não copie a ficha nem as regras.
3. **Esperar** todas. Não consulte em laço. Mudou o escopo, avise a frente em andamento.
4. **Integrar.** Leia os relatórios e `git diff --stat`. Arquivo fora do combinado: confira o diff. Rode `gate --rapido`.
5. **Revisar em paralelo:** um `revisor` por ficha concluída na onda e, se mexeu na tela, um `tela`. Rede, download ou execução de arquivo pede também revisão de segurança.
6. **Reparar** uma vez, conforme "Revisão e reparo" do protocolo, com até três itens por executor. Continue o mesmo executor por mensagem se ele ainda tiver contexto útil.
7. **Verificar:** com todos parados, `uv run --frozen python -m harness gate`, em segundo plano.
8. **Registrar:** fichas prontas como **Em validação** no índice, uma linha por frente no Andamento (entregue, prova, pendência, próximo passo) e `harness fechar Fnn ...`.
9. **Commit local** por ficha ou por onda, em português, só com arquivos do lote. Antes, confira `git status` inteiro: nada de foto, banco, registro ou dado pessoal.

Conte à pessoa, em uma ou duas frases por onda, o que ficou pronto. Siga para a próxima sem esperar resposta.

## 3. Fechar

Siga `skills/fechar-lote/SKILL.md`. Não abra o lote seguinte na mesma sessão.

## Parar e perguntar só se

- houver risco aos originais ou às entregas dela;
- a verificação estiver quebrada sem conserto depois de um reparo;
- o próximo passo exigir algo que o pedido do lote não autoriza;
- a realidade do código contradisser uma decisão do lote.

Nos demais casos, decida pelo mais simples, anote no Andamento e siga.
